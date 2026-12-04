import secrets
from django.contrib.auth.backends import BaseBackend
from django.contrib.auth.hashers import check_password, make_password
from .models import User


def _verify_and_upgrade_password(user: User, raw_password: str) -> bool:
    stored_password = user.password or ""
    if not stored_password or stored_password.startswith("!"):
        return False
    clean_password = str(raw_password).strip()
    if stored_password.startswith(("pbkdf2_", "argon2$", "bcrypt$", "scrypt$")):
        return check_password(raw_password, stored_password) or check_password(clean_password, stored_password)
    is_valid = (
        secrets.compare_digest(stored_password.encode("utf-8"), str(raw_password).encode("utf-8"))
        or secrets.compare_digest(stored_password.encode("utf-8"), clean_password.encode("utf-8"))
    )
    if is_valid:
        user.password = make_password(clean_password)
        try:
            user.save(update_fields=["password"])
        except Exception:
            pass
    return is_valid


class CustomUserAuthBackend(BaseBackend):
    """
    Autentikasi HANYA melalui Email atau Username (tidak menggunakan NIM/NIP).
    Akun dummy yang belum memiliki email aktif ditolak sampai administrator mengisi emailnya.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        raw_identifier = (
            username
            or kwargs.get("identifier")
            or kwargs.get("email")
            or kwargs.get("nip_nim")
        )
        if not raw_identifier or not password:
            return None

        identifier = str(raw_identifier).strip()
        if not identifier:
            return None

        # Wajib memiliki email aktif — akun dummy tanpa email tidak boleh login sebelum diaktifkan admin
        active_users = User.objects.filter(is_active=True).exclude(email="")

        candidates = []
        if "@" in identifier:
            candidates = list(active_users.filter(email__iexact=identifier)[:5])
        else:
            clean_handle = identifier.lstrip("@")
            candidates = list(active_users.filter(username__iexact=clean_handle)[:5])
            if not candidates:
                # Fallback ramah untuk akun lama ber-email yang belum menyetel @username (pakai nama persis)
                candidates = list(active_users.filter(nama__iexact=identifier)[:5])

        for candidate in candidates:
            if _verify_and_upgrade_password(candidate, password):
                return candidate
        return None

    def get_user(self, user_id):
        try:
            user = User.objects.get(pk=user_id)
            return user if user.is_active else None
        except User.DoesNotExist:
            return None
