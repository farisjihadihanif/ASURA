from django.contrib.auth.hashers import identify_hasher, make_password
from django.core.management.base import BaseCommand

from accounts.models import User


class Command(BaseCommand):
    help = "Hash semua kata sandi yang masih tersimpan sebagai teks biasa (idempoten, aman dijalankan berulang)."

    def handle(self, *args, **options):
        fixed = 0
        qs = User.objects.exclude(password="").exclude(password__startswith="!")
        for user in qs.iterator():
            stored = user.password or ""
            try:
                identify_hasher(stored)
                continue
            except ValueError:
                pass
            user.password = make_password(stored)
            user.save(update_fields=["password"])
            fixed += 1
        self.stdout.write(f"harden_passwords: {fixed} akun di-hash.")
