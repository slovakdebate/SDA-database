"""Správa → Turnaje and Ligy a sezóny.

Turnaje is the only place where staff set a tournament's season, league,
region, FSDL flag and publication; imports only fill what is still empty.
"""

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.utils.translation import gettext as _

from . import audit
from .domain import publication
from .models import (
    ActivityLeague,
    ActivityLeagueSeason,
    ActivitySeasonRegion,
    PublicationSettings,
    Season,
    Tournament,
)
from .views import (
    _apply_tournament_publication,
    _catalog_object,
    _mark_public,
    managed_tournaments,
    paginate,
    user_can_manage_tournaments,
)


# Who sees a tournament when nothing else limits the choice; "inherit" says nothing itself.
AUDIENCE_OF_CHOICE = {
    Tournament.PUBLICATION_HIDDEN: publication.AUDIENCE_ADMIN,
    Tournament.PUBLICATION_SIGNED_IN: publication.AUDIENCE_SIGNED_IN,
    Tournament.PUBLICATION_VISIBLE: publication.AUDIENCE_PUBLIC,
}


def tournament_list_admin(request):
    if not user_can_manage_tournaments(request.user):
        raise PermissionDenied
    can_assign = request.user.has_perm("registry.manage_accreditation")
    can_publish = request.user.has_perm(publication.MANAGE_PERMISSION)
    if request.method == "POST":
        _save_tournaments(request, can_assign=can_assign, can_publish=can_publish)
        return redirect(request.get_full_path())

    query = request.GET.get("q", "").strip()
    season = _catalog_object(Season.objects.all(), request.GET.get("season"))
    league = _catalog_object(ActivityLeague.objects.all(), request.GET.get("league"))
    unassigned = request.GET.get("unassigned") == "1"
    mode = request.GET.get("publication", "").strip()
    if mode not in dict(Tournament.PUBLICATION_CHOICES):
        mode = ""
    queryset = (
        managed_tournaments()
        .select_related("season_ref", "league_season__league", "region")
        .annotate(judge_count=Count("activity_records__stats__judge_profile", distinct=True))
        .order_by("-season", "name", "pk")
    )
    if query:
        queryset = queryset.filter(
            Q(name__icontains=query)
            | Q(short_name__icontains=query)
            | Q(slug__icontains=query)
            | Q(source_season__icontains=query)
        )
    if season:
        queryset = queryset.filter(season_ref=season)
    if league:
        queryset = queryset.filter(league_season__league=league)
    if unassigned:
        queryset = queryset.filter(season_ref__isnull=True)
    if mode:
        queryset = queryset.filter(publication=mode)

    page_obj = paginate(request, queryset, 50)
    tournaments = _mark_public(list(page_obj), PublicationSettings.load())
    league_seasons = list(
        ActivityLeagueSeason.objects.select_related("league", "season").order_by(
            "league__name", "-name"
        )
    )
    for league_season in league_seasons:
        league_season.label = _league_label(league_season)
    regions = list(ActivitySeasonRegion.objects.order_by("name"))
    for tournament in tournaments:
        tournament.original = "|".join(
            (*_assignment_values(tournament), tournament.publication)
        )
        tournament.show_audience = tournament.audience != AUDIENCE_OF_CHOICE.get(
            tournament.publication
        )
        # The current league stays on offer even if it is in no (or another) season.
        tournament.league_options = [
            option
            for option in league_seasons
            if option.season_id == tournament.season_ref_id
            or option.pk == tournament.league_season_id
        ]
        tournament.region_options = [
            option for option in regions if option.season_id == tournament.league_season_id
        ]

    return render(
        request,
        "registry/tournaments_admin.html",
        {
            "page_obj": page_obj,
            "tournaments": tournaments,
            "can_assign": can_assign,
            "can_publish": can_publish,
            "query": query,
            "filter_season": season,
            "filter_league": league,
            "unassigned": unassigned,
            "filter_publication": mode,
            "seasons": Season.objects.all(),
            "leagues": ActivityLeague.objects.all(),
            "publication_choices": Tournament.PUBLICATION_CHOICES,
            "assignment_options": {
                "leagues": [
                    {
                        "id": str(option.pk),
                        "parentId": str(option.season_id or ""),
                        "label": option.label,
                    }
                    for option in league_seasons
                ],
                "regions": [
                    {
                        "id": str(option.pk),
                        "parentId": str(option.season_id),
                        "label": option.name,
                    }
                    for option in regions
                ],
            },
        },
    )


