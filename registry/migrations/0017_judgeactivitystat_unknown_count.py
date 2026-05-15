from django.db import migrations, models
from django.db.models import F


LEGACY_ACTIVITY_SOURCE_SYSTEM = "legacy-referee-table"


def move_legacy_panel_counts_to_unknown(apps, schema_editor):
    JudgeActivityStat = apps.get_model("registry", "JudgeActivityStat")
    JudgeActivityStat.objects.filter(
        activity_tournament__source_system=LEGACY_ACTIVITY_SOURCE_SYSTEM,
        unknown_count=0,
        panellist_count__gt=0,
    ).update(
        unknown_count=F("panellist_count"),
        panellist_count=0,
    )


def move_legacy_unknown_counts_to_panel(apps, schema_editor):
    JudgeActivityStat = apps.get_model("registry", "JudgeActivityStat")
    JudgeActivityStat.objects.filter(
        activity_tournament__source_system=LEGACY_ACTIVITY_SOURCE_SYSTEM,
        panellist_count=0,
        unknown_count__gt=0,
    ).update(
        panellist_count=F("unknown_count"),
        unknown_count=0,
    )


class Migration(migrations.Migration):

    dependencies = [
        ("registry", "0016_judge_profile_merge_aliases"),
    ]

    operations = [
        migrations.AddField(
            model_name="judgeactivitystat",
            name="unknown_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.RunPython(
            move_legacy_panel_counts_to_unknown,
            move_legacy_unknown_counts_to_panel,
        ),
    ]
