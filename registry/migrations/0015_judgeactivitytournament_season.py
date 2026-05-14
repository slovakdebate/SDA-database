from django.db import migrations, models


def backfill_activity_tournament_season(apps, schema_editor):
    JudgeActivityTournament = apps.get_model("registry", "JudgeActivityTournament")
    for tournament in JudgeActivityTournament.objects.all().only(
        "pk", "tournament_season", "season_name"
    ):
        season = (tournament.tournament_season or tournament.season_name or "")[:40]
        if season:
            tournament.season = season
            tournament.save(update_fields=["season"])


class Migration(migrations.Migration):

    dependencies = [
        ("registry", "0014_judge_activity_stats"),
    ]

    operations = [
        migrations.AddField(
            model_name="judgeactivitytournament",
            name="season",
            field=models.CharField(blank=True, db_index=True, default="", max_length=40),
            preserve_default=False,
        ),
        migrations.RunPython(
            backfill_activity_tournament_season,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