def _league_label(league_season):
    """The league's name, plus its own season name when that is not the Season's."""
    if league_season.season and league_season.season.name == league_season.name:
        return league_season.league.name
    return f"{league_season.league.name}, {league_season.name}"


def _assignment_values(tournament):
    """Season, league, region and FSDL as the form posts them."""
    return (
        str(tournament.season_ref_id or ""),
        str(tournament.league_season_id or ""),
        str(tournament.region_id or ""),
        "1" if tournament.is_fsdl else "0",
    )


def _posted_assignment(request, tournament):
    pk = str(tournament.pk)
    return (
        request.POST.get(f"season_{pk}"),
        request.POST.get(f"league_{pk}", ""),
        request.POST.get(f"region_{pk}", ""),
        "1" if pk in request.POST.getlist("fsdl_tournament_ids") else "0",
    )


def _changed_rows(request, tournaments, *, posted, current, part):
    """Rows the user changed, split into (safe to save, changed by someone else since).

    ``original_<pk>`` holds the values the row was rendered with. It is only
    compared, never saved: a missing or malformed one matches nothing.
    """
    fresh, stale = [], []
    for tournament in tournaments:
        original = tuple(request.POST.get(f"original_{tournament.pk}", "").split("|"))
        original = original[part] if len(original) == 5 else None
        value = posted(tournament)
        if value == original:
            continue
        (fresh if current(tournament) == original else stale).append(tournament)
    return fresh, stale


def _save_tournaments(request, *, can_assign, can_publish):
    ids = [value for value in request.POST.getlist("tournament_ids") if value.isdecimal()]
    assigned, published, stale = [], [], set()
    skipped = {"league": [], "region": []}
    with transaction.atomic():
        # Lock first: a joined locking read can pair a new FK id with a NULL object on PostgreSQL.
        list(Tournament.objects.select_for_update().filter(pk__in=ids).values_list("pk"))
        tournaments = list(
            Tournament.objects.select_related(
                "season_ref", "league_season__league", "league_season__season", "region"
            ).filter(pk__in=ids)
        )
        if can_assign:
            rows, stale_rows = _changed_rows(
                request,
                [row for row in tournaments if f"season_{row.pk}" in request.POST],
                posted=lambda row: _posted_assignment(request, row),
                current=_assignment_values,
                part=slice(0, 4),
            )
            stale.update(stale_rows)
            assigned, skipped = _apply_assignments(request, rows)
            if assigned:
                audit.record(
                    request.user,
                    "tournament.assignment",
                    summary="; ".join(assigned),
                    data={"tournaments": assigned},  # the summary is cut at 2000 characters
                )
        if can_publish:
            invalid = skipped["league"] + skipped["region"]
            rows, stale_rows = _changed_rows(
                request,
                [
                    row
                    for row in tournaments
                    if f"tournament_{row.pk}" in request.POST and row not in invalid
                ],
                posted=lambda row: request.POST[f"tournament_{row.pk}"],
                current=lambda row: row.publication,
                part=4,
            )
            stale.update(stale_rows)
            published = _apply_tournament_publication(request, rows)
            if published:
                audit.record(
                    request.user,
                    "publication.changed",
                    summary="turnaje: " + "; ".join(published),
                )
    if stale:
        messages.error(
            request,
            _("Preskočené turnaje, ktoré medzitým zmenil niekto iný: %(count)s.")
            % {"count": len(stale)},
        )
    if skipped["league"]:
        messages.error(
            request,
            _("Preskočené turnaje s ligou mimo vybranej sezóny: %(count)s.")
            % {"count": len(skipped["league"])},
        )
    if skipped["region"]:
        messages.error(
            request,
            _("Preskočené turnaje s regiónom mimo vybranej sezóny: %(count)s.")
            % {"count": len(skipped["region"])},
        )
    if assigned:
        messages.success(
            request,
            _("Zaradenie turnajov bolo uložené. Zmenené turnaje: %(count)s.")
            % {"count": len(assigned)},
        )
    if published:
        messages.success(
            request,
            _("Zverejnenie turnajov bolo uložené (%(count)s).") % {"count": len(published)},
        )
    if not (assigned or published or stale or any(skipped.values())):
        messages.info(request, _("Žiadna zmena."))


