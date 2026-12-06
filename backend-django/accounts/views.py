from django.contrib.auth import authenticate
from django.core.cache import cache
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from drf_spectacular.utils import extend_schema
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from .account_deletion import AccountDeletionError, SELF_DELETE_CONFIRMATION, permanently_delete_account
from .authentication import CustomJWTAuthentication
from .models import AdminAuditEvent, Lecturer, Student, User
from .netutils import fingerprint, get_client_ip, hit
from .provenance import is_unusable_password
from .serializers import (
    GetMeResponseSerializer,
    LoginResponseSuccessSerializer,
    LoginSerializer,
    LogoutRequestSerializer,
    LogoutSuccessSerializer,
    StandardErrorResponseSerializer,
)
from .student_status import can_access_campus_documents, ensure_student_profile, is_uin_student_email
from .username_utils import normalize_and_validate_username

MAX_AVATAR_URL_LENGTH = 550_000


def _validate_avatar_url(raw_avatar) -> tuple[str | None, str | None]:
    if raw_avatar is None:
        return None, None
    value = str(raw_avatar).strip()
    if value == "":
        return "", None
    if len(value) > MAX_AVATAR_URL_LENGTH:
        return None, "Ukuran foto profil terlalu besar (maksimal ~400 KB setelah kompresi)."
    allowed_prefixes = (
        "data:image/jpeg;base64,",
        "data:image/jpg;base64,",
        "data:image/png;base64,",
        "data:image/webp;base64,",
        "https://",
    )
    if not value.startswith(allowed_prefixes):
        return None, "Format foto profil tidak valid. Unggah gambar JPG, PNG, atau WebP (bukan SVG)."
    return value, None


def _build_me_payload(user_obj: User) -> dict:
    campus_enabled = can_access_campus_documents(user_obj)
    profile_data = {}
    if user_obj.role == "STUDENT":
        student = Student.objects.select_related("prodi", "fakultas").filter(user=user_obj).first()
        if student:
            profile_data = {
                "nim": student.nim,
                "prodi": student.prodi.nama_prodi,
                "fakultas": student.fakultas.nama_fakultas,
                "semester_aktif": student.semester_aktif,
                "tahun_akademik": student.tahun_akademik,
                "status_akademik": student.status_akademik,
                "status_pembayaran_ukt": student.status_pembayaran_ukt,
                "ipk_kumulatif": float(student.ipk_kumulatif or 0),
                "total_sks": student.total_sks,
                "total_sks_lulus": student.total_sks_lulus,
                "status_beasiswa_aktif": bool(student.status_beasiswa_aktif),
                "nama_beasiswa_aktif": student.nama_beasiswa_aktif or "",
                "status_krs_skripsi": bool(student.status_krs_skripsi),
                "catatan_pelanggaran_etik": bool(student.catatan_pelanggaran_etik),
                "status_disiplin_kampus": bool(student.status_disiplin_kampus),
                # Data akademik dianggap sudah sinkron bila SIA pernah mengisi IPK/SKS/KRS (default akun baru semuanya kosong).
                "sia_synced": bool(
                    (student.ipk_kumulatif or 0) > 0
                    or (student.total_sks_lulus or 0) > 0
                    or (student.krs_aktif_json or "").strip()
                ),
            }
    elif user_obj.role == "LECTURER":
        lecturer = Lecturer.objects.select_related("fakultas").filter(user=user_obj).first()
        if lecturer:
            profile_data = {
                "user_id": lecturer.user_id,
                "fakultas": lecturer.fakultas.nama_fakultas if lecturer.fakultas else None,
            }

    return {
        "id": user_obj.id,
        "nama": user_obj.nama,
        "username": user_obj.username or "",
        "nip_nim": user_obj.nip_nim or "",
        "role": user_obj.role,
        "email": user_obj.email,
        "phone": user_obj.phone or "",
        "avatar_url": user_obj.avatar_url or "",
        "google_linked": bool(user_obj.google_sub),
        "has_password": not is_unusable_password(user_obj.password),
        "student_email_verified": user_obj.student_email_verified,
        "campus_documents_enabled": campus_enabled,
        "profile": profile_data,
    }


