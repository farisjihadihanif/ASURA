import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0003_user_google_sub"),
        ("surat", "0014_v2_numbering_metadata"),
    ]

    operations = [
        migrations.AddField(
            model_name="suratrequest",
            name="account_user",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="personal_surats",
                to="accounts.user",
            ),
        ),
    ]
