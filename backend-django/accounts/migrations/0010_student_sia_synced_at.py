# Penanda waktu sinkronisasi data akademik dari SIA (null = masih data perkiraan ASURA)

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0009_user_username'),
    ]

    operations = [
        migrations.AddField(
            model_name='student',
            name='sia_synced_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
