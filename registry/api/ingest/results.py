"""POST /api/v1/results/ — full results snapshot of one tournament.

Contract: docs/results-api.md. Each snapshot replaces everything stored for
the tournament, in one transaction. People are matched through
registry/people.py (speakers) and the judge identity policy (adjudicators).
"""

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from ...models import (
    BreakCategory,
    BreakResult,
    Debate,
    DebateAdjudication,
    DebateTeam,
    Institution,
    Motion,
    PersonIdentifier,
    ResultsImportEvent,
    Round,
    SpeakerCategory,
    SpeakerStanding,
    Speech,
    Team,
    TeamMember,
    TeamStanding,
    Tournament,
    TournamentAdjudicator,
)
from ...people import resolve_people_bulk
from ...tournament_catalog import suggest_assignment
from .. import idempotency
from ..errors import PayloadValidationError
from ..identity import resolve_activity_judge
from ..payload import (
    clean_int,
    clean_string,
    parse_payload_datetime,
    payload_hash,
    require_list,
    require_mapping,
    require_value,
)
from . import IngestResult


RESULT_FIELD = "tournament"
SUPPORTED_VERSION = 1
LISTS = (
    "institutions",
    "break_categories",
    "speaker_categories",
    "teams",
    "adjudicators",
    "rounds",
    "debates",
    "team_standings",
    "speaker_standings",
    "breaks",
)


# Tabbycat standings preferences (metric keys in the configured order). They
# decide which tab columns show and in which order; JSON object key order is not
# kept by PostgreSQL, so the metrics alone cannot tell.
PRECEDENCE_KEYS = (
    "team_standings_precedence",
    "team_standings_extra_metrics",
    "speaker_standings_precedence",
    "speaker_standings_extra_metrics",
)


def _metric_keys(value, field):
    if not isinstance(value, list) or len(value) > 30:
        raise PayloadValidationError(f"Invalid list of metric keys: {field}", field=field)
    return [clean_string(item, field, 40, required=True) for item in value]


# ---------------------------------------------------------------- helpers


def _float(value, field):
    if value in ("", None):
        return None
    if isinstance(value, bool):
        raise PayloadValidationError(f"Invalid number: {field}", field=field)
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise PayloadValidationError(f"Invalid number: {field}", field=field) from exc
    if number != number:  # NaN
        return None
    return number


def _date(value, field):
    if value in ("", None):
        return None
    parsed = parse_date(str(value)[:10])
    if parsed is None:
        raise PayloadValidationError(f"Invalid date: {field}", field=field)
    return parsed


def _side(value, field):
    """Tabbycat side sequence: 0, 1, … or -1 for a bye."""
    side = clean_int(value, field, required=True)
    if side < DebateTeam.SIDE_BYE:
        raise PayloadValidationError(f"Invalid side (-1 for a bye, else 0 or more): {field}", field=field)
    return side


def _bool(value):
    return bool(value) if value is not None else None


def _items(payload, key):
    items = payload.get(key) or []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise PayloadValidationError(
                f"Invalid object: {key}[{index}]", field=f"{key}[{index}]"
            )
        yield index, item


def _ref(mapping, value, field, *, required=True):
    if value in (None, ""):
        if required:
            raise PayloadValidationError(f"Missing reference: {field}", field=field)
        return None
    try:
        return mapping[int(value)]
    except (KeyError, TypeError, ValueError) as exc:
        raise PayloadValidationError(
            f"Reference not found in this snapshot: {field}={value}", field=field
        ) from exc


def _metrics(value):
    if not isinstance(value, dict):
        return {}
    cleaned = {}
    for key, metric in value.items():
        if isinstance(metric, bool) or not isinstance(metric, (int, float)):
            cleaned[str(key)] = None
        elif metric != metric:  # NaN
            cleaned[str(key)] = None
        else:
            cleaned[str(key)] = metric
    return cleaned


def _scored_items(value):
    """[{name, score}] lists (criteria, cross-examination) with clean numbers."""
    if not isinstance(value, list):
        return []
    rows = []
    for item in value:
        if isinstance(item, dict):
            rows.append(
                {
                    "name": str(item.get("name") or "")[:100],
                    "score": _float(item.get("score"), "score"),
                }
            )
    return rows