def _apply_assignments(request, tournaments):
    """Save the posted assignment of changed rows; return the changes and the skipped rows."""
    seasons = {str(row.pk): row for row in Season.objects.all()}
    league_seasons = {
        str(row.pk): row
        for row in ActivityLeagueSeason.objects.select_related("league", "season")
    }
    regions = {str(row.pk): row for row in ActivitySeasonRegion.objects.all()}
    changed = []
    skipped = {"league": [], "region": []}
    for tournament in tournaments:
        season_value, league_value, region_value, fsdl_value = _posted_assignment(
            request, tournament
        )
        season = seasons.get(season_value)
        if not season_value and tournament.season_ref_id:
            league_value = region_value = ""  # moved to Nezaradené
        league_season = league_seasons.get(league_value)
        region = regions.get(region_value)

        season_id = season.pk if season else None
        league_id = league_season.pk if league_season else None
        same_league = (season_id, league_id) == (
            tournament.season_ref_id,
            tournament.league_season_id,
        )
        # A value that is gone from the catalog must not read as "none chosen".
        if (
            (season_value and season is None)
            or (league_value and league_season is None)
            or (league_season and not same_league and league_season.season_id != season_id)
        ):
            skipped["league"].append(tournament)
            continue
        if region_value and (region is None or region.season_id != league_id):
            skipped["region"].append(tournament)
            continue

        before = _assignment_label(tournament)
        tournament.season_ref = season
        tournament.league_season = league_season
        tournament.region = region
        tournament.is_fsdl = fsdl_value == "1"
        tournament.save(
            update_fields=["season_ref", "league_season", "region", "is_fsdl", "updated_at"]
        )
        changed.append(f"{tournament}: {before} → {_assignment_label(tournament)}")
    return changed, skipped


def _assignment_label(tournament):
    parts = [str(tournament.season_ref or "Nezaradené")]
    if tournament.league_season:
        parts.append(_league_label(tournament.league_season))
    if tournament.region:
        parts.append(tournament.region.name)
    if tournament.is_fsdl:
        parts.append("FSDL")
    return ", ".join(parts)


@permission_required("registry.manage_accreditation", raise_exception=True)
def league_catalog(request):
    if request.method == "POST":
        return _handle_activity_catalog_post(request)
    leagues = ActivityLeague.objects.prefetch_related("seasons__regions")
    return render(
        request,
        "registry/league_catalog.html",
        {
            "leagues": leagues,
            "selected_league": _catalog_object(leagues, request.GET.get("league"))
            or leagues.filter(slug="sdl").first()
            or leagues.first(),
        },
    )


def _handle_activity_catalog_post(request):
    action = request.POST.get("action", "")
    model_actions = {
        "add_league": _add_activity_league,
        "rename_league": _rename_activity_league,
        "delete_league": _delete_activity_league,
        "add_season": _add_activity_season,
        "rename_season": _rename_activity_season,
        "delete_season": _delete_activity_season,
        "add_region": _add_activity_region,
        "rename_region": _rename_activity_region,
        "delete_region": _delete_activity_region,
    }
    handler = model_actions.get(action)
    if handler is None:
        messages.error(request, _("Neznáma akcia správy ligových dát."))
    else:
        handler(request)
    return redirect(request.get_full_path())


def _available_catalog_slug(queryset, name, fallback):
    base = (slugify(name) or fallback)[:72]
    candidate = base
    suffix = 2
    while queryset.filter(slug=candidate).exists():
        candidate = f"{base}-{suffix}"[:80]
        suffix += 1
    return candidate


def _add_activity_league(request):
    name = request.POST.get("name", "").strip()[:80]
    if not name:
        messages.error(request, _("Liga potrebuje názov."))
        return
    try:
        league = ActivityLeague.objects.create(
            name=name,
            slug=_available_catalog_slug(ActivityLeague.objects.all(), name, "liga"),
        )
    except IntegrityError:
        messages.error(request, _("Liga s týmto názvom už existuje."))
        return
    messages.success(request, _("Liga %(name)s bola pridaná.") % {"name": league.name})


