import hashlib
import hmac
import re
import secrets
import uuid

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Student, User
from .provenance import is_unusable_password
from .student_status import can_access_campus_documents, ensure_student_profile, is_uin_student_email
from .username_utils import generate_unique_username, normalize_and_validate_username
from .netutils import get_client_ip, hit
from .otp_delivery import OtpDeliveryUnavailable, send_registration_otp

OTP_TTL_SECONDS = 300
OTP_MAX_ATTEMPTS = 5
OTP_MAX_SENDS_PER_DESTINATION_HOUR = 5
OTP_MAX_SENDS_PER_IP_HOUR = 15
OTP_DESTINATION_COOLDOWN_SECONDS = 60
STUDENT_EMAIL_DOMAIN = "student.uin-suka.ac.id"
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+$")
PHONE_PATTERN = re.compile(r"^\+[1-9]\d{7,14}$")


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _otp_digest(challenge_id: str, code: str) -> str:
    material = f"{challenge_id}:{code}".encode("utf-8")
    return hmac.new(settings.SECRET_KEY.encode("utf-8"), material, hashlib.sha256).hexdigest()


def _allow_send(key: str, limit: int) -> bool:
    if cache.add(key, 1, timeout=3600):
        return True
    try:
        return cache.incr(key) <= limit
    except ValueError:
        return cache.add(key, 1, timeout=3600)


def _user_payload(user: User) -> dict:
    return {
        "id": user.pk,
        "nama": user.nama,
        "username": user.username or "",
        "nip_nim": user.nip_nim or "",
        "role": user.role,
        "email": user.email,
        "phone": user.phone or "",
        "avatar_url": user.avatar_url or "",
        "google_linked": bool(user.google_sub),
        "has_password": not is_unusable_password(user.password),
        "student_email_verified": user.student_email_verified,
        "campus_documents_enabled": can_access_campus_documents(user),
    }


def _token_response(user: User) -> Response:
    refresh = RefreshToken()
    refresh["user_id"] = user.pk
    refresh["role"] = user.role
    refresh["nip_nim"] = user.nip_nim or ""
    return Response(
        {
            "message": "Pendaftaran terverifikasi dan akun tersimpan.",
            "access": str(refresh.access_token),
            "refresh": str(refresh),
            "user": _user_payload(user),
        },
        status=status.HTTP_201_CREATED,
    )




def issue_google_registration_otp(*, google_sub: str, email: str, name: str) -> dict:
    """Buat dan kirim challenge OTP 6 digit untuk pendaftar baru yang masuk via Google."""
    clean_email = str(email or "").strip().lower()
    clean_name = str(name or clean_email.split("@", 1)[0]).strip()[:255] or "Pengguna ASURA"
    role = "STUDENT" if is_uin_student_email(clean_email) else "GENERAL"
    code = f"{secrets.randbelow(1_000_000):06d}"
    send_registration_otp(channel="email", recipient=clean_email, code=code)

    challenge_id = secrets.token_urlsafe(24)
    cache.set(
        f"asura:registration-otp:challenge:{challenge_id}",
        {
            "role": role,
            "channel": "email",
            "destination": clean_email,
            "name": clean_name,
            "username": None,
            "google_sub": str(google_sub or "").strip() or None,
            "digest": _otp_digest(challenge_id, code),
            "attempts": 0,
        },
        timeout=OTP_TTL_SECONDS,
    )
    return {
        "challenge_id": challenge_id,
        "email": clean_email,
        "name": clean_name,
        "role": role,
        "expires_in": OTP_TTL_SECONDS,
        "message": (
            f"Kode verifikasi OTP 6 digit telah dikirim ke {clean_email}. "
            "Masukkan kode untuk mengaktifkan akun Google Anda."
        ),
    }


class RegistrationOtpRequestAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request):
        role = str(request.data.get("role") or "").strip().upper()
        channel = str(request.data.get("channel") or "").strip().lower()
        name = str(request.data.get("name") or "").strip()
        raw_username = request.data.get("username")
        destination = str(request.data.get("destination") or "").strip()

        errors = {}
        if role not in {"GENERAL", "STUDENT"}:
            errors["role"] = "Pilih jalur Umum atau Mahasiswa."
        if not name or len(name) > 255:
            errors["name"] = "Nama wajib diisi (maksimal 255 karakter)."
        cleaned_username, username_err = normalize_and_validate_username(raw_username)
        if username_err:
            errors["username"] = username_err
        if channel not in {"email", "phone"} or (role == "STUDENT" and channel != "email"):
            errors["channel"] = "Mahasiswa harus memakai email student UIN."
        if channel == "email":
            destination = destination.lower()
            try:
                validate_email(destination)
            except ValidationError:
                errors["destination"] = "Masukkan alamat email yang valid."
            if role == "STUDENT" and destination.rsplit("@", 1)[-1].casefold() != STUDENT_EMAIL_DOMAIN:
                errors["destination"] = "Pendaftaran mahasiswa hanya memakai email @student.uin-suka.ac.id."
        elif channel == "phone" and not PHONE_PATTERN.fullmatch(destination):
            errors["destination"] = "Gunakan nomor HP format internasional, contoh +6281234567890."
        if errors:
            return Response(
                {"status": "error", "message": "Periksa kembali data pendaftaran.", "errors": errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        ip_address = get_client_ip(request)
        dest_fingerprint = _fingerprint(f"{channel}:{destination}")
        ip_fingerprint = _fingerprint(ip_address)
        cooldown_key = f"asura:registration-otp:cooldown:{dest_fingerprint}"
        if (
            not _allow_send(f"asura:registration-otp:dest-rate:{dest_fingerprint}", OTP_MAX_SENDS_PER_DESTINATION_HOUR)
            or not _allow_send(f"asura:registration-otp:ip-rate:{ip_fingerprint}", OTP_MAX_SENDS_PER_IP_HOUR)
            or not cache.add(cooldown_key, True, timeout=OTP_DESTINATION_COOLDOWN_SECONDS)
        ):
            return Response(
                {"status": "error", "message": "Terlalu banyak permintaan kode. Tunggu sebentar lalu coba lagi."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        code = f"{secrets.randbelow(1_000_000):06d}"
        try:
            send_registration_otp(channel=channel, recipient=destination, code=code)
        except OtpDeliveryUnavailable as exc:
            return Response(
                {"status": "error", "message": str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        challenge_id = secrets.token_urlsafe(24)
        cache.set(
            f"asura:registration-otp:challenge:{challenge_id}",
            {
                "role": role,
                "channel": channel,
                "destination": destination,
                "name": name,
                "username": cleaned_username,
                "digest": _otp_digest(challenge_id, code),
                "attempts": 0,
            },
            timeout=OTP_TTL_SECONDS,
        )
        return Response(
            {
                "challenge_id": challenge_id,
                "message": "Jika tujuan dapat menerima kode, kode verifikasi telah dikirim dan berlaku 5 menit.",
                "expires_in": OTP_TTL_SECONDS,
            },
            status=status.HTTP_200_OK,
        )


class RegistrationOtpVerifyAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request):
        challenge_id = str(request.data.get("challenge_id") or "").strip()
        code = str(request.data.get("code") or "").strip()
        if not challenge_id or not re.fullmatch(r"\d{6}", code):
            return Response(
                {"status": "error", "message": "Kode verifikasi tidak valid atau kedaluwarsa."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        challenge_key = f"asura:registration-otp:challenge:{challenge_id}"
        lock_key = f"asura:registration-otp:consume:{challenge_id}"
        challenge = cache.get(challenge_key)
        if not challenge:
            return Response(
                {"status": "error", "message": "Kode verifikasi tidak valid atau kedaluwarsa."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Hitung percobaan secara atomik (tahan terhadap tebakan paralel) sebelum memeriksa kode.
        if hit(f"asura:registration-otp:attempts:{challenge_id}", OTP_TTL_SECONDS) > OTP_MAX_ATTEMPTS:
            cache.delete(challenge_key)
            return Response(
                {"status": "error", "message": "Kode verifikasi tidak valid atau kedaluwarsa."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not hmac.compare_digest(challenge["digest"], _otp_digest(challenge_id, code)):
            return Response(
                {"status": "error", "message": "Kode verifikasi tidak valid atau kedaluwarsa."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not cache.add(lock_key, True, timeout=30):
            return Response(
                {"status": "error", "message": "Kode sedang diproses. Silakan coba lagi."},
                status=status.HTTP_409_CONFLICT,
            )

        cache.delete(challenge_key)
        try:
            with transaction.atomic():
                destination = challenge["destination"]
                if challenge["channel"] == "email":
                    matches = list(
                        User.objects.select_for_update()
                        .filter(email__iexact=destination)
                        .order_by("pk")[:2]
                    )
                else:
                    matches = list(
                        User.objects.select_for_update()
                        .filter(phone=destination)
                        .order_by("pk")[:2]
                    )
                if len(matches) > 1:
                    return Response(
                        {"status": "error", "message": "Akun terkait tidak dapat dipastikan. Hubungi dukungan ASURA."},
                        status=status.HTTP_409_CONFLICT,
                    )

                user = matches[0] if matches else None
                role = challenge["role"]
                if user and not user.is_active:
                    return Response(
                        {"status": "error", "message": "Akun dinonaktifkan. Hubungi administrator ASURA."},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                if user and user.role in {"LECTURER", "ADMIN"}:
                    return Response(
                        {"status": "error", "message": "Akun terkait tidak dapat didaftarkan melalui jalur ini."},
                        status=status.HTTP_409_CONFLICT,
                    )
                if user is None:
                    nip_nim = None
                    if role == "STUDENT" and challenge["channel"] == "email":
                        local_part = destination.rsplit("@", 1)[0]
                        if re.fullmatch(r"[0-9]{11}", local_part) and not User.objects.filter(nip_nim=local_part).exists():
                            nip_nim = local_part
                    assigned_username = challenge.get("username")
                    if assigned_username and User.objects.filter(username__iexact=assigned_username).exists():
                        assigned_username = None
                    if not assigned_username:
                        assigned_username = generate_unique_username(
                            email=destination if challenge["channel"] == "email" else "",
                            name=challenge["name"],
                        )
                    pending_google_sub = str(challenge.get("google_sub") or "").strip() or None
                    if pending_google_sub and User.objects.filter(google_sub=pending_google_sub).exists():
                        pending_google_sub = None
                    user = User(
                        id=uuid.uuid4().hex,
                        nama=challenge["name"],
                        username=assigned_username,
                        password="!" + secrets.token_urlsafe(32),
                        nip_nim=nip_nim,
                        role=role,
                        email=destination if challenge["channel"] == "email" else "",
                        phone=destination if challenge["channel"] == "phone" else None,
                        google_sub=pending_google_sub,
                        student_email_verified=role == "STUDENT",
                        account_origin=User.AccountOrigin.APP_REGISTRATION,
                    )
                    user.save(force_insert=True)
                elif role == "STUDENT":
                    user.role = "STUDENT"
                    user.student_email_verified = True
                    local_part = destination.rsplit("@", 1)[0]
                    if (
                        not user.nip_nim
                        and re.fullmatch(r"[0-9]{11}", local_part)
                        and not User.objects.filter(nip_nim=local_part).exclude(pk=user.pk).exists()
                    ):
                        user.nip_nim = local_part
                    user.save(update_fields=["role", "student_email_verified", "nip_nim"])
                pending_google_sub = str(challenge.get("google_sub") or "").strip() or None
                if (
                    pending_google_sub
                    and not user.google_sub
                    and not User.objects.filter(google_sub=pending_google_sub).exclude(pk=user.pk).exists()
                ):
                    user.google_sub = pending_google_sub
                    user.save(update_fields=["google_sub"])
                if not user.username:
                    user.username = generate_unique_username(
                        email=user.email or "",
                        name=user.nama,
                        exclude_user_id=user.pk,
                    )
                    user.save(update_fields=["username"])
                if user.role == "STUDENT":
                    ensure_student_profile(user)
                return _token_response(user)
        finally:
            cache.delete(lock_key)