def results_summary(payload):
    """What the import log keeps: no names, emails or scores, only counts."""
    tournament = payload.get("tournament") if isinstance(payload, dict) else None
    tournament = tournament if isinstance(tournament, dict) else {}
    summary = {
        "source_system": payload.get("source_system") if isinstance(payload, dict) else None,
        "version": payload.get("version") if isinstance(payload, dict) else None,
        "generated_at": payload.get("generated_at") if isinstance(payload, dict) else None,
        "tournament": {
            key: tournament.get(key)
            for key in ("id", "slug", "name", "short_name", "season", "league")
            if key in tournament
        },
    }
    if isinstance(payload, dict):
        summary["counts"] = {
            key: len(payload[key]) for key in LISTS if isinstance(payload.get(key), list)
        }
    return summary


def source_tournament_id(payload):
    tournament = require_mapping(payload, "tournament")
    return clean_int(
        require_value(tournament, "id", prefix="tournament."), "tournament.id", required=True
    )


def event_extra(payload):
    try:
        tournament_id = str(source_tournament_id(payload)) if isinstance(payload, dict) else ""
    except PayloadValidationError:
        tournament_id = ""
    return {
        "source_system": str((payload or {}).get("source_system") or "")[:80]
        if isinstance(payload, dict)
        else "",
        "source_tournament_id": tournament_id,
    }


# ---------------------------------------------------------------- import


def _earliest_round_date(payload):
    dates = []
    for index, row in _items(payload, "rounds"):
        starts_at = parse_payload_datetime(row.get("starts_at"), f"rounds[{index}].starts_at")
        if starts_at:
            dates.append(starts_at.date())
    return min(dates) if dates else None


def upsert_tournament(payload, source_system, generated_at):
    """Create or update the tournament without losing what is already known.

    A value the payload leaves empty never erases a value stored earlier
    (e.g. the season the feedback import derived from real feedback dates),
    and a missing season is derived from when the tournament took place,
    never from when it was exported.
    """
    data = require_mapping(payload, "tournament")
    tabbycat_id = source_tournament_id(payload)
    existing = Tournament.objects.filter(
        source_system=source_system, tabbycat_id=tabbycat_id
    ).first()

    def keep(field, value):
        if value in (None, "") and existing is not None:
            return getattr(existing, field)
        return value

    starts_on = keep("starts_on", _date(data.get("starts_on"), "tournament.starts_on"))
    ends_on = keep("ends_on", _date(data.get("ends_on"), "tournament.ends_on"))
    source_season = keep(
        "source_season", clean_string(data.get("season"), "tournament.season", 20)
    )
    held_on = starts_on or _earliest_round_date(payload) or ends_on
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    break_tournament = (
        data.get("break_tournament") if isinstance(data.get("break_tournament"), dict) else {}
    )
    defaults = {
        "slug": clean_string(data.get("slug") or tabbycat_id, "tournament.slug", 120),
        "name": clean_string(require_value(data, "name", prefix="tournament."), "tournament.name", 255, required=True),
        "short_name": keep("short_name", clean_string(data.get("short_name"), "tournament.short_name", 80)),
        "source_season": source_season,
        "league_format": keep("league_format", clean_string(data.get("league"), "tournament.league", 120)),
        "league_slug": keep("league_slug", clean_string(data.get("league_slug"), "tournament.league_slug", 80)),
        "starts_on": starts_on,
        "ends_on": ends_on,
        "format": {
            "teams_per_debate": clean_int(fmt.get("teams_per_debate"), "tournament.format.teams_per_debate", positive=True),
            "speakers_per_team": clean_int(fmt.get("speakers_per_team"), "tournament.format.speakers_per_team", positive=True),
            "reply_speeches": bool(fmt.get("reply_speeches")),
            "uses_cross_examination": bool(fmt.get("uses_cross_examination")),
            # Tabbycat's adjudicator_weighting preference, e.g. "weighted-to-three"
            # (SDA): speech scores are then weighted panel totals.
            **(
                {"adjudicator_weighting": clean_string(
                    fmt.get("adjudicator_weighting"), "tournament.format.adjudicator_weighting", 40
                )}
                if fmt.get("adjudicator_weighting") else {}
            ),
            **{
                key: _metric_keys(fmt.get(key), f"tournament.format.{key}")
                for key in PRECEDENCE_KEYS
                if fmt.get(key) is not None
            },
        },
        "break_tournament": break_tournament or (existing.break_tournament if existing else {}),
    }
    tournament, created = Tournament.objects.update_or_create(
        source_system=source_system, tabbycat_id=tabbycat_id, defaults=defaults
    )
    suggest_assignment(
        tournament, season_name=source_season, held_on=held_on, created=created
    )
    return tournament


