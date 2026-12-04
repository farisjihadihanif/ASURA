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
        "nip_nim": user.nip_nim or "",
        "role": user.role,
        "email": user.email,
        "phone": user.phone or "",
        "student_email_verified": user.student_email_verified,
        "campus_documents_enabled": bool(
            user.role == "STUDENT"
            and user.student_email_verified
            and user.google_sub
            and Student.objects.filter(user=user).exists()
            and getattr(settings, "STUDENT_STATUS_PROVIDER", "")
        ),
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


class RegistrationOtpRequestAPIView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request):
        role = str(request.data.get("role") or "").strip().upper()
        channel = str(request.data.get("channel") or "").strip().lower()
        name = str(request.data.get("name") or "").strip()
        destination = str(request.data.get("destination") or "").strip()

        errors = {}
        if role not in {"GENERAL", "STUDENT"}:
            errors["role"] = "Pilih jalur Umum atau Mahasiswa."
        if not name or len(name) > 255:
            errors["name"] = "Nama wajib diisi (maksimal 255 karakter)."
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

        ip_address = request.META.get("REMOTE_ADDR", "unknown")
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
        if not hmac.compare_digest(challenge["digest"], _otp_digest(challenge_id, code)):
            challenge["attempts"] += 1
            if challenge["attempts"] >= OTP_MAX_ATTEMPTS:
                cache.delete(challenge_key)
            else:
                cache.set(challenge_key, challenge, timeout=OTP_TTL_SECONDS)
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
                    user = User(
                        id=uuid.uuid4().hex,
                        nama=challenge["name"],
                        password="!" + secrets.token_urlsafe(32),
                        nip_nim=nip_nim,
                        role=role,
                        email=destination if challenge["channel"] == "email" else "",
                        phone=destination if challenge["channel"] == "phone" else None,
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
                return _token_response(user)
        finally:
            cache.delete(lock_key)
