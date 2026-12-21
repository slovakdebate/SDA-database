"""Public tournament pages: the list and one tournament with its tabs.

Each tab is its own publication category (team tab, speaker tab, round
results, break, motions, adjudicators) and is left out when the viewer may not
see it. The tournament itself follows the "tournaments" category or its own
exception. Institutions are never shown: debaters don't debate for a school.
"""

from collections import defaultdict

from django.contrib.auth.decorators import login_not_required
from django.core.paginator import Paginator
from django.db.models import Count, F, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from .domain import publication
from .models import (
    BreakCategory,
    BreakResult,
    Debate,
    DebateAdjudication,
    DebateTeam,
    PublicationSettings,
    Round,
    SpeakerCategory,
    SpeakerStanding,
    TeamMember,
    TeamStanding,
    Tournament,
    TournamentAdjudicator,
)


PAGE_SIZE = 30

# Speaker-tab metrics we can label (Tabbycat metric keys). Which ones show, and
# in which order, follows the tournament's speaker standings preferences.
SPEAKER_METRICS = {
    "trimmed_mean": _("Priemer bez min/max"),
    "trimmed_total": _("Súčet bez min/max"),
    "average": _("Priemer"),
    "total": _("Súčet"),
    "stdev": _("Smerodajná odchýlka"),
    "count": _("Reči"),
}
REPLY_METRICS = {
    "replies_avg": _("Priemer"),
    "replies_sum": _("Súčet"),
    "replies_stddev": _("Smerodajná odchýlka"),
    "replies_count": _("Repliky"),
}
# When a tournament did not send its preferences.
DEFAULT_SPEAKER_ORDER = ("trimmed_mean", "trimmed_total", "average", "total", "stdev", "count")
DEFAULT_REPLY_ORDER = ("replies_avg", "replies_sum", "replies_stddev", "replies_count")

# (URL value, publication category, label)
TABS = (
    ("timy", "team_tab", _("Tímy")),
    ("recnici", "speaker_tab", _("Rečníci")),
    ("kola", "round_results", _("Výsledky kôl")),
    ("postup", "breaks", _("Postup")),
    ("tezy", "motions", _("Tézy")),
    ("rozhodcovia", "adjudicators", _("Rozhodcovia")),
)

ANONYMOUS_ADJUDICATOR = _("Anonymný rozhodca")
BYE_LABEL = _("Voľno")


def _login_or_404(request, settings):
    if not settings.site_public and not request.user.is_authenticated:
        return redirect(f"{reverse('login')}?next={request.get_full_path()}")
    raise Http404


def listed_tournaments():
    """Tournaments with results, newest first, with their team count."""
    return (
        Tournament.objects.filter(results_imported_at__isnull=False)
        .annotate(team_count=Count("team_standings", distinct=True))
        .order_by(F("starts_on").desc(nulls_last=True), "-season", "name")
    )


@login_not_required
def tournament_list(request):
    """Turnaje: every tournament with results the viewer may see."""
    settings = PublicationSettings.load()
    user = request.user
    if not settings.site_public and not user.is_authenticated:
        return redirect(f"{reverse('login')}?next={request.get_full_path()}")

    queryset = listed_tournaments()
    seasons = list(
        queryset.exclude(season="").order_by("-season").values_list("season", flat=True).distinct()
    )
    leagues = sorted(
        {(t.league_slug, t.league_format or t.league_slug.upper()) for t in queryset if t.league_slug}
    )
    query = request.GET.get("q", "").strip()
    season = request.GET.get("sezona", "").replace("-", "/").strip()
    league = request.GET.get("liga", "").strip()
    if query:
        queryset = queryset.filter(Q(name__icontains=query) | Q(short_name__icontains=query))
    if season:
        queryset = queryset.filter(season=season)
    if league:
        queryset = queryset.filter(league_slug=league)

    tournaments = publication.visible_tournaments(user, queryset, settings)
    if not tournaments and not (query or season or league) and not publication.is_staff_viewer(user):
        return _login_or_404(request, settings)
    page = Paginator(tournaments, PAGE_SIZE).get_page(request.GET.get("strana"))
    if publication.is_staff_viewer(user):
        for tournament in page:
            tournament.staff_marker = publication.staff_marker("tournaments", tournament, settings)

    return render(
        request,
        "registry/public/tournament_list.html",
        {
            "page": page,
            "seasons": [{"value": s.replace("/", "-"), "label": s} for s in seasons],
            "leagues": leagues,
            "query": query,
            "season": season.replace("/", "-"),
            "league": league,
        },
    )


class PersonName(str):
    """A printed name that may link to the person's page (``name.url``)."""

    url = None


def _person_name(person, user, *, anonymous=False, links=False, anonymous_label=None):
    staff = publication.is_staff_viewer(user)
    if anonymous and not staff and anonymous_label is not None:
        name = PersonName(anonymous_label)
    else:
        name = PersonName(publication.public_person_name(person, user, anonymous=anonymous))
    if links and (staff or not (anonymous or person.hide_name_publicly)):
        name.url = reverse("person_detail", args=[person.public_id])
    return name