def clear_results(tournament):
    for model in (
        BreakResult,
        SpeakerStanding,
        TeamStanding,
        DebateAdjudication,
        Speech,
        DebateTeam,
        Debate,
        Motion,
        Round,
        TeamMember,
        TournamentAdjudicator,
        Team,
        SpeakerCategory,
        BreakCategory,
        Institution,
    ):
        model.objects.filter(tournament=tournament).delete()


def store_results(tournament, payload, source_system):
    t = tournament

    # Rows are built and validated in memory, then written with bulk_create:
    # a large tournament is thousands of rows and must import well inside
    # Heroku's 30-second request limit.
    institutions = {}
    for i, row in _items(payload, "institutions"):
        sid = clean_int(row.get("id"), f"institutions[{i}].id", required=True)
        institutions[sid] = Institution(
            tournament=t,
            source_id=sid,
            name=clean_string(row.get("name"), f"institutions[{i}].name", 255, required=True),
            code=clean_string(row.get("code"), f"institutions[{i}].code", 40),
            region=clean_string(row.get("region"), f"institutions[{i}].region", 100),
        )
    Institution.objects.bulk_create(institutions.values())

    break_categories = {}
    for i, row in _items(payload, "break_categories"):
        sid = clean_int(row.get("id"), f"break_categories[{i}].id", required=True)
        break_categories[sid] = BreakCategory(
            tournament=t,
            source_id=sid,
            slug=clean_string(row.get("slug"), f"break_categories[{i}].slug", 80),
            name=clean_string(row.get("name"), f"break_categories[{i}].name", 100, required=True),
            is_general=bool(row.get("is_general", True)),
            break_size=clean_int(row.get("break_size") or 0, f"break_categories[{i}].break_size", positive=True) or 0,
        )
    BreakCategory.objects.bulk_create(break_categories.values())

    speaker_categories = {}
    for i, row in _items(payload, "speaker_categories"):
        sid = clean_int(row.get("id"), f"speaker_categories[{i}].id", required=True)
        speaker_categories[sid] = SpeakerCategory(
            tournament=t,
            source_id=sid,
            slug=clean_string(row.get("slug"), f"speaker_categories[{i}].slug", 80),
            name=clean_string(row.get("name"), f"speaker_categories[{i}].name", 100, required=True),
        )
    SpeakerCategory.objects.bulk_create(speaker_categories.values())

    teams, team_break_categories, speaker_rows = {}, [], []
    for i, row in _items(payload, "teams"):
        prefix = f"teams[{i}]"
        sid = clean_int(row.get("id"), f"{prefix}.id", required=True)
        season_team = row.get("season_team") if isinstance(row.get("season_team"), dict) else {}
        teams[sid] = Team(
            tournament=t,
            source_id=sid,
            name=clean_string(row.get("name"), f"{prefix}.name", 255, required=True),
            short_name=clean_string(row.get("short_name"), f"{prefix}.short_name", 80),
            code_name=clean_string(row.get("code_name"), f"{prefix}.code_name", 150),
            institution=_ref(institutions, row.get("institution_id"), f"{prefix}.institution_id", required=False),
            season_team_source_id=clean_int(season_team.get("id"), f"{prefix}.season_team.id"),
            season_team_name=clean_string(season_team.get("name"), f"{prefix}.season_team.name", 150),
        )
        for value in row.get("break_category_ids") or []:
            team_break_categories.append(
                (sid, _ref(break_categories, value, f"{prefix}.break_category_ids"))
            )
        for j, speaker in enumerate(row.get("speakers") or []):
            sprefix = f"{prefix}.speakers[{j}]"
            if not isinstance(speaker, dict):
                raise PayloadValidationError(f"Invalid object: {sprefix}", field=sprefix)
            speaker_rows.append({
                "team": sid,
                "id": clean_int(speaker.get("id"), f"{sprefix}.id", required=True),
                "name": clean_string(speaker.get("name"), f"{sprefix}.name", 255, required=True),
                "email": clean_string(speaker.get("email"), f"{sprefix}.email", 254),
                "anonymous": bool(speaker.get("anonymous")),
                "categories": [
                    _ref(speaker_categories, value, f"{sprefix}.speaker_category_ids")
                    for value in (speaker.get("speaker_category_ids") or [])
                ],
            })
    Team.objects.bulk_create(teams.values())
    Team.break_categories.through.objects.bulk_create(
        [
            Team.break_categories.through(team_id=teams[team_sid].pk, breakcategory_id=category.pk)
            for team_sid, category in team_break_categories
        ],
        ignore_conflicts=True,
    )

    people = resolve_people_bulk(
        source_system=source_system,
        kind=PersonIdentifier.KIND_SPEAKER,
        rows=[(row["id"], row["name"], row["email"]) for row in speaker_rows],
    )
    members = {}
    for row in speaker_rows:
        members[row["id"]] = TeamMember(
            tournament=t,
            team=teams[row["team"]],
            source_id=row["id"],
            person=people[str(row["id"])],
            name=row["name"],
            anonymous=row["anonymous"],
        )
    TeamMember.objects.bulk_create(members.values())
    TeamMember.speaker_categories.through.objects.bulk_create(
        [
            TeamMember.speaker_categories.through(
                teammember_id=members[row["id"]].pk, speakercategory_id=category.pk
            )
            for row in speaker_rows
            for category in row["categories"]
        ],
        ignore_conflicts=True,
    )

    adjudicators = {}
    for i, row in _items(payload, "adjudicators"):
        prefix = f"adjudicators[{i}]"
        sid = clean_int(row.get("id"), f"{prefix}.id", required=True)
        name = clean_string(row.get("name"), f"{prefix}.name", 255, required=True)
        judge = resolve_activity_judge(
            {
                "judge_profile_id": row.get("judge_profile_id"),
                "local_adjudicator_id": sid,
                "name": name,
                "email": row.get("email"),
            },
            source_system,
        )
        adjudicators[sid] = TournamentAdjudicator(
            tournament=t,
            source_id=sid,
            person=judge.person,
            name=name,
            institution=_ref(institutions, row.get("institution_id"), f"{prefix}.institution_id", required=False),
            anonymous=bool(row.get("anonymous")),
            trainee=bool(row.get("trainee")),
            independent=bool(row.get("independent")),
            adj_core=bool(row.get("adj_core")),
        )

    TournamentAdjudicator.objects.bulk_create(adjudicators.values())

    rounds, motions = {}, {}
    for i, row in _items(payload, "rounds"):
        prefix = f"rounds[{i}]"
        sid = clean_int(row.get("id"), f"{prefix}.id", required=True)
        stage = row.get("stage")
        if stage not in {Round.STAGE_PRELIMINARY, Round.STAGE_ELIMINATION}:
            raise PayloadValidationError(
                f"Invalid stage (preliminary or elimination): {prefix}.stage", field=f"{prefix}.stage"
            )
        round_ = Round(
            tournament=t,
            source_id=sid,
            seq=clean_int(row.get("seq"), f"{prefix}.seq", required=True, positive=True),
            name=clean_string(row.get("name"), f"{prefix}.name", 80, required=True),
            abbreviation=clean_string(row.get("abbreviation"), f"{prefix}.abbreviation", 20),
            stage=stage,
            break_category=_ref(break_categories, row.get("break_category_id"), f"{prefix}.break_category_id", required=False),
            silent=bool(row.get("silent")),
            starts_at=parse_payload_datetime(row.get("starts_at"), f"{prefix}.starts_at"),
        )
        rounds[sid] = round_
        for j, motion in enumerate(row.get("motions") or []):
            mprefix = f"{prefix}.motions[{j}]"
            if not isinstance(motion, dict):
                raise PayloadValidationError(f"Invalid object: {mprefix}", field=mprefix)
            motion_id = clean_int(motion.get("id"), f"{mprefix}.id", required=True)
            motions[motion_id] = Motion(
                tournament=t,
                round=round_,
                source_id=motion_id,
                seq=clean_int(motion.get("seq") or 1, f"{mprefix}.seq", positive=True) or 1,
                reference=clean_string(motion.get("reference"), f"{mprefix}.reference", 100),
                text=str(motion.get("text") or ""),
                info_slide=str(motion.get("info_slide") or ""),
            )

    Round.objects.bulk_create(rounds.values())
    for motion in motions.values():
        motion.round = motion.round  # refresh round_id now that rounds have keys
    Motion.objects.bulk_create(motions.values())

    debates, debate_teams, speeches, panels = [], [], [], []
    for i, row in _items(payload, "debates"):
        prefix = f"debates[{i}]"
        debate = Debate(
            tournament=t,
            source_id=clean_int(row.get("id"), f"{prefix}.id", required=True),
            round=_ref(rounds, row.get("round_id"), f"{prefix}.round_id"),
            motion=_ref(motions, row.get("motion_id"), f"{prefix}.motion_id", required=False),
            forfeit=bool(row.get("forfeit")),
        )
        debates.append(debate)
        for j, side in enumerate(row.get("teams") or []):
            sprefix = f"{prefix}.teams[{j}]"
            if not isinstance(side, dict):
                raise PayloadValidationError(f"Invalid object: {sprefix}", field=sprefix)
            debate_team = DebateTeam(
                tournament=t,
                debate=debate,
                team=_ref(teams, side.get("team_id"), f"{sprefix}.team_id"),
                side=_side(side.get("side"), f"{sprefix}.side"),
                side_name=clean_string(side.get("side_name"), f"{sprefix}.side_name", 40),
                win=_bool(side.get("win")),
                points=clean_int(side.get("points"), f"{sprefix}.points", positive=True),
                score=_float(side.get("score"), f"{sprefix}.score"),
                votes_given=clean_int(side.get("votes_given"), f"{sprefix}.votes_given", positive=True),
                votes_possible=clean_int(side.get("votes_possible"), f"{sprefix}.votes_possible", positive=True),
                cross_examination=_scored_items(side.get("cross_examination")),
            )
            debate_teams.append(debate_team)
            for k, speech in enumerate(side.get("speakers") or []):
                pprefix = f"{sprefix}.speakers[{k}]"
                if not isinstance(speech, dict):
                    raise PayloadValidationError(f"Invalid object: {pprefix}", field=pprefix)
                speeches.append(
                    Speech(
                        tournament=t,
                        debate_team=debate_team,
                        member=_ref(members, speech.get("speaker_id"), f"{pprefix}.speaker_id"),
                        position=clean_int(speech.get("position"), f"{pprefix}.position", required=True, positive=True),
                        reply=bool(speech.get("reply")),
                        score=_float(speech.get("score"), f"{pprefix}.score"),
                        rank=clean_int(speech.get("rank"), f"{pprefix}.rank", positive=True),
                        ghost=bool(speech.get("ghost")),
                        criteria=_scored_items(speech.get("criteria")),
                    )
                )
        for j, seat in enumerate(row.get("adjudicators") or []):
            aprefix = f"{prefix}.adjudicators[{j}]"
            if not isinstance(seat, dict):
                raise PayloadValidationError(f"Invalid object: {aprefix}", field=aprefix)
            role = seat.get("role")
            if role not in dict(DebateAdjudication.ROLE_CHOICES):
                raise PayloadValidationError(f"Invalid role: {aprefix}.role", field=f"{aprefix}.role")
            panels.append(
                DebateAdjudication(
                    tournament=t,
                    debate=debate,
                    adjudicator=_ref(adjudicators, seat.get("adjudicator_id"), f"{aprefix}.adjudicator_id"),
                    role=role,
                )
            )
    Debate.objects.bulk_create(debates)
    for debate_team in debate_teams:
        debate_team.debate = debate_team.debate
    DebateTeam.objects.bulk_create(debate_teams)
    for speech in speeches:
        speech.debate_team = speech.debate_team
    Speech.objects.bulk_create(speeches)
    for seat in panels:
        seat.debate = seat.debate
    DebateAdjudication.objects.bulk_create(panels)

    TeamStanding.objects.bulk_create(
        [
            TeamStanding(
                tournament=t,
                team=_ref(teams, row.get("team_id"), f"team_standings[{i}].team_id"),
                rank=clean_int(row.get("rank"), f"team_standings[{i}].rank", positive=True),
                rank_tied=bool(row.get("rank_tied")),
                metrics=_metrics(row.get("metrics")),
            )
            for i, row in _items(payload, "team_standings")
        ]
    )
    speaker_rows = []
    for i, row in _items(payload, "speaker_standings"):
        kind = row.get("kind") or SpeakerStanding.KIND_SUBSTANTIVE
        if kind not in dict(SpeakerStanding.KIND_CHOICES):
            raise PayloadValidationError(
                f"Invalid kind: speaker_standings[{i}].kind", field=f"speaker_standings[{i}].kind"
            )
        speaker_rows.append(
            SpeakerStanding(
                tournament=t,
                member=_ref(members, row.get("speaker_id"), f"speaker_standings[{i}].speaker_id"),
                speaker_category=_ref(
                    speaker_categories, row.get("speaker_category_id"),
                    f"speaker_standings[{i}].speaker_category_id", required=False,
                ),
                kind=kind,
                rank=clean_int(row.get("rank"), f"speaker_standings[{i}].rank", positive=True),
                rank_tied=bool(row.get("rank_tied")),
                metrics=_metrics(row.get("metrics")),
            )
        )
    SpeakerStanding.objects.bulk_create(speaker_rows)
    BreakResult.objects.bulk_create(
        [
            BreakResult(
                tournament=t,
                break_category=_ref(break_categories, row.get("break_category_id"), f"breaks[{i}].break_category_id"),
                team=_ref(teams, row.get("team_id"), f"breaks[{i}].team_id"),
                rank=clean_int(row.get("rank"), f"breaks[{i}].rank", positive=True),
                break_rank=clean_int(row.get("break_rank"), f"breaks[{i}].break_rank", positive=True),
                remark=clean_string(row.get("remark"), f"breaks[{i}].remark", 10),
            )
            for i, row in _items(payload, "breaks")
        ]
    )


