import re

from django.db import migrations

ALL_ZERO = re.compile(r"^0*$")


def clear_blank_rfid(apps, schema_editor):
    """An all-zero ID means "no RFID". Older versions stored it as if it were a real spool ID."""
    Filament = apps.get_model("bambu_run", "Filament")
    for field in ("tray_uuid", "tag_uid"):
        values = Filament.objects.exclude(**{field: None}).values_list(field, flat=True).distinct()
        blanks = [value for value in values if ALL_ZERO.match(value)]
        Filament.objects.filter(**{f"{field}__in": blanks}).update(**{field: None})


class Migration(migrations.Migration):

    dependencies = [
        ("bambu_run", "0010_filamentsnapshot_ordering_by_column"),
    ]

    operations = [
        migrations.RunPython(clear_blank_rfid, migrations.RunPython.noop),
    ]
