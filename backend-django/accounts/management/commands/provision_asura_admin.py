from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import User


class Command(BaseCommand):
    help = "Promote an existing Google-linked account to ASURA ADMIN."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True, help="Exact email already verified through Google sign-in.")

    @transaction.atomic
    def handle(self, *args, **options):
        email = str(options["email"]).strip().lower()
        users = list(User.objects.select_for_update().filter(email__iexact=email).order_by("pk")[:2])
        if len(users) != 1 or not users[0].google_sub:
            raise CommandError(
                "A single existing Google-linked account with this email is required. "
                "Register and sign in with Google before provisioning admin access."
            )
        user = users[0]
        user.role = "ADMIN"
        user.save(update_fields=["role"])
        self.stdout.write(self.style.SUCCESS("Existing Google-linked account promoted to ADMIN."))
