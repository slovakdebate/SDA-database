"""The public Výsledky part of Databáza SDA.

Every view here goes through registry/domain/publication.py: nothing is shown
to the public unless the Zverejňovanie settings allow it, and staff see
everything with markers for what the public cannot see.

The public part is a database, not a showcase: it lists what Tabbycat
published, as published. It never ranks clubs or schools and never picks out
a "leader" on its own (debaters don't debate for their institution).
"""

from django.contrib.auth.decorators import login_not_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _

from .domain import publication
from .navigation import admin_home_url
from .models import PublicationSettings, SeasonBreakSnapshot, Tournament
from .public_tournaments import listed_tournaments


# Rows shown under each region on the overview: everyone above the line and
# this many below it. The region page shows the full ranking.
ROWS_BELOW_CUT = 2

# Tournaments listed on Domov.
LATEST_TOURNAMENTS = 8


def _sections(user):
    """Domov's section list: only sections that exist and may be shown."""
    sections = []
    if publication.any_tournament_visible(user):
        sections.append({
            "title": _("Turnaje"),
            "url": reverse("tournament_list"),
            "hidden": not publication.any_tournament_visible(None),
        })
    if publication.can_show(user, "motion_statistics"):
        sections.append({
            "title": _("Tézy"),
            "url": reverse("motion_archive"),
            "hidden": publication.hidden_from_public("motion_statistics"),
        })
    if publication.can_show(user, "person_pages"):
        sections.append({
            "title": _("Ľudia"),
            "url": reverse("person_list"),
            "hidden": publication.hidden_from_public("person_pages"),
        })
    return sections


@login_not_required
def public_home(request):
    """Domov: the entry point to the database."""
    settings = PublicationSettings.load()
    user = request.user
    if not settings.site_public and not user.is_authenticated:
        return redirect(f"{reverse('login')}?next={request.path}")
    admin_url = None if "vysledky" in request.GET else admin_home_url(user)
    if admin_url:
        return redirect(admin_url)
    sections = _sections(user)
    leagues = []
    standings = None
    if publication.can_show(user, "league_standings", settings=settings):
        snapshots = SeasonBreakSnapshot.objects
        latest_season = snapshots.order_by("-season").values_list("season", flat=True).first()
        if latest_season:
            current = snapshots.filter(season=latest_season).order_by("league_name")
            leagues = list(current.only("league_slug", "league_name", "season"))
            slug = request.GET.get("liga")
            standings = next((item for item in leagues if item.league_slug == slug), None)
            if not standings and leagues:
                standings = leagues[0]
    staff = publication.is_staff_viewer(user)
    latest = []
    if publication.any_tournament_visible(user):
        # shortcut: filters visibility in Python over all tournaments; fine for SDA's few hundred.
        latest = publication.visible_tournaments(user, listed_tournaments(), settings)[:LATEST_TOURNAMENTS]
        if staff:
            for tournament in latest:
                tournament.staff_marker = publication.staff_marker("tournaments", tournament, settings)
    if publication.can_show(user, "person_pages"):
        search = {"url": reverse("person_list"), "label": _("Hľadať osobu"), "can_switch": bool(latest)}
    elif latest:
        search = {"url": reverse("tournament_list"), "label": _("Hľadať turnaj")}
    else:
        search = None
    return render(
        request,
        "registry/public/home.html",
        {
            "sections": sections,
            "standings": standings,
            "leagues": leagues,
            "standings_hidden": standings and publication.hidden_from_public("league_standings", settings=settings),
            "latest": latest,
            "search": search,
            "site_public": settings.site_public,
            "is_staff_viewer": staff,
        },
    )


def _rows(ranking, slots, limit=None):
    rows = []
    for index, row in enumerate(ranking):
        if limit is not None and index >= limit:
            break
        rows.append({**row, "cut": slots > 0 and index == slots - 1 and index < len(ranking) - 1})
    return rows


def _region_preview(region):
    ranking = region.get("ranking") or []
    slots = region.get("slots", 0)
    last_advancing = max((i for i, row in enumerate(ranking) if row.get("advancing")), default=-1)
    limit = max(slots, last_advancing + 1) + ROWS_BELOW_CUT
    return {
        **region,
        "rows": _rows(ranking, slots, limit),
        "total": len(ranking),
        "more": len(ranking) > limit,
    }


def _seasons():
    return list(
        SeasonBreakSnapshot.objects.order_by("-season").values_list("season", flat=True).distinct()
    )


def _season_tournaments(user, snapshot):
    queryset = Tournament.objects.filter(
        season=snapshot.season, league_slug=snapshot.league_slug, results_imported_at__isnull=False
    ).order_by("starts_on", "name")
    return publication.visible_tournaments(user, queryset)


@publication.public_view("league_standings")
def season_overview(request):
    """Prehľad sezóny: who advances in each region, per league."""
    seasons = _seasons()
    if not seasons:
        return render(request, "registry/public/season.html", {"seasons": [], "snapshot": None})
    season = request.GET.get("sezona", "").replace("-", "/") or seasons[0]
    if season not in seasons:
        raise Http404
    snapshots = list(SeasonBreakSnapshot.objects.filter(season=season).order_by("league_name"))
    snapshot = next((s for s in snapshots if s.league_slug == request.GET.get("liga")), snapshots[0])
    regions = [_region_preview(region) for region in snapshot.regions]
    return render(
        request,
        "registry/public/season.html",
        {
            "season": season,
            "season_param": season.replace("/", "-"),
            "seasons": seasons,
            "season_choices": [{"value": item.replace("/", "-"), "label": item} for item in seasons],
            "snapshots": snapshots,
            "snapshot": snapshot,
            "regions": regions,
            "tournaments": _season_tournaments(request.user, snapshot),
            "hidden_from_public": publication.hidden_from_public("league_standings"),
        },
    )


@publication.public_view("league_standings")
def season_region(request, snapshot_id, region_id=None):
    """Celé poradie regiónu, or the global ranking when region_id is None."""
    snapshot = get_object_or_404(SeasonBreakSnapshot, pk=snapshot_id)
    show_global_link = snapshot.show_global_ranking or publication.is_staff_viewer(request.user)
    if region_id is None:
        if not show_global_link:
            raise Http404
        region = None
        rows = _rows(snapshot.global_ranking, 0)
    else:
        region = snapshot.region(region_id)
        if region is None:
            raise Http404
        rows = _rows(region.get("ranking") or [], region.get("slots", 0))
    return render(
        request,
        "registry/public/region.html",
        {
            "snapshot": snapshot,
            "season_param": snapshot.season.replace("/", "-"),
            "region": region,
            "rows": rows,
            "show_region_column": region is None,
            "hidden_from_public": publication.hidden_from_public("league_standings"),
            "global_hidden": not snapshot.show_global_ranking,
            "show_global_link": show_global_link,
        },
    )
