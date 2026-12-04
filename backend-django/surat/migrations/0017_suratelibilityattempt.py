import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_verified_otp_accounts"),
        ("surat", "0016_asura_number_counter_scopes"),
    ]

    operations = [
        migrations.CreateModel(
            name="SuratEligibilityAttempt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kode_surat", models.CharField(max_length=50)),
                ("reason", models.CharField(max_length=500)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="eligibility_attempts",
                        to="accounts.user",
                    ),
                ),
            ],
            options={
                "db_table": "surat_eligibility_attempts",
                "indexes": [
                    models.Index(fields=["user", "kode_surat", "-created_at"], name="surat_elig_user__cc7061_idx"),
                ],
            },
        ),
    ]