def _member_names(tournament, user, settings=None):
    links = publication.can_show(user, "person_pages", settings=settings)
    members = TeamMember.objects.filter(tournament=tournament).select_related("person")
    return {
        member.pk: _person_name(member.person, user, anonymous=member.anonymous, links=links)
        for member in members
    }


def _team_tab(tournament, user, names):
    """Výhry, Balloty, Rečnícke body, in this order.

    Tabbycat's own metric when the tournament sent it, else counted from the
    preliminary-round debates.
    """
    standings = list(
        TeamStanding.objects.filter(tournament=tournament)
        .select_related("team")
        .order_by(F("rank").asc(nulls_last=True), "team__name")
    )
    counted = defaultdict(lambda: {"wins": 0, "ballots": 0, "speaks": 0.0})
    for side in DebateTeam.objects.filter(
        tournament=tournament, debate__round__stage=Round.STAGE_PRELIMINARY
    ):
        totals = counted[side.team_id]
        totals["wins"] += 1 if side.win else 0
        totals["ballots"] += side.votes_given or 0
        totals["speaks"] += side.score or 0
    members = defaultdict(list)
    for member in TeamMember.objects.filter(tournament=tournament).order_by("name"):
        members[member.team_id].append(names[member.pk])
    rows = []
    for standing in standings:
        metrics, totals = standing.metrics, counted[standing.team_id]
        rows.append({
            "rank": standing.rank,
            "tied": standing.rank_tied,
            "team": standing.team.name,
            "members": members.get(standing.team_id, []),
            "wins": metrics.get("wins", totals["wins"]),
            "ballots": metrics.get("num_adjs", totals["ballots"]),
            "speaks": metrics.get("speaks_sum", totals["speaks"]),
        })
    return {"rows": rows}


def _metric_columns(tournament, prefix, labels, default_order, present):
    """Columns in the tournament's configured order, else a sensible default."""
    configured = (tournament.format.get(f"{prefix}_precedence") or []) + (
        tournament.format.get(f"{prefix}_extra_metrics") or []
    )
    order = [key for key in configured if key in labels] or list(default_order)
    seen = []
    for key in order:
        if key in present and key not in seen:
            seen.append(key)
    return [(key, labels[key]) for key in seen]


def _speaker_tab(request, tournament, user, names, settings):
    show_scores = publication.can_show(user, "speaker_scores", tournament, settings)
    categories = list(
        SpeakerCategory.objects.filter(tournament=tournament, standings__isnull=False).distinct()
    )
    selected = None
    wanted = request.GET.get("kategoria")
    if wanted:
        selected = next((c for c in categories if str(c.pk) == wanted), None)

    def table(kind, labels, default_order):
        standings = list(
            SpeakerStanding.objects.filter(tournament=tournament, kind=kind, speaker_category=selected)
            .select_related("member__team")
            .order_by(F("rank").asc(nulls_last=True), "member__name")
        )
        present = {key for standing in standings for key in standing.metrics}
        columns = (
            _metric_columns(tournament, "speaker_standings", labels, default_order, present)
            if show_scores else []
        )
        return {
            "columns": [label for _key, label in columns],
            "rows": [
                {
                    "rank": standing.rank,
                    "tied": standing.rank_tied,
                    "name": names[standing.member_id],
                    "team": standing.member.team.name,
                    "values": [standing.metrics.get(key) for key, _label in columns],
                }
                for standing in standings
            ],
        }

    return {
        "categories": categories,
        "selected": selected,
        "speakers": table(SpeakerStanding.KIND_SUBSTANTIVE, SPEAKER_METRICS, DEFAULT_SPEAKER_ORDER),
        "replies": table(SpeakerStanding.KIND_REPLY, REPLY_METRICS, DEFAULT_REPLY_ORDER),
    }


def _debates(tournament, user, settings, stage=None):
    show_scores = publication.can_show(user, "speaker_scores", tournament, settings)
    show_panel = publication.can_show(user, "adjudicators", tournament, settings)
    show_motions = publication.can_show(user, "motions", tournament, settings)
    rounds = Round.objects.filter(tournament=tournament).order_by("seq")
    if stage:
        rounds = rounds.filter(stage=stage)
    debates = (
        Debate.objects.filter(tournament=tournament, round__in=rounds)
        .select_related("motion")
        .prefetch_related("sides__team")
        .order_by("round__seq", "source_id")
    )
    panels = defaultdict(list)
    if show_panel:
        for seat in (
            DebateAdjudication.objects.filter(debate__in=debates)
            .select_related("adjudicator__person")
            .order_by("debate_id", "role", "adjudicator__name")
        ):
            panels[seat.debate_id].append({
                "name": ANONYMOUS_ADJUDICATOR if seat.adjudicator.anonymous and not publication.is_staff_viewer(user)
                else publication.public_person_name(seat.adjudicator.person, user),
                "chair": seat.role == DebateAdjudication.ROLE_CHAIR,
                "trainee": seat.role == DebateAdjudication.ROLE_TRAINEE,
            })
    by_round = defaultdict(list)
    for debate in debates:
        by_round[debate.round_id].append({
            "forfeit": debate.forfeit,
            "motion": debate.motion.text if show_motions and debate.motion else "",
            "sides": [
                {
                    "name": BYE_LABEL if side.side == DebateTeam.SIDE_BYE else side.side_name,
                    "team": side.team.name,
                    "win": side.win,
                    "votes": (
                        f"{side.votes_given}/{side.votes_possible}"
                        if side.votes_possible else ""
                    ),
                    "score": side.score if show_scores else None,
                }
                for side in sorted(debate.sides.all(), key=lambda s: s.side)
            ],
            "panel": panels.get(debate.pk, []),
        })
    return [
        {"round": round_, "debates": by_round.get(round_.pk, [])}
        for round_ in rounds
        if by_round.get(round_.pk)
    ], show_scores


