from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.provenance import backfill_deterministic_seed_accounts
from accounts.models import User


class Command(BaseCommand):
    help = "Safely label only rows matching the deterministic seed account signature."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Apply the narrow provenance update.")

    def handle(self, *args, **options):
        candidates = User.objects.filter(
            account_origin=User.AccountOrigin.UNKNOWN,
            nip_nim__isnull=False,
            password="!",
        ).iterator()
        candidate_ids = [
            user.pk
            for user in candidates
            if self._has_signature(user)
        ]
        if not options["apply"]:
            self.stdout.write(f"{len(candidate_ids)} akun cocok; tidak ada perubahan (dry-run).")
            return
        with transaction.atomic():
            updated = User.objects.filter(
                pk__in=candidate_ids,
                account_origin=User.AccountOrigin.UNKNOWN,
            ).update(account_origin=User.AccountOrigin.SEED_IMPORT)
        self.stdout.write(self.style.SUCCESS(f"{updated} akun seed terverifikasi ditandai; lainnya tetap tidak berubah."))

    @staticmethod
    def _has_signature(user):
        from accounts.provenance import has_deterministic_seed_signature

        return has_deterministic_seed_signature(user)
