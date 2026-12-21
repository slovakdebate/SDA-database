import importlib

import django.db.models.deletion
from django.db import migrations, models

season_for_name = importlib.import_module(
    "registry.migrations.0037_backfill_tournament_assignment"
).season_for_name


def link_unlinked(apps, schema_editor):
    """Link activity rows written by old code after 0037 ran (during deploy)."""
    Season = apps.get_model("registry", "Season")
    Tournament = apps.get_model("registry", "Tournament")
    JudgeActivityTournament = apps.get_model("registry", "JudgeActivityTournament")

    rows = JudgeActivityTournament.objects.filter(tournament__isnull=True).select_related(
        "activity_season__season", "activity_region"
    )
    for row in rows.order_by("updated_at", "pk"):
        tournament, _created = Tournament.objects.get_or_create(
            source_system=row.source_system,
            tabbycat_id=row.source_tournament_id,
            defaults={
                "slug": row.tournament_slug,
                "name": row.tournament_name,
                "short_name": row.tournament_short_name,
                "season": row.season[:20],
            },
        )
        row.tournament = tournament
        row.save(update_fields=["tournament"])

        # The row's assignment only fills what the tournament lacks.
        if tournament.league_season_id is None and row.activity_season_id:
            tournament.league_season = row.activity_season
        if (
            tournament.region_id is None
            and row.activity_region_id
            and row.activity_region.season_id == tournament.league_season_id
        ):
            tournament.region_id = row.activity_region_id
        tournament.is_fsdl = tournament.is_fsdl or row.is_fsdl
        if tournament.season_ref_id is None:
            if tournament.league_season_id and tournament.league_season.season_id:
                tournament.season_ref_id = tournament.league_season.season_id
            else:
                tournament.season_ref = season_for_name(Season, row.season)
        if tournament.season_ref_id:
            tournament.season = Season.objects.get(pk=tournament.season_ref_id).name
        tournament.save(update_fields=["league_season", "region", "is_fsdl", "season_ref", "season"])


class Migration(migrations.Migration):
    # PostgreSQL refuses ALTER TABLE on rows updated earlier in the same
    # transaction (pending FK trigger events), so the backfill commits first.
    atomic = False

    dependencies = [
        ("registry", "0037_backfill_tournament_assignment"),
    ]

    operations = [
        migrations.RunPython(link_unlinked, migrations.RunPython.noop, atomic=True),
        migrations.AlterField(
            model_name="judgeactivitytournament",
            name="tournament",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="activity_records",
                to="registry.tournament",
            ),
        ),
        migrations.RemoveField(model_name="judgeactivitytournament", name="activity_season"),
        migrations.RemoveField(model_name="judgeactivitytournament", name="activity_region"),
        migrations.RemoveField(model_name="judgeactivitytournament", name="season"),
        migrations.RemoveField(model_name="judgeactivitytournament", name="is_fsdl"),
    ]
