import base64
import hashlib
import logging
import re
import secrets
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import redirect
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Student, User
from .otp_delivery import OtpDeliveryUnavailable
from .otp_registration import issue_google_registration_otp
from .provenance import is_unusable_password
from .student_status import (
    StudentStatusProviderUnavailable,
    can_access_campus_documents,
    ensure_student_profile,
    is_uin_student_email,
    resolve_student_status,
)
from .username_utils import generate_unique_username

logger = logging.getLogger(__name__)

GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}
OAUTH_STATE_SESSION_KEY = "google_oauth_state"
DESKTOP_OAUTH_PROTOCOL = "asura"
DESKTOP_OAUTH_CALLBACK_PATH = "/callback"
DESKTOP_OAUTH_FLOW_TTL = 600
DESKTOP_OAUTH_TICKET_TTL = 120


class DesktopOAuthRedirect(HttpResponseRedirect):
    allowed_schemes = [DESKTOP_OAUTH_PROTOCOL]


def _cache_key(prefix: str, value: str) -> str:
    return f"asura:oauth:{prefix}:{hashlib.sha256(value.encode('utf-8')).hexdigest()}"


def _pkce_challenge(verifier: str) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )


def _desktop_redirect(state: str, *, ticket: str | None = None, error: str | None = None):
    fragment = {"state": state}
    if ticket:
        fragment["ticket"] = ticket
    if error:
        fragment["error"] = error
    return DesktopOAuthRedirect(
        f"{DESKTOP_OAUTH_PROTOCOL}://auth{DESKTOP_OAUTH_CALLBACK_PATH}#{urlencode(fragment)}"
    )


def _oauth_configured() -> bool:
    return all(
        str(getattr(settings, key, "") or "").strip()
        for key in (
            "GOOGLE_OAUTH_CLIENT_ID",
            "GOOGLE_OAUTH_CLIENT_SECRET",
            "GOOGLE_OAUTH_REDIRECT_URI",
        )
    )


def _frontend_redirect(
    error: str | None = None,
    tokens: tuple[str, str] | None = None,
    otp_challenge: dict | None = None,
):
    target = str(settings.GOOGLE_OAUTH_FRONTEND_URL).strip()
    if error:
        return redirect(f"{target}?error={error}")
    if otp_challenge:
        fragment = urlencode(
            {
                "otp_challenge": otp_challenge["challenge_id"],
                "email": otp_challenge["email"],
                "role": otp_challenge["role"],
                "expires_in": str(otp_challenge["expires_in"]),
            }
        )
        return redirect(f"{target}#{fragment}")
    access, refresh = tokens or ("", "")
    return redirect(f"{target}#access={access}&refresh={refresh}")


def _verify_google_id_token(id_token: str, audience: str) -> dict:
    from google.auth.transport.requests import Request
    from google.oauth2 import id_token as google_id_token

    return google_id_token.verify_oauth2_token(id_token, Request(), audience)


