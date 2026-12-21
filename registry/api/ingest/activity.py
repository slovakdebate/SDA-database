"""POST /api/v1/activity/ — adjudicator activity snapshot for one tournament.

Each request carries the complete set of adjudicator counts for one Tabbycat
tournament and replaces whatever was stored for that tournament before.
"""

from django.db import transaction
from django.utils import timezone

from ...models import JudgeActivityImportEvent, JudgeActivityStat, JudgeActivityTournament
from ...services import assign_activity_catalog_if_known, update_judge_activity
from ...tournament_catalog import suggest_assignment, tournament_for_activity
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
    sanitize_activity_stats_payload,
)
from . import IngestResult


RESULT_FIELD = "activity_tournament"
COUNT_FIELDS = (
    "chair_count",
    "panellist_count",
    "unknown_count",
    "fsdl_count",
    "trainee_count",
    "attendance_count",
)


def source_activity_id(payload):
    tournament = require_mapping(payload, "tournament")
    tournament_id = clean_string(
        require_value(tournament, "id", prefix="tournament."), "tournament.id", 128, required=True
    )
    return f"tournament:{tournament_id}"


def check_version(payload):
    version = clean_int(payload.get("version") or 2, "version", positive=True)
    if version < 2:
        raise PayloadValidationError(
            "Activity payload version 1 is no longer supported; send version 2.",
            field="version",
        )


def upsert_activity_tournament(payload, source_system):
    season_data = payload.get("season") if isinstance(payload.get("season"), dict) else {}
    tournament_data = require_mapping(payload, "tournament")
    break_data = (
        payload.get("break_tournament")
        if isinstance(payload.get("break_tournament"), dict)
        else {}
    )
    source_tournament_id = clean_int(tournament_data.get("id"), "tournament.id", required=True)
    source_season_id = "tournament"
    source_break_tournament_id = f"tournament:{source_tournament_id}"

    league_slug = clean_string(
        season_data.get("league_slug") or tournament_data.get("league_slug"),
        "season.league_slug",
        80,
    )
    league_name = clean_string(
        season_data.get("league") or tournament_data.get("league"), "season.league", 40
    )
    region_data = break_data.get("region")
    if isinstance(region_data, dict):
        region_name = clean_string(region_data.get("name"), "break_tournament.region.name", 80)
        region_slug = clean_string(region_data.get("slug"), "break_tournament.region.slug", 80)
    else:
        region_name = clean_string(break_data.get("region_name"), "break_tournament.region_name", 80)
        region_slug = clean_string(break_data.get("region_slug"), "break_tournament.region_slug", 80)

    defaults = {
        "source_tournament_id": source_tournament_id,
        "season_slug": clean_string(season_data.get("slug"), "season.slug", 120),
        "season_name": clean_string(
            season_data.get("name") or tournament_data.get("season"), "season.name", 120
        ),
        "league": league_name,
        "tournament_slug": clean_string(
            tournament_data.get("slug") or source_tournament_id, "tournament.slug", 120
        ),
        "tournament_name": clean_string(
            tournament_data.get("name") or "Turnaj bez názvu", "tournament.name", 255
        ),
        "tournament_short_name": clean_string(
            tournament_data.get("short_name"), "tournament.short_name", 80
        ),
        "tournament_season": clean_string(
            tournament_data.get("season"), "tournament.season", 40
        ),
        "counts_for_break": bool(break_data.get("counts_for_break", True)),
        "frozen_at": parse_payload_datetime(
            break_data.get("frozen_at"), "break_tournament.frozen_at"
        ),
    }
    default_season = (defaults["tournament_season"] or defaults["season_name"])[:40]

    # Reuse the newest record for this Tabbycat tournament, including rows
    # created by the retired version-1 payload (keyed by season/break IDs).
    activity_tournament = (
        JudgeActivityTournament.objects.select_for_update()
        .filter(source_system=source_system, source_tournament_id=source_tournament_id)
        .order_by("-updated_at", "-id")
        .first()
    )
    created = activity_tournament is None
    if created:
        activity_tournament, created = JudgeActivityTournament.objects.update_or_create(
            source_system=source_system,
            source_season_id=source_season_id,
            source_break_tournament_id=source_break_tournament_id,
            defaults=defaults,
        )
    else:
        for field, value in defaults.items():
            setattr(activity_tournament, field, value)
        activity_tournament.source_season_id = source_season_id
        activity_tournament.source_break_tournament_id = source_break_tournament_id
        activity_tournament.save(
            update_fields=[
                "source_season_id",
                "source_break_tournament_id",
                *defaults.keys(),
                "updated_at",
            ]
        )
    if created and default_season:
        activity_tournament.season = default_season
        activity_tournament.save(update_fields=["season", "updated_at"])
    assign_activity_catalog_if_known(
        activity_tournament,
        league_name=defaults["league"],
        league_slug=league_slug,
        season_name=activity_tournament.season or default_season,
        region_name=region_name,
        region_slug=region_slug,
    )
    tournament, _ = tournament_for_activity(activity_tournament)
    suggest_assignment(
        tournament,
        season_name=activity_tournament.season or default_season,
        league_name=defaults["league"],
        league_slug=league_slug,
        region_name=region_name,
        region_slug=region_slug,
    )
    return activity_tournament