def _break_tab(tournament, user, settings):
    categories = []
    for category in BreakCategory.objects.filter(tournament=tournament).order_by("-is_general", "name"):
        results = (
            BreakResult.objects.filter(break_category=category, break_rank__isnull=False)
            .select_related("team")
            .order_by("break_rank")
        )
        categories.append({"category": category, "rows": list(results)})
    elimination, show_scores = _debates(tournament, user, settings, stage=Round.STAGE_ELIMINATION)
    return {"categories": [c for c in categories if c["rows"]], "elimination": elimination, "show_scores": show_scores}


def _motions_tab(tournament):
    rounds = Round.objects.filter(tournament=tournament).prefetch_related("motions").order_by("seq")
    return [{"round": round_, "motions": list(round_.motions.all())} for round_ in rounds if round_.motions.all()]


def _adjudicators_tab(tournament, user, settings=None):
    adjudicators = (
        TournamentAdjudicator.objects.filter(tournament=tournament)
        .select_related("person")
        .annotate(
            debate_count=Count("debates"),
            chair_count=Count("debates", filter=Q(debates__role=DebateAdjudication.ROLE_CHAIR)),
        )
        .filter(debate_count__gt=0)
        .order_by("name")
    )
    links = publication.can_show(user, "person_pages", settings=settings)
    return [
        {
            "name": _person_name(
                adj.person, user, anonymous=adj.anonymous, links=links, anonymous_label=ANONYMOUS_ADJUDICATOR
            ),
            "debates": adj.debate_count,
            "chair": adj.chair_count,
            "trainee": adj.trainee,
        }
        for adj in adjudicators
    ]


def _has_data(key, tournament):
    if key == "team_tab":
        return TeamStanding.objects.filter(tournament=tournament).exists()
    if key == "speaker_tab":
        return SpeakerStanding.objects.filter(tournament=tournament).exists()
    if key == "round_results":
        return Debate.objects.filter(tournament=tournament).exists()
    if key == "breaks":
        # Only tournaments with elimination rounds (league finals) have a
        # break worth showing; ordinary tournaments end after the prelims.
        return Round.objects.filter(
            tournament=tournament, stage=Round.STAGE_ELIMINATION, debates__isnull=False
        ).exists()
    if key == "motions":
        return tournament.motions.exists()
    if key == "adjudicators":
        return DebateAdjudication.objects.filter(tournament=tournament).exists()
    return False


@login_not_required
def tournament_detail(request, pk):
    """One tournament: header plus the tabs the viewer may see."""
    settings = PublicationSettings.load()
    user = request.user
    tournament = get_object_or_404(Tournament, pk=pk, results_imported_at__isnull=False)
    if not publication.can_show(user, "tournaments", tournament, settings):
        return _login_or_404(request, settings)

    staff = publication.is_staff_viewer(user)
    tabs = [
        {
            "slug": slug,
            "key": key,
            "label": label,
            "marker": publication.staff_marker(key, tournament, settings) if staff else None,
        }
        for slug, key, label in TABS
        if publication.can_show(user, key, tournament, settings) and _has_data(key, tournament)
    ]
    current = next((tab for tab in tabs if tab["slug"] == request.GET.get("tab")), tabs[0] if tabs else None)

    context = {
        "tournament": tournament,
        "tabs": tabs,
        "current": current,
        "marker": publication.staff_marker("tournaments", tournament, settings) if staff else None,
        "team_count": TeamStanding.objects.filter(tournament=tournament).count(),
    }
    if current:
        names = _member_names(tournament, user, settings)
        key = current["key"]
        if key == "team_tab":
            context["team_tab"] = _team_tab(tournament, user, names)
        elif key == "speaker_tab":
            context["speaker_tab"] = _speaker_tab(request, tournament, user, names, settings)
        elif key == "round_results":
            context["rounds"], context["show_scores"] = _debates(tournament, user, settings)
        elif key == "breaks":
            context["break_tab"] = _break_tab(tournament, user, settings)
        elif key == "motions":
            context["motion_rounds"] = _motions_tab(tournament)
        elif key == "adjudicators":
            context["adjudicators"] = _adjudicators_tab(tournament, user, settings)
    return render(request, "registry/public/tournament.html", context)