def _exchange_google_code(*, code: str, verifier: str, redirect_uri: str) -> str:
    token_response = requests.post(
        GOOGLE_TOKEN_URL,
        data={
            "code": code,
            "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
            "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        },
        timeout=10,
    )
    token_response.raise_for_status()
    id_token = token_response.json().get("id_token")
    if not isinstance(id_token, str) or not id_token:
        raise ValueError("Google did not return an ID token.")
    return id_token


def _verified_google_claims(*, id_token: str, nonce: str) -> dict:
    claims = _verify_google_id_token(id_token, settings.GOOGLE_OAUTH_CLIENT_ID)
    if (
        claims.get("iss") not in GOOGLE_ISSUERS
        or not secrets.compare_digest(str(claims.get("nonce") or ""), nonce)
        or claims.get("email_verified") is not True
        or not isinstance(claims.get("email"), str)
        or not claims["email"].strip()
        or not isinstance(claims.get("sub"), str)
        or not claims["sub"].strip()
    ):
        raise ValueError("Google identity claims were incomplete or invalid.")
    return claims


def _finalize_existing_google_user(user: User, *, google_sub: str, email: str, name: str) -> User:
    if not user.is_active:
        raise ValueError("This ASURA account is inactive.")

    update_fields = []
    if not user.google_sub:
        user.google_sub = google_sub
        update_fields.append("google_sub")
    if not user.nama and name:
        user.nama = name
        update_fields.append("nama")
    if email and (user.email or "").lower() != email:
        if not User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists():
            user.email = email
            update_fields.append("email")
    if not user.username:
        user.username = generate_unique_username(
            email=email or user.email or "",
            name=user.nama or name or "user",
            exclude_user_id=user.pk,
        )
        update_fields.append("username")

    if is_uin_student_email(email) and user.role not in {"ADMIN", "LECTURER"}:
        if user.role != "STUDENT":
            user.role = "STUDENT"
            update_fields.append("role")
        if not user.student_email_verified:
            user.student_email_verified = True
            update_fields.append("student_email_verified")

    if update_fields:
        user.save(update_fields=update_fields)

    if user.role == "STUDENT":
        ensure_student_profile(user)

    student_status = None
    if user.student_email_verified and getattr(settings, "STUDENT_STATUS_PROVIDER", ""):
        try:
            student_status = resolve_student_status(google_sub=google_sub, email=email)
        except StudentStatusProviderUnavailable:
            logger.info("Academic status provider is unavailable during Google sign-in.")
        except Exception:
            logger.exception("Student-status provider failed during Google sign-in.")

    if student_status and student_status.verified:
        student = (
            Student.objects.filter(nim=student_status.nim)
            .select_related("user", "prodi", "fakultas")
            .first()
        )
        another_profile = Student.objects.filter(user=user).exclude(nim=student_status.nim).exists()
        linked_to_other_google_account = bool(
            student
            and student.user_id != user.pk
            and student.user.google_sub
            and student.user.google_sub != google_sub
        )
        profile_matches = bool(
            student
            and student.prodi.nama_prodi == student_status.prodi
            and student.fakultas.nama_fakultas == student_status.fakultas
        )
        if student and profile_matches and not another_profile and not linked_to_other_google_account:
            student.user = user
            student.save(update_fields=["user"])
            user.role = "STUDENT"
            user.nama = student_status.nama
            user.save(update_fields=["role", "nama"])

    return user


def _find_existing_google_user(claims: dict) -> User | None:
    """Cari akun yang sudah terdaftar & terverifikasi di ASURA. Kembalikan None bila akun baru (wajib OTP)."""
    google_sub = claims["sub"]
    email = claims["email"].strip().lower()
    name = str(claims.get("name") or email.split("@", 1)[0]).strip()[:255]

    with transaction.atomic():
        user = User.objects.select_for_update().filter(google_sub=google_sub).first()
        if user is None:
            matching_email_users = list(
                User.objects.select_for_update().filter(email__iexact=email).order_by("pk")[:2]
            )
            if (
                len(matching_email_users) == 1
                and matching_email_users[0].google_sub in (None, "", google_sub)
            ):
                user = matching_email_users[0]
            else:
                return None

        return _finalize_existing_google_user(user, google_sub=google_sub, email=email, name=name)


def _get_or_create_google_user(claims: dict) -> User:
    """Helper kompatibilitas untuk pengujian atau pembuatan akun Google langsung."""
    existing = _find_existing_google_user(claims)
    if existing is not None:
        return existing

    google_sub = claims["sub"]
    email = claims["email"].strip().lower()
    name = str(claims.get("name") or email.split("@", 1)[0]).strip()[:255]
    is_uin = is_uin_student_email(email)

    with transaction.atomic():
        user = User.objects.create(
            id=secrets.token_urlsafe(24),
            nama=name or "Pengguna Google",
            username=generate_unique_username(email=email, name=name or "user"),
            password="!",
            nip_nim=None,
            role="STUDENT" if is_uin else "GENERAL",
            email=email,
            google_sub=google_sub,
            student_email_verified=is_uin,
            account_origin=User.AccountOrigin.APP_REGISTRATION,
        )
        if is_uin:
            ensure_student_profile(user)
    return user


def _token_pair(user: User) -> tuple[str, str]:
    if not user.is_active:
        raise ValueError("This ASURA account is inactive.")
    refresh = RefreshToken()
    refresh["user_id"] = user.pk
    refresh["role"] = user.role
    refresh["nip_nim"] = user.nip_nim or ""
    return str(refresh.access_token), str(refresh)


class GoogleLoginAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        if not _oauth_configured():
            return Response(
                {"status": "error", "message": "Google sign-in belum dikonfigurasi."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = _pkce_challenge(verifier)
        request.session[OAUTH_STATE_SESSION_KEY] = {
            "state": state,
            "nonce": nonce,
            "verifier": verifier,
        }
        params = {
            "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
            "redirect_uri": settings.GOOGLE_OAUTH_REDIRECT_URI,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return redirect(f"{GOOGLE_AUTHORIZE_URL}?{urlencode(params)}")


class GoogleCallbackAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        stored = request.session.pop(OAUTH_STATE_SESSION_KEY, None)
        request.session.save()
        returned_state = str(request.query_params.get("state") or "")
        if (
            not isinstance(stored, dict)
            or not returned_state
            or not secrets.compare_digest(str(stored.get("state") or ""), returned_state)
        ):
            logger.warning("Google OAuth callback rejected: oauth_state_invalid.")
            return _frontend_redirect(error="oauth_state_invalid")

        if request.query_params.get("error"):
            logger.info("Google OAuth sign-in was cancelled by the user.")
            return _frontend_redirect(error="oauth_cancelled")
        code = str(request.query_params.get("code") or "").strip()
        if not code:
            logger.warning("Google OAuth callback rejected: authorization code missing.")
            return _frontend_redirect(error="oauth_code_missing")

        failure_stage = "token_exchange"
        try:
            id_token = _exchange_google_code(
                code=code,
                verifier=stored["verifier"],
                redirect_uri=settings.GOOGLE_OAUTH_REDIRECT_URI,
            )
            failure_stage = "identity_verification"
            claims = _verified_google_claims(id_token=id_token, nonce=stored["nonce"])

            failure_stage = "account_linking"
            user = _find_existing_google_user(claims)
            if user is None:
                # Pendaftar baru lewat Google tetap wajib verifikasi OTP 6 digit
                failure_stage = "otp_delivery"
                otp_challenge = issue_google_registration_otp(
                    google_sub=claims["sub"],
                    email=claims["email"],
                    name=str(claims.get("name") or ""),
                )
                request.session.cycle_key()
                return _frontend_redirect(otp_challenge=otp_challenge)

            request.session.cycle_key()
            return _frontend_redirect(tokens=_token_pair(user))
        except OtpDeliveryUnavailable:
            logger.exception("Google OAuth OTP delivery failed.")
            return _frontend_redirect(error="oauth_otp_delivery_failed")
        except Exception:
            error_code = {
                "token_exchange": "oauth_token_exchange_failed",
                "identity_verification": "oauth_identity_invalid",
                "account_linking": "oauth_account_failed",
                "otp_delivery": "oauth_otp_delivery_failed",
            }[failure_stage]
            logger.exception(
                "Google OAuth callback failed at stage=%s; returning %s.",
                failure_stage,
                error_code,
            )
            return _frontend_redirect(error=error_code)


class GoogleDesktopLoginStartAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request):
        challenge = str(request.data.get("code_challenge") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge):
            return Response(
                {"status": "error", "message": "Permintaan login desktop tidak valid."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not all(
            str(getattr(settings, key, "") or "").strip()
            for key in (
                "GOOGLE_OAUTH_CLIENT_ID",
                "GOOGLE_OAUTH_CLIENT_SECRET",
                "GOOGLE_OAUTH_DESKTOP_REDIRECT_URI",
            )
        ):
            return Response(
                {"status": "error", "message": "Google sign-in desktop belum dikonfigurasi."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        flow = {
            "state": state,
            "nonce": nonce,
            "google_verifier": verifier,
            "desktop_challenge": challenge,
        }
        try:
            flow_key = _cache_key("desktop-flow", state)
            cache.set(flow_key, flow, timeout=DESKTOP_OAUTH_FLOW_TTL)
            if cache.get(flow_key) != flow:
                raise RuntimeError("OAuth cache unavailable")
        except Exception:
            logger.exception("Desktop Google OAuth could not store its temporary state.")
            return Response(
                {"status": "error", "message": "Login Google sementara tidak tersedia."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        params = {
            "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
            "redirect_uri": settings.GOOGLE_OAUTH_DESKTOP_REDIRECT_URI,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": _pkce_challenge(verifier),
            "code_challenge_method": "S256",
        }
        return Response(
            {
                "authorization_url": f"{GOOGLE_AUTHORIZE_URL}?{urlencode(params)}",
                "state": state,
            }
        )


class GoogleDesktopCallbackAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        state = str(request.query_params.get("state") or "")
        if not state or len(state) > 128:
            return _desktop_redirect(state="", error="oauth_state_invalid")

        flow_key = _cache_key("desktop-flow", state)
        consumed_state_key = _cache_key("desktop-flow-consumed", state)
        try:
            flow = cache.get(flow_key)
            if (
                not isinstance(flow, dict)
                or not secrets.compare_digest(str(flow.get("state") or ""), state)
                or not cache.add(consumed_state_key, True, timeout=DESKTOP_OAUTH_FLOW_TTL)
            ):
                logger.warning("Desktop Google OAuth callback rejected: state invalid or expired.")
                return _desktop_redirect(state=state, error="oauth_state_invalid")
            cache.delete(flow_key)
        except Exception:
            logger.exception("Desktop Google OAuth could not read temporary state.")
            return _desktop_redirect(state=state, error="oauth_unavailable")

        if request.query_params.get("error"):
            return _desktop_redirect(state=state, error="oauth_cancelled")
        code = str(request.query_params.get("code") or "").strip()
        if not code:
            return _desktop_redirect(state=state, error="oauth_code_missing")

        failure_stage = "token_exchange"
        try:
            id_token = _exchange_google_code(
                code=code,
                verifier=flow["google_verifier"],
                redirect_uri=settings.GOOGLE_OAUTH_DESKTOP_REDIRECT_URI,
            )
            failure_stage = "identity_verification"
            claims = _verified_google_claims(id_token=id_token, nonce=flow["nonce"])
            failure_stage = "account_linking"
            user = _find_existing_google_user(claims)

            ticket = secrets.token_urlsafe(32)
            if user is not None:
                ticket_record = {
                    "mode": "login",
                    "user_id": user.pk,
                    "desktop_challenge": flow["desktop_challenge"],
                }
            else:
                ticket_record = {
                    "mode": "google_otp",
                    "claims": {
                        "sub": claims["sub"],
                        "email": claims["email"].strip().lower(),
                        "name": str(claims.get("name") or "").strip()[:255],
                    },
                    "desktop_challenge": flow["desktop_challenge"],
                }

            ticket_key = _cache_key("desktop-ticket", ticket)
            cache.set(ticket_key, ticket_record, timeout=DESKTOP_OAUTH_TICKET_TTL)
            if cache.get(ticket_key) != ticket_record:
                raise RuntimeError("OAuth ticket cache unavailable")
            return _desktop_redirect(state=state, ticket=ticket)
        except Exception:
            error_code = {
                "token_exchange": "oauth_token_exchange_failed",
                "identity_verification": "oauth_identity_invalid",
                "account_linking": "oauth_account_failed",
            }[failure_stage]
            logger.exception(
                "Desktop Google OAuth failed at stage=%s; returning %s.",
                failure_stage,
                error_code,
            )
            return _desktop_redirect(state=state, error=error_code)


class GoogleDesktopTicketExchangeAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request):
        ticket = str(request.data.get("ticket") or "")
        verifier = str(request.data.get("code_verifier") or "")
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{43}", ticket)
            or not re.fullmatch(r"[A-Za-z0-9_-]{43}", verifier)
        ):
            return Response(
                {"status": "error", "message": "Kode login desktop tidak valid atau kedaluwarsa."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        ticket_key = _cache_key("desktop-ticket", ticket)
        try:
            ticket_record = cache.get(ticket_key)
            if (
                not isinstance(ticket_record, dict)
                or not secrets.compare_digest(
                    str(ticket_record.get("desktop_challenge") or ""),
                    _pkce_challenge(verifier),
                )
            ):
                return Response(
                    {"status": "error", "message": "Kode login desktop tidak valid atau kedaluwarsa."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            consumed_key = _cache_key("desktop-ticket-consumed", ticket)
            if not cache.add(consumed_key, True, timeout=DESKTOP_OAUTH_TICKET_TTL):
                return Response(
                    {"status": "error", "message": "Kode login desktop sudah digunakan."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            cache.delete(ticket_key)

            if ticket_record.get("mode") == "google_otp":
                claims = ticket_record.get("claims") or {}
                otp_challenge = issue_google_registration_otp(
                    google_sub=claims.get("sub", ""),
                    email=claims.get("email", ""),
                    name=claims.get("name", ""),
                )
                return Response(
                    {
                        "otp_required": True,
                        **otp_challenge,
                    },
                    status=status.HTTP_200_OK,
                )

            user = User.objects.get(pk=ticket_record["user_id"])
            if not user.is_active:
                raise User.DoesNotExist
        except OtpDeliveryUnavailable as exc:
            return Response(
                {"status": "error", "message": str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except User.DoesNotExist:
            return Response(
                {"status": "error", "message": "Akun login tidak lagi tersedia."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception:
            logger.exception("Desktop Google OAuth ticket exchange failed.")
            return Response(
                {"status": "error", "message": "Login Google sementara tidak tersedia."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        refresh = _token_pair(user)
        access, refresh_token = refresh
        return Response(
            {
                "access": access,
                "refresh": refresh_token,
                "user": {
                    "id": user.pk,
                    "nama": user.nama,
                    "username": user.username or "",
                    "nip_nim": user.nip_nim,
                    "role": user.role,
                    "email": user.email,
                    "phone": user.phone or "",
                    "avatar_url": user.avatar_url or "",
                    "google_linked": bool(user.google_sub),
                    "has_password": not is_unusable_password(user.password),
                    "student_email_verified": user.student_email_verified,
                    "campus_documents_enabled": can_access_campus_documents(user),
                },
            }
        )
