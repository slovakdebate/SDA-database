"""Imports suggest a tournament's season; staff own it afterwards."""

from .models import (
    ActivityLeagueSeason,
    ActivitySeasonRegion,
    Season,
    Tournament,
)
from .services import activity_league_from_payload


def suggest_assignment(
    tournament,
    *,
    season_name="",
    held_on=None,
    league_name="",
    league_slug="",
    region_name="",
    region_slug="",
    is_fsdl=None,
    created=False,
):
    """Fill the tournament's empty assignment fields; return the changed ones.

    Needs a transaction. The row is locked and reloaded, so unsaved changes on
    ``tournament`` are lost.
    """
    # Staff may have saved the row since the importer loaded it.
    tournament.refresh_from_db(from_queryset=Tournament.objects.select_for_update())
    changed = []

    if tournament.league_season_id is None and season_name and (league_name or league_slug):
        league = activity_league_from_payload(league_name=league_name, league_slug=league_slug)
        league_season = (
            ActivityLeagueSeason.objects.filter(league=league, name__iexact=season_name).first()
            if league
            else None
        )
        # A league season whose Season differs from the staff-set one does not match.
        if league_season and tournament.season_ref_id in (None, league_season.season_id):
            tournament.league_season = league_season
            changed.append("league_season")
            if league_season.season_id and tournament.season_ref_id is None:
                tournament.season_ref = league_season.season
                changed.append("season_ref")

    if tournament.season_ref_id is None:
        season = Season.objects.for_name(season_name) or Season.objects.for_date(held_on)
        if season:
            tournament.season_ref = season
            changed.append("season_ref")

    if tournament.region_id is None and tournament.league_season_id:
        regions = ActivitySeasonRegion.objects.filter(season_id=tournament.league_season_id)
        region = (region_slug and regions.filter(slug__iexact=region_slug).first()) or (
            region_name and regions.filter(name__iexact=region_name).first()
        )
        if region:
            tournament.region = region
            changed.append("region")

    if created and is_fsdl is not None and tournament.is_fsdl != is_fsdl:
        tournament.is_fsdl = is_fsdl
        changed.append("is_fsdl")

    if changed:
        tournament.save(update_fields=changed + ["updated_at"])
    return changed


def tournament_for_activity(source_system, values):
    """Get or create the Tournament for an activity row's field values."""
    return Tournament.objects.get_or_create(
        source_system=source_system,
        tabbycat_id=values["source_tournament_id"],
        defaults={
            "slug": values["tournament_slug"],
            "name": values["tournament_name"],
            "short_name": values.get("tournament_short_name", ""),
        },
    )
