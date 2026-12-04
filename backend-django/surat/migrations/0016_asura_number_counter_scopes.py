from django.db import migrations, models


def backfill_counter_scopes(apps, schema_editor):
    Counter = apps.get_model("surat", "SuratNumberCounter")
    seen = {}
    for counter in Counter.objects.order_by("pk").iterator():
        faculty_scope = counter.fakultas_id or ""
        prodi_scope = counter.prodi_id or ""
        key = (
            counter.kode_surat_id,
            faculty_scope,
            prodi_scope,
            counter.tahun,
            counter.bulan,
        )
        previous = seen.get(key)
        if previous is not None:
            if counter.last_number > previous.last_number:
                previous.last_number = counter.last_number
                previous.save(update_fields=["last_number"])
            counter.delete()
            continue
        counter.fakultas_scope = faculty_scope
        counter.prodi_scope = prodi_scope
        counter.save(update_fields=["fakultas_scope", "prodi_scope"])
        seen[key] = counter


class Migration(migrations.Migration):
    dependencies = [
        ("surat", "0015_suratrequest_account_user"),
    ]

    operations = [
        migrations.AddField(
            model_name="suratnumbercounter",
            name="fakultas_scope",
            field=models.CharField(default="", max_length=50),
        ),
        migrations.AddField(
            model_name="suratnumbercounter",
            name="prodi_scope",
            field=models.CharField(default="", max_length=50),
        ),
        migrations.RunPython(backfill_counter_scopes, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="suratnumbercounter",
            constraint=models.UniqueConstraint(
                fields=("kode_surat", "fakultas_scope", "prodi_scope", "tahun", "bulan"),
                name="uniq_asura_number_scope_period",
            ),
        ),
        migrations.AlterField(
            model_name="suratrequest",
            name="nomor_surat_source",
            field=models.CharField(default="ASURA_LOCAL", max_length=30),
        ),
    ]