def _rename_activity_league(request):
    league = get_object_or_404(ActivityLeague, pk=request.POST.get("league_id"))
    name = request.POST.get("name", "").strip()[:80]
    if not name:
        messages.error(request, _("Liga potrebuje názov."))
        return
    league.name = name
    try:
        league.save(update_fields=["name", "updated_at"])
    except IntegrityError:
        messages.error(request, _("Liga s týmto názvom už existuje."))
        return
    messages.success(request, _("Názov ligy bol uložený."))


def _delete_activity_league(request):
    league = get_object_or_404(ActivityLeague, pk=request.POST.get("league_id"))
    label = league.name
    try:
        league.delete()
    except ProtectedError:
        messages.error(request, _("Ligu najprv vyprázdni: stále má sezóny alebo turnaje."))
        return
    messages.success(request, _("Liga %(name)s bola odstránená.") % {"name": label})


def _add_activity_season(request):
    league = get_object_or_404(ActivityLeague, pk=request.POST.get("league_id"))
    name = request.POST.get("name", "").strip()[:40]
    if not name:
        messages.error(request, _("Sezóna potrebuje názov."))
        return
    try:
        season = ActivityLeagueSeason.objects.create(
            league=league,
            name=name,
            slug=_available_catalog_slug(league.seasons.all(), name, "sezona"),
        )
    except IntegrityError:
        messages.error(request, _("Táto liga už má sezónu s rovnakým názvom."))
        return
    messages.success(
        request,
        _("Sezóna %(season)s bola pridaná do ligy %(league)s.")
        % {"season": season.name, "league": league.name},
    )


def _rename_activity_season(request):
    season = get_object_or_404(ActivityLeagueSeason, pk=request.POST.get("season_id"))
    name = request.POST.get("name", "").strip()[:40]
    if not name:
        messages.error(request, _("Sezóna potrebuje názov."))
        return
    season.name = name
    try:
        season.save(update_fields=["name", "updated_at"])
    except IntegrityError:
        messages.error(request, _("Liga už má sezónu s rovnakým názvom."))
        return
    messages.success(request, _("Názov sezóny bol uložený."))


def _delete_activity_season(request):
    season = get_object_or_404(ActivityLeagueSeason, pk=request.POST.get("season_id"))
    label = str(season)
    try:
        season.delete()
    except ProtectedError:
        messages.error(request, _("Sezónu najprv vyprázdni: stále má regióny alebo turnaje."))
        return
    messages.success(request, _("Sezóna %(name)s bola odstránená.") % {"name": label})


def _add_activity_region(request):
    season = get_object_or_404(ActivityLeagueSeason, pk=request.POST.get("season_id"))
    name = request.POST.get("name", "").strip()[:80]
    if not name:
        messages.error(request, _("Región potrebuje názov."))
        return
    try:
        region = ActivitySeasonRegion.objects.create(
            season=season,
            name=name,
            slug=_available_catalog_slug(season.regions.all(), name, "region"),
        )
    except IntegrityError:
        messages.error(request, _("Táto sezóna už má región s rovnakým názvom."))
        return
    messages.success(request, _("Región %(name)s bol pridaný.") % {"name": region.name})


def _rename_activity_region(request):
    region = get_object_or_404(ActivitySeasonRegion, pk=request.POST.get("region_id"))
    name = request.POST.get("name", "").strip()[:80]
    if not name:
        messages.error(request, _("Región potrebuje názov."))
        return
    region.name = name
    try:
        region.save(update_fields=["name", "updated_at"])
    except IntegrityError:
        messages.error(request, _("Sezóna už má región s rovnakým názvom."))
        return
    messages.success(request, _("Názov regiónu bol uložený."))


def _delete_activity_region(request):
    region = get_object_or_404(ActivitySeasonRegion, pk=request.POST.get("region_id"))
    label = str(region)
    try:
        region.delete()
    except ProtectedError:
        messages.error(request, _("Región najprv vyprázdni: stále má priradené turnaje."))
        return
    messages.success(request, _("Región %(name)s bol odstránený.") % {"name": label})
