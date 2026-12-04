from .models import Lecturer, Student, User


def has_deterministic_seed_signature(user: User) -> bool:
    """Recognize only account rows carrying the seed command's exact structural markers."""
    identifier = user.nip_nim
    if not identifier or user.pk != f"U-{identifier}" or user.password != "!":
        return False
    return Student.objects.filter(nim=identifier, user_id=user.pk).exists() or Lecturer.objects.filter(
        pk=f"L-{identifier}",
        user_id=user.pk,
    ).exists()


def backfill_deterministic_seed_accounts() -> int:
    updated = 0
    candidates = User.objects.filter(
        account_origin=User.AccountOrigin.UNKNOWN,
        nip_nim__isnull=False,
        password="!",
    ).iterator()
    for user in candidates:
        if has_deterministic_seed_signature(user):
            updated += User.objects.filter(
                pk=user.pk,
                account_origin=User.AccountOrigin.UNKNOWN,
            ).update(account_origin=User.AccountOrigin.SEED_IMPORT)
    return updated
