"""Public Ľudia: the people list and one person's page.

A person shows up because of what Tabbycat published about them: speeches
for a team (TeamMember) and debates judged (TournamentAdjudicator), limited
to tournaments the viewer may see. Judges from the registry are added when
the "judge_list" category allows it.

Rules shared with the rest of the public part (registry/domain/publication.py):
- hidden people (Person.hide_name_publicly) and rows Tabbycat marked
  anonymous never appear to the public; staff see them with a marker;
- teams are named, institutions never are;
- per-tournament details follow that tournament's categories (team tab,
  speaker tab, speaker scores);
- posudky, feedback, complaints and accreditation decisions are never public.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_not_required
from django.core.paginator import Paginator
from django.db.models import Count, F, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from .domain import publication
from .models import (
    DebateAdjudication,
    JudgeProfile,
    Person,
    PublicationSettings,
    Round,
    SeasonBreakSnapshot,
    SpeakerStanding,
    Speech,
    TeamMember,
    TeamStanding,
    Tournament,
    TournamentAdjudicator,
)
from .normalize import normalize_person_name


PAGE_SIZE = 50
ALL_SEASONS = "vsetky"

ROLE_DEBATER = "debater"
ROLE_JUDGE = "judge"
ROLE_LABELS = {ROLE_DEBATER: _("Debatér"), ROLE_JUDGE: _("Rozhodca")}
ROLE_FILTERS = (("debateri", ROLE_DEBATER, _("Debatéri")), ("rozhodcovia", ROLE_JUDGE, _("Rozhodcovia")))

TAB_DEBATER = "debater"
TAB_JUDGE = "rozhodca"


def _login_or_404(request, settings):
    if not settings.site_public and not request.user.is_authenticated:
        return redirect(f"{reverse('login')}?next={request.get_full_path()}")
    raise Http404


def person_url(person):
    return reverse("person_detail", args=[person.public_id])


def profile_links(user, settings=None):
    """Whether names on other public pages may link to person pages."""
    return publication.can_show(user, "person_pages", settings=settings)


def _visible_tournaments(user, settings):
    queryset = Tournament.objects.filter(results_imported_at__isnull=False).order_by(
        F("starts_on").desc(nulls_last=True), "-season", "name"
    )
    return publication.visible_tournaments(user, queryset, settings)


def _season_param(season):
    return season.replace("/", "-")


# ── The list ───────────────────────────────────────────────────────────────


@dataclass
class _Row:
    person_id: int
    teams: list = field(default_factory=list)
    roles: set = field(default_factory=set)
    tournaments: set = field(default_factory=set)
    debates: int = 0
    anonymous_only: bool = True
    team_keys: set = field(default_factory=set)

    def add_team(self, name):
        if name and name not in self.teams:
            self.teams.append(name)


def _collect(tournament_ids, staff, include_registry_judges):
    """person_id → _Row for everyone who took part in these tournaments."""
    rows = {}

    def row(person_id):
        if person_id not in rows:
            rows[person_id] = _Row(person_id)
        return rows[person_id]

    members = TeamMember.objects.filter(
        tournament_id__in=tournament_ids, person__merged_into__isnull=True
    ).order_by("-tournament__starts_on")
    if not staff:
        members = members.filter(anonymous=False, person__hide_name_publicly=False)
    for member in members.values("person_id", "tournament_id", "anonymous", "team__name", "team__season_team_name"):
        item = row(member["person_id"])
        item.roles.add(ROLE_DEBATER)
        item.tournaments.add(member["tournament_id"])
        item.add_team(member["team__season_team_name"] or member["team__name"])
        item.team_keys.update(
            normalize_person_name(name)
            for name in (member["team__name"], member["team__season_team_name"])
            if name
        )
        item.anonymous_only &= member["anonymous"]

    speeches = Speech.objects.filter(tournament_id__in=tournament_ids)
    if not staff:
        speeches = speeches.filter(member__anonymous=False)
    for entry in speeches.values("member__person_id").annotate(
        count=Count("debate_team__debate_id", distinct=True)
    ):
        if entry["member__person_id"] in rows:
            rows[entry["member__person_id"]].debates += entry["count"]

    adjudicators = TournamentAdjudicator.objects.filter(
        tournament_id__in=tournament_ids, person__merged_into__isnull=True, debates__isnull=False
    ).distinct()
    if not staff:
        adjudicators = adjudicators.filter(anonymous=False, person__hide_name_publicly=False)
    for adjudicator in adjudicators.values("person_id", "tournament_id", "anonymous"):
        item = row(adjudicator["person_id"])
        item.roles.add(ROLE_JUDGE)
        item.tournaments.add(adjudicator["tournament_id"])
        item.anonymous_only &= adjudicator["anonymous"]

    seats = DebateAdjudication.objects.filter(tournament_id__in=tournament_ids)
    if not staff:
        seats = seats.filter(adjudicator__anonymous=False)
    for entry in seats.values("adjudicator__person_id").annotate(count=Count("debate_id", distinct=True)):
        if entry["adjudicator__person_id"] in rows:
            rows[entry["adjudicator__person_id"]].debates += entry["count"]

    if include_registry_judges:
        judges = JudgeProfile.objects.filter(
            active=True, person__isnull=False, person__merged_into__isnull=True
        )
        if not staff:
            judges = judges.filter(person__hide_name_publicly=False)
        for person_id in judges.values_list("person_id", flat=True):
            item = row(person_id)
            item.roles.add(ROLE_JUDGE)
            item.anonymous_only = False
    return rows


@login_not_required
def person_list(request):
    """Ľudia: everyone who appears in the results the viewer may see."""
    settings = PublicationSettings.load()
    user = request.user
    if not publication.can_show(user, "person_pages", settings=settings):
        return _login_or_404(request, settings)
    staff = publication.is_staff_viewer(user)

    tournaments = _visible_tournaments(user, settings)
    seasons = sorted({t.season for t in tournaments if t.season}, reverse=True)
    leagues = sorted(
        {(t.league_slug, t.league_format or t.league_slug.upper()) for t in tournaments if t.league_slug}
    )

    season_value = request.GET.get("sezona", "").strip()
    if season_value == ALL_SEASONS:
        season = None
    else:
        season = season_value.replace("-", "/") or (seasons[0] if seasons else None)
        if season not in seasons:
            season = seasons[0] if seasons else None
    league = request.GET.get("liga", "").strip()
    if league not in {slug for slug, _name in leagues}:
        league = ""
    role_param = request.GET.get("rola", "").strip()
    role = next((key for param, key, _label in ROLE_FILTERS if param == role_param), None)
    query = request.GET.get("q", "").strip()
    team_query = request.GET.get("tim", "").strip()

    in_scope = [
        t for t in tournaments
        if (season is None or t.season == season) and (not league or t.league_slug == league)
    ]
    rows = _collect(
        [t.pk for t in in_scope],
        staff,
        include_registry_judges=not league and publication.can_show(user, "judge_list", settings=settings),
    )
    if role:
        rows = {pk: item for pk, item in rows.items() if role in item.roles}

    if team_query:
        wanted = normalize_person_name(team_query)
        rows = {pk: item for pk, item in rows.items() if any(wanted in key for key in item.team_keys)}

    people = Person.objects.filter(pk__in=list(rows))
    if query:
        people = people.filter(normalized_name__contains=normalize_person_name(query))
    people = sorted(people.only("pk", "public_id", "name", "normalized_name", "hide_name_publicly"),
                    key=lambda p: (p.normalized_name, p.pk))

    page = Paginator(people, PAGE_SIZE).get_page(request.GET.get("strana"))
    entries = []
    for person in page:
        item = rows[person.pk]
        entries.append({
            "name": person.name,
            "url": person_url(person),
            "teams": item.teams,
            "roles": [ROLE_LABELS[key] for key in (ROLE_DEBATER, ROLE_JUDGE) if key in item.roles],
            "debates": item.debates,
            "tournaments": len(item.tournaments),
            "hidden": staff and (person.hide_name_publicly or (item.anonymous_only and item.tournaments)),
        })

    params = {
        "q": query,
        "tim": team_query,
        "sezona": ALL_SEASONS if season is None else _season_param(season),
        "liga": league,
        "rola": role_param if role else "",
    }
    return render(
        request,
        "registry/public/person_list.html",
        {
            "page": page,
            "entries": entries,
            "total": len(people),
            "query": query,
            "team_query": team_query,
            "season": params["sezona"],
            "season_label": season,
            "seasons": [{"value": _season_param(s), "label": s} for s in seasons],
            "all_seasons": ALL_SEASONS,
            "leagues": leagues,
            "league": league,
            "roles": [{"value": param, "label": label} for param, _key, label in ROLE_FILTERS],
            "role": params["rola"],
            "page_query": urlencode({key: value for key, value in params.items() if value}),
            "marker": publication.staff_marker("person_pages", settings=settings) if staff else None,
        },
    )


# ── One person ─────────────────────────────────────────────────────────────

MODE_PUBLIC = "public"
MODE_STAFF = "staff"
MODE_SELF = "self"


@dataclass
class Viewer:
    """Who is looking at a person page, and what they may see of it.

    public: the Zverejňovanie rules, per category and per tournament.
    staff: everything, with markers for what the public cannot see.
    self: the person themself sees all of their own results, except
    tournaments an administrator hid completely.
    """

    user: object
    settings: object
    mode: str
    tournaments: list

    @property
    def markers(self):
        return self.mode == MODE_STAFF

    @property
    def include_anonymous(self):
        return self.mode != MODE_PUBLIC

    def can(self, key, tournament=None):
        if self.mode != MODE_PUBLIC:
            return True
        return publication.can_show(self.user, key, tournament, self.settings)


def _viewer(user, settings, mode):
    if mode == MODE_SELF:
        tournaments = list(
            Tournament.objects.filter(results_imported_at__isnull=False)
            .exclude(publication=Tournament.PUBLICATION_HIDDEN)
            .order_by(F("starts_on").desc(nulls_last=True), "-season", "name")
        )
    else:
        tournaments = _visible_tournaments(user, settings)
    return Viewer(user, settings, mode, tournaments)


def _record(wins, losses):
    return f"{wins} – {losses}"


def _mean(values):
    return sum(values) / len(values) if values else None


def _weighted_mean(pairs):
    """Mean of (value, weight) pairs, e.g. tournament averages by speeches."""
    total = sum(weight for _value, weight in pairs)
    return sum(value * weight for value, weight in pairs) / total if total else None


WEIGHTED_TO_THREE = "weighted-to-three"


def _speaker_average(tournament, speeches, standing):
    """(average speaker score, number of speeches) for one tournament.

    Tabbycat's own speaker-tab average comes first: in SDA tournaments
    (adjudicator weighting "weighted-to-three") a stored speech score is the
    weighted total of the whole panel, and only the tab divides it by the
    panel's votes. Like Tabbycat, the average counts preliminary rounds only,
    substantive speeches, no ghost scores. Without the tab's average it is
    computed here the same way. Every SDA tournament is weighted to three, so
    that is assumed unless the export says otherwise ("tabbycat-default").
    """
    counted = [
        speech for speech in speeches
        if not speech.reply and not speech.ghost and speech.score is not None
        and speech.debate_team.debate.round.stage == Round.STAGE_PRELIMINARY
    ]
    if not counted:
        return None, 0
    metrics = standing.metrics if standing else {}
    if metrics.get("average") is not None:
        return metrics["average"], int(metrics.get("count") or len(counted))
    weighting = (tournament.format or {}).get("adjudicator_weighting") or WEIGHTED_TO_THREE
    values = [
        speech.score / (speech.debate_team.votes_possible or 1)
        if weighting == WEIGHTED_TO_THREE else speech.score
        for speech in counted
    ]
    return _mean(values), len(values)


def _newest_first(rows):
    rows.sort(key=lambda r: (r["tournament"].starts_on is not None, r["tournament"].starts_on or 0), reverse=True)
    return rows


def _by_season(rows):
    """[(season, league_slug, [rows])] newest season first, rows newest first."""
    groups = {}
    for row in rows:
        tournament = row["tournament"]
        groups.setdefault((tournament.season or "", tournament.league_slug or ""), []).append(row)
    return sorted(groups.items(), key=lambda pair: pair[0], reverse=True)


def _league_label(tournament):
    return (tournament.league_format or tournament.league_slug or "").upper()


def _season_break(viewer, season, league_slug, season_team_ids):
    """The team's line in Tabbycat's published season break, if any."""
    if not season_team_ids or not viewer.can("league_standings"):
        return None
    snapshot = SeasonBreakSnapshot.objects.filter(season=season, league_slug=league_slug).first()
    if snapshot is None:
        return None
    for region in snapshot.regions:
        for row in region.get("ranking") or []:
            if row.get("team_id") in season_team_ids:
                return {
                    "region": region.get("name", ""),
                    "rank": row.get("rank"),
                    "advancing": bool(row.get("advancing")),
                    "url": reverse("season_region", args=[snapshot.pk, region.get("id")]),
                }
    return None


def debater_career(person, viewer):
    """The Debatér tab: one block per season with its tournaments, or None."""
    by_id = {t.pk: t for t in viewer.tournaments}
    members = TeamMember.objects.filter(person=person, tournament_id__in=list(by_id)).select_related("team")
    if not viewer.include_anonymous:
        members = members.filter(anonymous=False)
    members = list(members)
    if not members:
        return None
    careers = viewer.can("debater_careers")

    speeches = defaultdict(list)
    for speech in Speech.objects.filter(member__in=members).select_related("debate_team__debate__round"):
        speeches[speech.member_id].append(speech)
    team_ranks = {
        standing.team_id: standing
        for standing in TeamStanding.objects.filter(team_id__in=[m.team_id for m in members])
    }
    speaker_ranks = {
        standing.member_id: standing
        for standing in SpeakerStanding.objects.filter(
            member__in=members, kind=SpeakerStanding.KIND_SUBSTANTIVE, speaker_category__isnull=True
        )
    }

    rows = []
    for member in members:
        tournament = by_id[member.tournament_id]
        sides = {speech.debate_team_id: speech.debate_team for speech in speeches[member.pk]}
        wins = sum(1 for side in sides.values() if side.win is True)
        losses = sum(1 for side in sides.values() if side.win is False)
        average = (None, 0)
        if viewer.can("speaker_scores", tournament):
            average = _speaker_average(tournament, speeches[member.pk], speaker_ranks.get(member.pk))
        team_standing = team_ranks.get(member.team_id)
        speaker_standing = speaker_ranks.get(member.pk)
        rows.append({
            "tournament": tournament,
            "team": member.team.name,
            "season_team": member.team.season_team_name or member.team.name,
            "season_team_id": member.team.season_team_source_id,
            "debates": len(sides),
            "wins": wins,
            "losses": losses,
            "record": _record(wins, losses),
            "average": average if average[0] is not None else None,
            "team_rank": team_standing
            if careers and team_standing and team_standing.rank and viewer.can("team_tab", tournament) else None,
            "speaker_rank": speaker_standing
            if careers and speaker_standing and speaker_standing.rank and viewer.can("speaker_tab", tournament)
            else None,
            "marker": publication.staff_marker("tournaments", tournament, viewer.settings)
            if viewer.markers else None,
            "anonymous": member.anonymous and viewer.markers,
        })
    _newest_first(rows)

    seasons = []
    for (season, league_slug), season_rows in _by_season(rows):
        teams = []
        for row in season_rows:
            if row["season_team"] not in teams:
                teams.append(row["season_team"])
        wins = sum(row["wins"] for row in season_rows)
        losses = sum(row["losses"] for row in season_rows)
        seasons.append({
            "season": season or "–",
            "league": _league_label(season_rows[0]["tournament"]),
            "teams": teams,
            "tournaments": season_rows,
            "record": _record(wins, losses),
            "average": _weighted_mean([row["average"] for row in season_rows if row["average"]]),
            "season_break": _season_break(
                viewer, season, league_slug, {r["season_team_id"] for r in season_rows if r["season_team_id"]}
            ) if careers else None,
        })

    return {
        "careers": careers,
        "seasons": seasons,
        "summary": {
            "debates": sum(row["debates"] for row in rows),
            "tournaments": len(rows),
            "wins": sum(row["wins"] for row in rows),
            "losses": sum(row["losses"] for row in rows),
            "average": _weighted_mean([row["average"] for row in rows if row["average"]]),
        },
        "first_season": min((row["tournament"].season for row in rows if row["tournament"].season), default=None),
        "latest": rows[0]["tournament"].starts_on,
    }


def judge_career(person, viewer, judge):
    """The Rozhodca tab: tournaments judged per season, plus accreditation when allowed."""
    by_id = {t.pk: t for t in viewer.tournaments}
    adjudicators = (
        TournamentAdjudicator.objects.filter(person=person, tournament_id__in=list(by_id))
        .annotate(
            debate_count=Count("debates", distinct=True),
            chair_count=Count("debates", filter=Q(debates__role=DebateAdjudication.ROLE_CHAIR), distinct=True),
            elimination_count=Count(
                "debates",
                filter=Q(debates__debate__round__stage=Round.STAGE_ELIMINATION),
                distinct=True,
            ),
        )
        .filter(debate_count__gt=0)
    )
    if not viewer.include_anonymous:
        adjudicators = adjudicators.filter(anonymous=False)
    rows = _newest_first([
        {
            "tournament": by_id[adjudicator.tournament_id],
            "debates": adjudicator.debate_count,
            "chair": adjudicator.chair_count,
            "elimination": adjudicator.elimination_count,
            "trainee": adjudicator.trainee,
            "anonymous": adjudicator.anonymous and viewer.markers,
            "marker": publication.staff_marker("tournaments", by_id[adjudicator.tournament_id], viewer.settings)
            if viewer.markers else None,
        }
        for adjudicator in adjudicators
    ])

    accreditation = None
    if judge is not None and viewer.can("judge_list") and (judge.active or viewer.mode != MODE_PUBLIC):
        accreditation = {
            "level": judge.get_accreditation_level_display(),
            "status": judge.get_accreditation_status_display(),
            "marker": publication.staff_marker("judge_list", settings=viewer.settings) if viewer.markers else None,
        }
    if not rows and accreditation is None:
        return None
    seasons = [
        {
            "season": season or "–",
            "league": _league_label(season_rows[0]["tournament"]),
            "tournaments": season_rows,
            "debates": sum(row["debates"] for row in season_rows),
            "chair": sum(row["chair"] for row in season_rows),
        }
        for (season, _league), season_rows in _by_season(rows)
    ]
    return {
        "seasons": seasons,
        "accreditation": accreditation,
        "summary": {
            "debates": sum(row["debates"] for row in rows),
            "tournaments": len(rows),
            "chair": sum(row["chair"] for row in rows),
        },
        "first_season": min((row["tournament"].season for row in rows if row["tournament"].season), default=None),
        "latest": rows[0]["tournament"].starts_on if rows else None,
    }


TAB_ASSESSMENTS = "posudky"


def person_page_context(request, person, viewer, *, extra_tabs=()):
    """Everything person.html needs; None when the viewer may see nothing."""
    judge = JudgeProfile.objects.filter(person=person).first()
    debater = debater_career(person, viewer)
    judging = judge_career(person, viewer, judge)
    if debater is None and judging is None and viewer.mode == MODE_PUBLIC:
        return None

    tabs = []
    if debater:
        tabs.append({"slug": TAB_DEBATER, "label": ROLE_LABELS[ROLE_DEBATER]})
    if judging:
        tabs.append({"slug": TAB_JUDGE, "label": ROLE_LABELS[ROLE_JUDGE]})
    tabs.extend(extra_tabs)
    # Open the role with the most recent activity.
    default = tabs[0] if tabs else None
    if debater and judging and (judging["latest"] or 0) and (
        not debater["latest"] or judging["latest"] > debater["latest"]
    ):
        default = tabs[1]
    wanted = request.GET.get("tab") or (TAB_ASSESSMENTS if "section" in request.GET else None)
    current = next((tab for tab in tabs if tab["slug"] == wanted), default)

    rows = [row for career in (debater, judging) if career for season in career["seasons"]
            for row in season["tournaments"]]
    since = []
    if debater and debater["first_season"]:
        since.append(("debater", debater["first_season"]))
    if judging and judging["first_season"]:
        since.append(("judge", judging["first_season"]))
    user = viewer.user
    return {
        "person": person,
        "mode": viewer.mode,
        "tabs": tabs,
        "current": current,
        "debater": debater,
        "judging": judging,
        "since": since,
        "staff": viewer.markers,
        "anonymous_only": viewer.markers and bool(rows) and all(row["anonymous"] for row in rows),
        "marker": publication.staff_marker("person_pages", settings=viewer.settings) if viewer.markers else None,
        "careers_marker": publication.staff_marker("debater_careers", settings=viewer.settings)
        if viewer.markers else None,
        "judge_admin_url": reverse("judge_detail", args=[judge.public_id])
        if judge and user.is_authenticated and user.has_perm("registry.view_judgeprofile") else None,
    }


@login_not_required
def person_detail(request, public_id):
    """One person: Debatér and Rozhodca tabs, each only with what may be shown."""
    from .people import person_for_user

    settings = PublicationSettings.load()
    user = request.user
    person = Person.objects.filter(public_id=public_id).first()
    own = person is not None and user.is_authenticated and person_for_user(user) == person
    if not own and not publication.can_show(user, "person_pages", settings=settings):
        return _login_or_404(request, settings)
    if person is None:
        raise Http404
    seen = set()
    while person.merged_into_id and person.pk not in seen:
        seen.add(person.pk)
        person = person.merged_into
    if person.public_id != public_id:
        return redirect(f"{person_url(person)}?{request.GET.urlencode()}" if request.GET else person_url(person))

    if publication.is_staff_viewer(user):
        mode = MODE_STAFF
    elif own:
        mode = MODE_SELF
    else:
        mode = MODE_PUBLIC
    if person.hide_name_publicly and mode == MODE_PUBLIC:
        raise Http404
    context = person_page_context(request, person, _viewer(user, settings, mode))
    if context is None:
        raise Http404
    context["own"] = own
    return render(request, "registry/public/person.html", context)


def own_person_page(request, person, extra_context, *, assessments=False):
    """Môj profil: the person page in self mode, plus private judge sections."""
    settings = PublicationSettings.load()
    extra_tabs = [{"slug": TAB_ASSESSMENTS, "label": _("Posudky")}] if assessments else []
    context = person_page_context(
        request, person, _viewer(request.user, settings, MODE_SELF), extra_tabs=extra_tabs
    )
    context.update(extra_context)
    context["own"] = True
    context["account_page"] = True
    return render(request, "registry/public/person.html", context)
