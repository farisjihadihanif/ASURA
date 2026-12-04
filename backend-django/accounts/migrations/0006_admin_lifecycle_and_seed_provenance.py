from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


def backfill_seed_origin(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    Student = apps.get_model("accounts", "Student")
    Lecturer = apps.get_model("accounts", "Lecturer")
    database = schema_editor.connection.alias

    for user in User.objects.using(database).filter(
        account_origin="UNKNOWN",
        nip_nim__isnull=False,
        password="!",
    ).iterator():
        identifier = user.nip_nim
        if not identifier or user.pk != f"U-{identifier}":
            continue
        is_seed_student = Student.objects.using(database).filter(
            nim=identifier,
            user_id=user.pk,
        ).exists()
        is_seed_lecturer = Lecturer.objects.using(database).filter(
            pk=f"L-{identifier}",
            user_id=user.pk,
        ).exists()
        if is_seed_student or is_seed_lecturer:
            User.objects.using(database).filter(pk=user.pk, account_origin="UNKNOWN").update(
                account_origin="SEED_IMPORT"
            )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0005_user_account_origin"),
    ]

    operations = [
        migrations.AlterField(
            model_name="user",
            name="account_origin",
            field=models.CharField(
                choices=[
                    ("UNKNOWN", "Unknown"),
                    ("APP_REGISTRATION", "Created through ASURA"),
                    ("ADMIN_CREATED", "Created by an ASURA administrator"),
                    ("SEED_IMPORT", "Seed/demo import"),
                ],
                default="UNKNOWN",
                max_length=24,
            ),
        ),
        migrations.AddField(
            model_name="user",
            name="is_active",
            field=models.BooleanField(default=True),
        ),
        migrations.CreateModel(
            name="AdminAuditEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("target_type", models.CharField(max_length=50)),
                ("target_id", models.CharField(max_length=100)),
                ("action", models.CharField(max_length=50)),
                ("reason", models.CharField(blank=True, default="", max_length=500)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                (
                    "actor",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="admin_audit_events",
                        to="accounts.user",
                    ),
                ),
            ],
            options={
                "db_table": "admin_audit_events",
                "indexes": [
                    models.Index(fields=["-created_at", "action"], name="admin_audit_time_action_idx"),
                ],
            },
        ),
        migrations.RunPython(backfill_seed_origin, migrations.RunPython.noop),
    ]