@transaction.atomic
def ingest(payload, key):
    version = clean_int(require_value(payload, "version"), "version", required=True)
    if version != SUPPORTED_VERSION:
        raise PayloadValidationError(
            f"Unsupported results version {version}; this server accepts {SUPPORTED_VERSION}.",
            field="version",
        )
    source_system = clean_string(
        require_value(payload, "source_system"), "source_system", 80, required=True
    )
    tabbycat_id = source_tournament_id(payload)
    generated_at = parse_payload_datetime(require_value(payload, "generated_at"), "generated_at")
    for key_name in LISTS:
        require_list(payload, key_name)

    digest = payload_hash(payload)
    start = idempotency.begin(
        ResultsImportEvent, RESULT_FIELD, key, results_summary(payload), digest,
        extra=event_extra(payload),
    )
    current = Tournament.objects.filter(
        source_system=source_system, tabbycat_id=tabbycat_id
    ).first()
    if start.replayed and current is not None and current.results_idempotency_key == key:
        return IngestResult(ResultsImportEvent.STATUS_REPLAYED, start.event.tournament, start.event)
    # Otherwise this is new, or an older snapshot sent again after a
    # correction was reverted (A → B → A): apply it so it becomes current.

    had_results = current is not None and current.has_results
    tournament = upsert_tournament(payload, source_system, generated_at)
    clear_results(tournament)
    store_results(tournament, payload, source_system)
    tournament.results_idempotency_key = key
    tournament.results_generated_at = generated_at
    tournament.results_imported_at = timezone.now()
    tournament.save(
        update_fields=[
            "results_idempotency_key",
            "results_generated_at",
            "results_imported_at",
            "updated_at",
        ]
    )
    idempotency.finish(start.event, RESULT_FIELD, tournament)
    return IngestResult(
        "updated" if had_results else ResultsImportEvent.STATUS_IMPORTED, tournament, start.event
    )


def record_failure(payload, key, message):
    return idempotency.record_failure(
        ResultsImportEvent,
        RESULT_FIELD,
        key,
        results_summary(payload if isinstance(payload, dict) else {}),
        message,
        extra=event_extra(payload),
    )


def serialize(result):
    tournament = result.obj
    return {
        "id": tournament.pk,
        "source_id": f"tournament:{tournament.tabbycat_id}",
        "counts": {
            "teams": tournament.teams.count(),
            "speakers": tournament.team_members.count(),
            "debates": tournament.debates.count(),
        },
    }
