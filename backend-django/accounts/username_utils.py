import re
from .models import User

USERNAME_PATTERN = re.compile(r"^[a-zA-Z0-9._-]{3,50}$")


def normalize_and_validate_username(raw_value, *, exclude_user_id: str | None = None) -> tuple[str | None, str | None]:
    """
    Validasi username opsional.
    Mengembalikan (cleaned_username_or_None, error_message_or_None).
    """
    if raw_value is None:
        return None, None
    cleaned = str(raw_value).strip().lstrip("@").lower()
    if cleaned == "":
        return None, None
    if "@" in cleaned or not USERNAME_PATTERN.fullmatch(cleaned):
        return (
            None,
            "Username harus 3–50 karakter dan hanya boleh berisi huruf, angka, titik (.), garis bawah (_), atau tanda hubung (-).",
        )
    qs = User.objects.filter(username__iexact=cleaned)
    if exclude_user_id:
        qs = qs.exclude(pk=exclude_user_id)
    if qs.exists():
        return None, "Username sudah digunakan oleh akun lain."
    return cleaned, None


def generate_unique_username(*, email: str = "", name: str = "", exclude_user_id: str | None = None) -> str:
    """Buat username unik otomatis dari bagian depan email atau nama."""
    seed = ""
    if email and "@" in email:
        seed = email.split("@", 1)[0]
    if not seed:
        seed = name or "user"
    base = re.sub(r"[^a-z0-9._-]+", ".", seed.strip().lower()).strip("._-")
    if len(base) < 3:
        base = f"{base or 'user'}.asura"
    base = base[:40]

    candidate = base
    suffix = 1
    while True:
        qs = User.objects.filter(username__iexact=candidate)
        if exclude_user_id:
            qs = qs.exclude(pk=exclude_user_id)
        if not qs.exists():
            return candidate
        suffix += 1
        candidate = f"{base[:36]}{suffix}"
