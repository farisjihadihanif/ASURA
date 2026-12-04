# Generated for ASURA V3 account deletion retention fix

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0007_alter_studentcourse_lecturer'),
        ('surat', '0019_alter_suratapproval_approver_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='ttesignature',
            name='signer',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='accounts.lecturer'),
        ),
    ]
