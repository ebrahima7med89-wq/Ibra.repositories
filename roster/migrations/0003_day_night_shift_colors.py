"""Day/night shift palette: day shifts warm, night shifts night blue, leave quiet.
Only codes still on the old default color change, so colors set by hand stay."""
from django.db import migrations

OLD = {'D': '#fff4c2', 'N': '#cfe0ff', 'DN': '#d9c8ff', 'M': '#ffe3c2', '10': '#fde7a8', 'OT': '#ffc9c9', 'PH': '#c8f0d4', 'AL': '#a8e6be', 'SL': '#f7d1e3', 'ML': '#f1c4f5', 'UL': '#e3e3e3', 'R': '#eef1f4', 'RESIGN': '#9aa3ad'}
NEW = {'D': '#fde4a6', 'N': '#b8c5ec', 'DN': '#a5b4e3', 'M': '#feeec9', '10': '#fbdcae', 'OT': '#f6c9a6', 'PH': '#d3ead9', 'AL': '#bfe3cb', 'SL': '#f3d9d6', 'ML': '#e7e0ef', 'UL': '#e5e7eb', 'R': '#f1f3f5', 'RESIGN': '#c4c9d0'}


def forwards(apps, schema_editor):
    ShiftCode = apps.get_model("roster", "ShiftCode")
    for code, color in OLD.items():
        ShiftCode.objects.filter(code=code, color__iexact=color).update(color=NEW[code])


def backwards(apps, schema_editor):
    ShiftCode = apps.get_model("roster", "ShiftCode")
    for code, color in NEW.items():
        ShiftCode.objects.filter(code=code, color__iexact=color).update(color=OLD[code])


class Migration(migrations.Migration):
    dependencies = [("roster", "0002_assignment_locked_assignment_source_leaverequest_and_more")]
    operations = [migrations.RunPython(forwards, backwards)]
