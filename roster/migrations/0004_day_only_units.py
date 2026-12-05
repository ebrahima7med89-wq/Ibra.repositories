"""Physiotherapy and OPD work day shifts only (D): no N or DN, and no night minimums."""
from django.db import migrations

DAY_ONLY = ("Physiotherapy", "OPD")


def forwards(apps, schema_editor):
    SchedulingRules = apps.get_model("roster", "SchedulingRules")
    CoverageRule = apps.get_model("roster", "CoverageRule")
    SchedulingRules.objects.filter(unit__code__in=DAY_ONLY).update(allowed_codes="D")
    CoverageRule.objects.filter(unit__code__in=DAY_ONLY, shift="night").update(minimum=0)


class Migration(migrations.Migration):
    dependencies = [("roster", "0003_day_night_shift_colors")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
