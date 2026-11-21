"""Public Tézy: the motion archive and how often each side won.

Gated by the "motion_statistics" category (Archív téz a úspešnosť strán).
Within it:
- only tournaments the viewer may see count (publication.visible_tournaments);
- a motion's own text (and info slide) is listed only when that tournament's
  "motions" category may be shown, so the archive never reveals a motion the
  tournament page itself would hide;
- side counts come from the debates' winners: forfeits and byes are left out.
  The season lines per league count every visible tournament, because they
  show no motion text.

The page lists what happened, it does not rank anyone.
"""

from collections import Counter, defaultdict
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import F, Q
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .domain import publication
from .models import DebateTeam, Motion, PublicationSettings, Round, Tournament


PAGE_SIZE = 30

# Tabbycat's sides in a two-team format: 0 proposes, 1 opposes. Counting by
# the side number keeps tournaments that named their sides differently together.
SIDE_FOR = 0
SIDE_AGAINST = 1

# URL value → Round.stage
STAGE_FILTERS = (
    ("zakladne", Round.STAGE_PRELIMINARY, _("Základné kolá")),
    ("vyradovacie", Round.STAGE_ELIMINATION, _("Vyraďovacie kolá")),
)
STAGE_BY_PARAM = {param: stage for param, stage, _label in STAGE_FILTERS}


def _league_label(tournament):
    return tournament.league_format or tournament.league_slug.upper()


def _side_wins(group_by, **debate_filter):
    """{group value: Counter({SIDE_FOR: n, SIDE_AGAINST: m})} of won sides.

    ``group_by`` is a DebateTeam field path (e.g. ``debate__motion_id``);
    ``debate_filter`` are DebateTeam lookups.
    """
    wins = (
        DebateTeam.objects.filter(
            win=True,
            side__in=(SIDE_FOR, SIDE_AGAINST),
            debate__forfeit=False,
            **debate_filter,
        )
        # A debate with a bye side has no opponent; never count it.
        .exclude(debate__sides__side=DebateTeam.SIDE_BYE)
        .values_list(group_by, "side")
    )
    counts = defaultdict(Counter)
    for value, side in wins:
        counts[value][side] += 1
    return counts


def _counts(counter):
    if not counter:
        return None
    return {"for": counter[SIDE_FOR], "against": counter[SIDE_AGAINST]}


def _round_date(round_, tournament):
    if round_.starts_at:
        return timezone.localtime(round_.starts_at).date()
    return tournament.starts_on


def _season_lines(tournaments, stage):
    """One line per league and season: side wins over all its debates."""
    by_id = {t.pk: t for t in tournaments}
    lookups = {"debate__tournament_id__in": list(by_id)}
    if stage:
        lookups["debate__round__stage"] = stage
    per_tournament = _side_wins("tournament_id", **lookups)
    groups = defaultdict(Counter)
    for tournament_id, counter in per_tournament.items():
        tournament = by_id[tournament_id]
        groups[(tournament.season, tournament.league_slug, _league_label(tournament))].update(counter)
    lines = [
        {"season": season, "league": label, "counts": _counts(counter)}
        for (season, _slug, label), counter in groups.items()
    ]
    # Newest season first, leagues alphabetically within it.
    lines.sort(key=lambda line: line["league"])
    lines.sort(key=lambda line: line["season"] or "", reverse=True)
    return lines


@publication.public_view("motion_statistics")
def motion_archive(request):
    """Tézy: every motion the viewer may read, with side success."""
    settings = PublicationSettings.load()
    user = request.user
    staff = publication.is_staff_viewer(user)

    all_tournaments = publication.visible_tournaments(
        user,
        Tournament.objects.filter(results_imported_at__isnull=False).order_by(
            F("starts_on").desc(nulls_last=True), "-season", "name"
        ),
        settings,
    )
    seasons = sorted({t.season for t in all_tournaments if t.season}, reverse=True)
    leagues = sorted({(t.league_slug, _league_label(t)) for t in all_tournaments if t.league_slug})

    query = request.GET.get("q", "").strip()
    season = request.GET.get("sezona", "").replace("-", "/").strip()
    league = request.GET.get("liga", "").strip()
    stage_param = request.GET.get("kolo", "").strip()
    stage = STAGE_BY_PARAM.get(stage_param)
    if not stage:
        stage_param = ""

    tournaments = [
        t for t in all_tournaments
        if (not season or t.season == season) and (not league or t.league_slug == league)
    ]
    readable = {
        t.pk: t for t in tournaments if publication.can_show(user, "motions", t, settings)
    }

    motions = Motion.objects.filter(tournament_id__in=list(readable)).select_related("round")
    if stage:
        motions = motions.filter(round__stage=stage)
    if query:
        motions = motions.filter(Q(text__icontains=query) | Q(info_slide__icontains=query))
    # Newest tournament first, rounds and motions in their own order.
    order = {pk: index for index, pk in enumerate(readable)}
    motions = sorted(motions, key=lambda m: (order[m.tournament_id], m.round.seq, m.seq))

    page = Paginator(motions, PAGE_SIZE).get_page(request.GET.get("strana"))
    wins = _side_wins("debate__motion_id", debate__motion_id__in=[m.pk for m in page])
    rows = []
    for motion in page:
        tournament = readable[motion.tournament_id]
        marker = None
        if staff:
            marker = publication.staff_marker("tournaments", tournament, settings) or publication.staff_marker(
                "motions", tournament, settings
            )
        rows.append({
            "motion": motion,
            "tournament": tournament,
            "round": motion.round,
            "date": _round_date(motion.round, tournament),
            "league": _league_label(tournament) if tournament.league_slug else "",
            "counts": _counts(wins.get(motion.pk)),
            "marker": marker,
        })

    filters = {"q": query, "sezona": season.replace("/", "-"), "liga": league, "kolo": stage_param}
    return render(
        request,
        "registry/public/motions.html",
        {
            "page": page,
            "rows": rows,
            "season_lines": _season_lines(tournaments, stage),
            "seasons": [{"value": s.replace("/", "-"), "label": s} for s in seasons],
            "leagues": leagues,
            "stages": [(param, label) for param, _stage, label in STAGE_FILTERS],
            "query": query,
            "season": filters["sezona"],
            "league": league,
            "stage": stage_param,
            "page_query": urlencode({k: v for k, v in filters.items() if v}),
            "marker": publication.staff_marker("motion_statistics", settings=settings) if staff else None,
        },
    )
