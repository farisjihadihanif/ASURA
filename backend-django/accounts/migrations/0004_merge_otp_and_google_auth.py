from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_verified_otp_accounts"),
        ("accounts", "0003_user_google_sub"),
    ]

    operations = []