def activity_stat_values(row, index):
    prefix = f"adjudicators[{index}]"
    counts = {
        field: clean_int(row.get(field) or 0, f"{prefix}.{field}", positive=True) or 0
        for field in COUNT_FIELDS
    }
    return {
        "source_judge_profile_id": clean_string(
            row.get("judge_profile_id"), f"{prefix}.judge_profile_id", 128
        ),
        "local_adjudicator_id": clean_string(
            row.get("local_adjudicator_id"), f"{prefix}.local_adjudicator_id", 128
        ),
        "source_name": clean_string(row.get("name"), f"{prefix}.name", 255),
        "source_email": clean_string(row.get("email"), f"{prefix}.email", 254),
        **counts,
    }


def replace_activity_stats(activity_tournament, rows, source_system):
    JudgeActivityStat.objects.filter(activity_tournament=activity_tournament).delete()
    activity_at = activity_tournament.frozen_at or timezone.now()

    # Several rows can resolve to one profile (e.g. via a merge alias); their
    # counts are summed so the unique (tournament, judge) row stays valid.
    by_judge = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise PayloadValidationError(
                f"Invalid object: adjudicators[{index}]", field=f"adjudicators[{index}]"
            )
        values = activity_stat_values(row, index)
        judge = resolve_activity_judge(row, source_system)
        if judge.pk in by_judge:
            existing = by_judge[judge.pk][1]
            for field in COUNT_FIELDS:
                existing[field] += values[field]
        else:
            by_judge[judge.pk] = (judge, values)

    stats = []
    for judge, values in by_judge.values():
        total = values["chair_count"] + values["panellist_count"] + values["unknown_count"]
        stats.append(
            JudgeActivityStat(
                activity_tournament=activity_tournament,
                judge_profile=judge,
                total_count=total,
                **values,
            )
        )
        if total > 0 or values["fsdl_count"] > 0 or values["trainee_count"] > 0:
            update_judge_activity(judge, activity_at)
    JudgeActivityStat.objects.bulk_create(stats)


def event_extra(payload):
    try:
        activity_id = source_activity_id(payload) if isinstance(payload, dict) else ""
    except PayloadValidationError:
        activity_id = ""
    return {
        "source_system": str((payload or {}).get("source_system") or "")[:80]
        if isinstance(payload, dict)
        else "",
        "source_activity_id": activity_id[:255],
    }


@transaction.atomic
def ingest(payload, key):
    sanitized = sanitize_activity_stats_payload(payload)
    digest = payload_hash(sanitized)
    check_version(payload)
    source_system = clean_string(
        require_value(payload, "source_system"), "source_system", 80, required=True
    )
    source_activity_id(payload)
    rows = require_list(payload, "adjudicators")

    start = idempotency.begin(
        JudgeActivityImportEvent, RESULT_FIELD, key, sanitized, digest, extra=event_extra(payload)
    )
    if start.replayed:
        return IngestResult(
            JudgeActivityImportEvent.STATUS_REPLAYED, start.event.activity_tournament, start.event
        )

    existed = JudgeActivityTournament.objects.filter(
        source_system=source_system,
        source_tournament_id=clean_int(payload["tournament"].get("id"), "tournament.id"),
    ).exists()
    activity_tournament = upsert_activity_tournament(payload, source_system)
    replace_activity_stats(activity_tournament, rows, source_system)
    idempotency.finish(start.event, RESULT_FIELD, activity_tournament)
    status = "updated" if existed else JudgeActivityImportEvent.STATUS_IMPORTED
    return IngestResult(status, activity_tournament, start.event)


def record_failure(payload, key, message):
    return idempotency.record_failure(
        JudgeActivityImportEvent,
        RESULT_FIELD,
        key,
        sanitize_activity_stats_payload(payload),
        message,
        extra=event_extra(payload),
    )


def serialize(result):
    return {
        "id": result.obj.pk,
        "source_id": f"tournament:{result.obj.source_tournament_id}",
        "adjudicator_count": result.obj.stats.count(),
    }
