from django.apps import AppConfig
from django.db.backends.signals import connection_created


def _configure_sqlite_wal(sender, connection, **kwargs):
    if connection.vendor == "sqlite":
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA busy_timeout=15000;")


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"

    def ready(self):
        import accounts.authentication  # noqa: F401
        connection_created.connect(_configure_sqlite_wal, dispatch_uid="asura_sqlite_wal")