class LoginAPIView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        request=LoginSerializer,
        responses={
            200: LoginResponseSuccessSerializer,
            400: StandardErrorResponseSerializer,
            401: StandardErrorResponseSerializer,
        },
    )
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {
                    "status": "error",
                    "message": "Validasi gagal",
                    "errors": serializer.errors,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        identifier = serializer.validated_data["identifier"]
        password = serializer.validated_data["password"]

        client_ip = get_client_ip(request)
        norm_identifier = str(identifier).strip().lower()
        k_pair = f"asura:login-fail:pair:{fingerprint(client_ip + '|' + norm_identifier)}"
        k_ip = f"asura:login-fail:ip:{fingerprint(client_ip)}"
        k_id = f"asura:login-fail:id:{fingerprint(norm_identifier)}"
        if cache.get(k_pair, 0) >= 8 or cache.get(k_ip, 0) >= 40 or cache.get(k_id, 0) >= 60:
            return Response(
                {
                    "status": "error",
                    "message": "Terlalu banyak percobaan masuk. Coba lagi dalam 15 menit.",
                    "errors": {"non_field_errors": ["Terlalu banyak percobaan masuk. Coba lagi dalam 15 menit."]},
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        user_obj = authenticate(username=identifier, password=password)

        if user_obj is None:
            for _k in (k_pair, k_ip, k_id):
                hit(_k, 900)
            return Response(
                {
                    "status": "error",
                    "message": "Email/username atau kata sandi salah. Pastikan akun sudah memiliki email aktif dan kata sandi.",
                    "errors": {
                        "non_field_errors": [
                            "Email/username atau kata sandi salah. Pastikan akun sudah memiliki email aktif dan kata sandi."
                        ]
                    },
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )

        cache.delete(k_pair)
        refresh = RefreshToken()
        refresh["user_id"] = user_obj.id
        refresh["role"] = user_obj.role
        refresh["nip_nim"] = user_obj.nip_nim or ""

        return Response(
            {
                "message": "Login berhasil",
                "refresh": str(refresh),
                "access": str(refresh.access_token),
                "user": _build_me_payload(user_obj),
            },
            status=status.HTTP_200_OK,
        )


class GetMeAPIView(APIView):
    authentication_classes = [CustomJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        request=GetMeResponseSerializer,
        responses={
            200: GetMeResponseSerializer,
            400: StandardErrorResponseSerializer,
            401: StandardErrorResponseSerializer,
        },
    )
    def get(self, request):
        return Response(_build_me_payload(request.user), status=status.HTTP_200_OK)

    def patch(self, request):
        user_obj = request.user
        allowed_fields = {"nama", "name", "username", "email", "avatar_url"}
        unknown_fields = set(request.data) - allowed_fields
        if unknown_fields:
            return Response(
                {"message": "Bidang profil yang diminta tidak dapat diubah."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        update_fields = []

        if "nama" in request.data or "name" in request.data:
            raw_name = request.data.get("nama") if "nama" in request.data else request.data.get("name")
            nama = str(raw_name or "").strip()
            if not nama or len(nama) > 255:
                return Response(
                    {"message": "Nama wajib diisi dan maksimal 255 karakter."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if nama != user_obj.nama:
                user_obj.nama = nama
                update_fields.append("nama")

        if "username" in request.data:
            cleaned_username, username_err = normalize_and_validate_username(
                request.data.get("username"),
                exclude_user_id=user_obj.pk,
            )
            if username_err:
                return Response({"message": username_err}, status=status.HTTP_400_BAD_REQUEST)
            if cleaned_username != user_obj.username:
                user_obj.username = cleaned_username
                update_fields.append("username")

        if "email" in request.data and request.data.get("email") is not None:
            email = str(request.data.get("email") or "").strip().lower()
            if email:
                if len(email) > 254:
                    return Response(
                        {"message": "Email maksimal 254 karakter."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                try:
                    validate_email(email)
                except ValidationError:
                    return Response(
                        {"message": "Format email tidak valid."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if User.objects.filter(email__iexact=email).exclude(pk=user_obj.pk).exists():
                    return Response(
                        {"message": "Email sudah terhubung ke akun ASURA lain."},
                        status=status.HTTP_409_CONFLICT,
                    )
            if email != (user_obj.email or "").lower():
                user_obj.email = email
                update_fields.append("email")
                if user_obj.role == "STUDENT" and is_uin_student_email(email) and not user_obj.student_email_verified:
                    user_obj.student_email_verified = True
                    update_fields.append("student_email_verified")

        if "avatar_url" in request.data:
            avatar_value, avatar_err = _validate_avatar_url(request.data.get("avatar_url"))
            if avatar_err:
                return Response({"message": avatar_err}, status=status.HTTP_400_BAD_REQUEST)
            if avatar_value is not None and avatar_value != (user_obj.avatar_url or ""):
                user_obj.avatar_url = avatar_value
                update_fields.append("avatar_url")

        if update_fields:
            user_obj.save(update_fields=update_fields)
            if user_obj.role == "STUDENT":
                ensure_student_profile(user_obj)

        return Response(_build_me_payload(user_obj), status=status.HTTP_200_OK)


class ChangeOwnPasswordAPIView(APIView):
    """
    Ganti / buat kata sandi mandiri (POST /api/accounts/me/password/).
    Mencatat riwayat ke Audit Admin tanpa pernah menyimpan atau menampilkan isi kata sandi baru.
    """

    authentication_classes = [CustomJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        user_obj = request.user
        rate_key = f"asura:pwd-change:{user_obj.pk}"
        attempts = cache.get(rate_key, 0)
        if attempts >= 10:
            return Response(
                {"message": "Terlalu banyak percobaan perubahan kata sandi. Coba lagi dalam 15 menit."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        cache.set(rate_key, attempts + 1, timeout=900)
        had_password = not is_unusable_password(user_obj.password)

        current_password = str(request.data.get("current_password") or "")
        new_password = str(request.data.get("new_password") or "")
        confirm_password = request.data.get("confirm_password")

        if had_password:
            if not current_password:
                return Response(
                    {"message": "Kata sandi saat ini wajib diisi."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            stored = user_obj.password or ""
            if stored.startswith(("pbkdf2_", "argon2$", "bcrypt$", "scrypt$")):
                matches = check_password(current_password, stored) or check_password(current_password.strip(), stored)
            else:
                matches = current_password == stored or current_password.strip() == stored
            if not matches:
                return Response(
                    {"message": "Kata sandi saat ini tidak sesuai."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        clean_new = new_password.strip()
        if len(clean_new) < 6 or len(clean_new) > 128:
            return Response(
                {"message": "Kata sandi baru minimal 6 karakter dan maksimal 128 karakter."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if confirm_password is not None and str(confirm_password).strip() != clean_new:
            return Response(
                {"message": "Konfirmasi kata sandi baru tidak cocok."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if had_password and check_password(clean_new, user_obj.password):
            return Response(
                {"message": "Kata sandi baru harus berbeda dari kata sandi saat ini."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user_obj.password = make_password(clean_new)
        user_obj.save(update_fields=["password"])

        AdminAuditEvent.objects.create(
            actor=user_obj,
            target_type="USER",
            target_id=user_obj.pk,
            action="USER_PASSWORD_CHANGED" if had_password else "USER_PASSWORD_SET",
            reason=(
                "Pengguna mengganti kata sandi secara mandiri"
                if had_password
                else "Pengguna membuat kata sandi awal secara mandiri"
            ),
            metadata={
                "role": user_obj.role,
                "method": "self_service",
                "had_previous_password": had_password,
                "password_disclosed": False,
            },
        )

        return Response(
            {
                "status": "success",
                "message": (
                    "Kata sandi berhasil diperbarui. Aktivitas tercatat di log audit tanpa menampilkan sandi Anda."
                    if had_password
                    else "Kata sandi berhasil dibuat. Anda sekarang dapat masuk memakai email atau username."
                ),
                "has_password": True,
            },
            status=status.HTTP_200_OK,
        )


class LogoutAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        request=LogoutRequestSerializer,
        responses={
            200: LogoutSuccessSerializer,
            400: StandardErrorResponseSerializer,
            401: StandardErrorResponseSerializer,
        },
    )
    def post(self, request):
        try:
            refresh_token = request.data.get("refresh")
            if not refresh_token:
                return Response(
                    {
                        "status": "error",
                        "message": "Otentikasi token gagal",
                        "errors": {"refresh": ["Refresh token wajib disertakan."]},
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            token = RefreshToken(refresh_token)
            token.blacklist()

            return Response(
                {"status": "success", "message": "Logout berhasil. Sesi telah diakhiri."},
                status=status.HTTP_200_OK,
            )
        except TokenError:
            return Response(
                {
                    "status": "error",
                    "message": "Otentikasi token gagal",
                    "errors": {"refresh": ["Token tidak valid atau sudah kedaluwarsa."]},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            return Response(
                {
                    "status": "error",
                    "message": "Terjadi kesalahan.",
                    "errors": {"refresh": [str(e)]},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class TokenRefreshAPIView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        refresh_token = request.data.get("refresh")
        if not refresh_token:
            return Response(
                {
                    "status": "error",
                    "message": "Refresh token wajib disertakan.",
                    "errors": {"refresh": ["This field is required."]},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            token = RefreshToken(refresh_token)
            user_id = token.get("user_id")
            user_obj = User.objects.filter(pk=user_id).first()
            if not user_obj or not user_obj.is_active:
                return Response(
                    {"status": "error", "message": "Pengguna tidak ditemukan."},
                    status=status.HTTP_401_UNAUTHORIZED,
                )

            access = token.access_token
            access["user_id"] = user_obj.id
            access["role"] = user_obj.role
            access["nip_nim"] = user_obj.nip_nim
            return Response({"access": str(access)}, status=status.HTTP_200_OK)
        except TokenError:
            return Response(
                {"status": "error", "message": "Refresh token tidak valid atau sudah kedaluwarsa."},
                status=status.HTTP_401_UNAUTHORIZED,
            )


class SelfDeleteAccountAPIView(APIView):
    authentication_classes = [CustomJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def delete(self, request):
        if str(request.data.get("confirmation") or "").strip() != SELF_DELETE_CONFIRMATION:
            return Response(
                {"message": f"Ketik {SELF_DELETE_CONFIRMATION} untuk menghapus akun secara permanen."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            permanently_delete_account(
                user_id=request.user.pk,
                actor=request.user,
                action="ACCOUNT_SELF_DELETED",
                reason="Penghapusan mandiri oleh pemilik akun",
            )
        except AccountDeletionError as exc:
            return Response({"message": str(exc)}, status=exc.status_code)
        return Response(status=status.HTTP_204_NO_CONTENT)
