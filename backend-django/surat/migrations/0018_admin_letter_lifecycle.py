import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0006_admin_lifecycle_and_seed_provenance"),
        ("surat", "0017_suratelibilityattempt"),
    ]

    operations = [
        migrations.AddField(
            model_name="suratrequest",
            name="admin_lifecycle_status",
            field=models.CharField(
                choices=[("ACTIVE", "Aktif"), ("ARCHIVED", "Diarsipkan"), ("VOIDED", "Dibatalkan")],
                db_index=True,
                default="ACTIVE",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="suratrequest",
            name="admin_lifecycle_reason",
            field=models.CharField(blank=True, default="", max_length=500),
        ),
        migrations.AddField(
            model_name="suratrequest",
            name="admin_lifecycle_changed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="suratrequest",
            name="admin_lifecycle_changed_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="admin_lifecycle_changes",
                to="accounts.user",
            ),
        ),
    ]
