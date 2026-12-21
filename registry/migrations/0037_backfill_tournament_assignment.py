from django.db import migrations
from django.db.models import F

from registry.seasons import normalize_season_name, season_bounds, season_slug_for_name


def season_for_name(Season, name):
    """Historical-model copy of SeasonManager.for_name."""
    canonical = normalize_season_name(name)
    if not canonical:
        return None
    starts_on, ends_on = season_bounds(canonical)
    season, _created = Season.objects.get_or_create(
        name=canonical,
        defaults={"slug": season_slug_for_name(canonical), "starts_on": starts_on, "ends_on": ends_on},
    )
    return season


def league_season_label(league_season):
    return f"{league_season.league.name} / {league_season.name}"


def region_label(region):
    return f"{league_season_label(region.season)} / {region.name}"


def report_dropped(tournament, field, label, kept, candidates):
    """Print the rows' values that lost to the one the tournament ends up with."""
    dropped = sorted({label(value) for value in candidates if value is not None and value != kept})
    if dropped:
        stays = f'"{label(kept)}"' if kept else "none"
        values = ", ".join(f'"{value}"' for value in dropped)
        print(f"conflict: {tournament.pk} {tournament.name}: {field} stays {stays}, dropped {values}")


def backfill(apps, schema_editor):
    Season = apps.get_model("registry", "Season")
    Tournament = apps.get_model("registry", "Tournament")
    JudgeActivityTournament = apps.get_model("registry", "JudgeActivityTournament")

    # Steps 2-3: link every activity row; merge the rows' assignment into
    # whatever the tournament lacks, never overwriting a set field.
    groups = {}
    for row in JudgeActivityTournament.objects.select_related(
        "activity_season__league", "activity_region__season__league"
    ).order_by("updated_at", "pk"):
        groups.setdefault((row.source_system, row.source_tournament_id), []).append(row)
    for (source_system, tabbycat_id), rows in groups.items():
        newest = rows[-1]
        tournament, _created = Tournament.objects.get_or_create(
            source_system=source_system,
            tabbycat_id=tabbycat_id,
            defaults={
                "slug": newest.tournament_slug,
                "name": newest.tournament_name,
                "short_name": newest.tournament_short_name,
                # Readers move to tournament__season, so a new row keeps the activity's season text.
                "season": newest.season[:20],
            },
        )
        JudgeActivityTournament.objects.filter(pk__in=[row.pk for row in rows]).update(tournament=tournament)

        # Per field, the newest row that has a value wins.
        league_rows = [row for row in rows if row.activity_season_id]
        if tournament.league_season_id is None and league_rows:
            tournament.league_season_id = league_rows[-1].activity_season_id
        region_rows = [
            row for row in rows
            if row.activity_region_id and row.activity_region.season_id == tournament.league_season_id
        ]
        if tournament.region_id is None and region_rows:
            tournament.region_id = region_rows[-1].activity_region_id
        tournament.is_fsdl = tournament.is_fsdl or newest.is_fsdl
        tournament.save(update_fields=["league_season", "region", "is_fsdl"])

        report_dropped(
            tournament, "league season", league_season_label,
            tournament.league_season, [row.activity_season for row in rows],
        )
        report_dropped(
            tournament, "region", region_label,
            tournament.region, [row.activity_region for row in rows],
        )
        if any(row.is_fsdl != tournament.is_fsdl for row in rows):
            values = ", ".join(f"{row.pk}={row.is_fsdl}" for row in rows)
            print(
                f"is_fsdl differs: {tournament.pk} {tournament.name}: "
                f"activity rows {values}, result {tournament.is_fsdl}"
            )

    # Steps 4-5: season_ref, then season text only where season_ref is set.
    reported_league_seasons = set()
    for tournament in Tournament.objects.select_related("league_season__season").order_by("pk"):
        old_season = tournament.season
        league_season = tournament.league_season
        unassigned = tournament.season_ref_id is None  # a set season_ref is kept
        if unassigned and league_season is not None:
            if league_season.season is None:
                league_season.season = season_for_name(Season, league_season.name)
                if league_season.season is not None:
                    league_season.save(update_fields=["season"])
                elif league_season.pk not in reported_league_seasons:
                    reported_league_seasons.add(league_season.pk)
                    print(f"no Season for league season: {league_season.pk} {league_season.name}")
            tournament.season_ref = league_season.season
        elif unassigned:
            tournament.season_ref = season_for_name(Season, old_season)
        if tournament.season_ref is not None:
            tournament.season = tournament.season_ref.name
            if tournament.season != old_season:
                print(f'season changed: {tournament.pk} {tournament.name}: "{old_season}" -> "{tournament.season}"')
        if old_season and not tournament.source_season:
            tournament.source_season = old_season
        tournament.save(update_fields=["season_ref", "season", "source_season"])

    # Public pages showed the row's own season; they now show the tournament's.
    for row in (
        JudgeActivityTournament.objects.exclude(season=F("tournament__season"))
        .select_related("tournament")
        .order_by("tournament_id", "pk")
    ):
        print(
            f"activity row season differs: {row.tournament_id} {row.tournament.name}: "
            f'row {row.pk} "{row.season}" -> "{row.tournament.season}"'
        )


class Migration(migrations.Migration):

    dependencies = [
        ("registry", "0036_tournament_assignment"),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
