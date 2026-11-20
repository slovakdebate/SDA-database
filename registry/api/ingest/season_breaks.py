"""Ingest for /api/v1/season-breaks/: a league season's published break standings.

Tabbycat's seasonbreaks app owns the rules (regional quotas, best N−1
tournaments, manual advances) and publishes a frozen public snapshot. We store
that snapshot as sent, after checking its shape, and never recompute it.
Payload (docs/tabbycat-api.md, "Season breaks"):

    {"version": 1, "source_system": "tabbycat-sda", "generated_at": "…",
     "season": "2026/2027",          # optional, else from snapshot.published_at
     "snapshot": <BreakSeason.public_snapshot>}
"""

import math
import re

from django.db import transaction

from ...models import SeasonBreakSnapshot, SeasonBreaksImportEvent
from ...seasons import season_name_for_date
from .. import idempotency
from ..errors import PayloadValidationError
from ..payload import (
    clean_int,
    clean_string,
    parse_payload_datetime,
    payload_hash,
    require_mapping,
    require_value,
)
from . import IngestResult


RESULT_FIELD = "snapshot"
SUPPORTED_VERSION = 1
SUPPORTED_SNAPSHOT_VERSION = 1
SEASON_PATTERN = re.compile(r"^\d{4}/\d{4}$")
MAX_REGIONS = 50
MAX_ROWS = 2000


def _float(value, field):
    if value in ("", None):
        return 0.0
    if isinstance(value, bool):
        raise PayloadValidationError(f"Invalid number: {field}", field=field)
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise PayloadValidationError(f"Invalid number: {field}", field=field) from exc
    if not math.isfinite(parsed):
        raise PayloadValidationError(f"Invalid number: {field}", field=field)
    return parsed


def _list(value, field, limit):
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise PayloadValidationError(f"Missing or invalid list: {field}", field=field)
    if len(value) > limit:
        raise PayloadValidationError(f"Too many items (max {limit}): {field}", field=field)
    return value


def _row(row, field):
    if not isinstance(row, dict):
        raise PayloadValidationError(f"Invalid object: {field}", field=field)
    return {
        "rank": clean_int(row.get("rank"), f"{field}.rank", required=True, positive=True),
        "team": clean_string(row.get("team"), f"{field}.team", 150, required=True),
        "team_id": clean_int(row.get("team_id"), f"{field}.team_id"),
        "region": clean_string(row.get("region"), f"{field}.region", 100),
        "region_id": clean_int(row.get("region_id"), f"{field}.region_id"),
        "wins": _float(row.get("wins"), f"{field}.wins"),
        "ballots": _float(row.get("ballots"), f"{field}.ballots"),
        "speaker_score": _float(row.get("speaker_score"), f"{field}.speaker_score"),
        "participations": clean_int(row.get("participations"), f"{field}.participations", positive=True) or 0,
        "advancing": bool(row.get("advancing")),
    }


def clean_snapshot(snapshot):
    version = clean_int(snapshot.get("version"), "snapshot.version", required=True)
    if version != SUPPORTED_SNAPSHOT_VERSION:
        raise PayloadValidationError(
            f"Unsupported snapshot version {version}; this server accepts {SUPPORTED_SNAPSHOT_VERSION}.",
            field="snapshot.version",
        )
    season = require_mapping(snapshot, "season", "snapshot.")
    published_at = parse_payload_datetime(snapshot.get("published_at"), "snapshot.published_at")
    regions = []
    seen = set()
    for index, region in enumerate(_list(snapshot.get("regions"), "snapshot.regions", MAX_REGIONS)):
        field = f"snapshot.regions[{index}]"
        if not isinstance(region, dict):
            raise PayloadValidationError(f"Invalid object: {field}", field=field)
        region_id = clean_int(region.get("id"), f"{field}.id", required=True)
        if region_id in seen:
            raise PayloadValidationError(f"Duplicate region id: {field}.id", field=f"{field}.id")
        seen.add(region_id)
        regions.append({
            "id": region_id,
            "name": clean_string(region.get("name"), f"{field}.name", 100, required=True),
            "seq": clean_int(region.get("seq"), f"{field}.seq") or 0,
            "slots": clean_int(region.get("slots"), f"{field}.slots", positive=True) or 0,
            "participations": clean_int(region.get("participations"), f"{field}.participations", positive=True) or 0,
            "ranking": [
                _row(row, f"{field}.ranking[{row_index}]")
                for row_index, row in enumerate(_list(region.get("ranking"), f"{field}.ranking", MAX_ROWS))
            ],
        })
    return {
        "version": version,
        "published_at": published_at.isoformat() if published_at else None,
        "show_global_ranking": bool(snapshot.get("show_global_ranking")),
        "season": {
            "id": clean_int(season.get("id"), "snapshot.season.id", required=True),
            "name": clean_string(season.get("name"), "snapshot.season.name", 150, required=True),
            "slug": clean_string(season.get("slug"), "snapshot.season.slug", 100),
            "league": clean_string(season.get("league"), "snapshot.season.league", 80, required=True),
            "league_slug": clean_string(season.get("league_slug"), "snapshot.season.league_slug", 80, required=True),
            "regional_slots": clean_int(season.get("regional_slots"), "snapshot.season.regional_slots", positive=True) or 0,
            "invited_teams": clean_int(season.get("invited_teams"), "snapshot.season.invited_teams", positive=True) or 0,
        },
        "regions": regions,
        "global_ranking": [
            _row(row, f"snapshot.global_ranking[{index}]")
            for index, row in enumerate(
                _list(snapshot.get("global_ranking"), "snapshot.global_ranking", MAX_ROWS * MAX_REGIONS)
            )
        ],
    }, published_at


def _source_season_id(payload):
    snapshot = payload.get("snapshot") if isinstance(payload.get("snapshot"), dict) else {}
    season = snapshot.get("season") if isinstance(snapshot.get("season"), dict) else {}
    return str(season.get("id") or "")[:128]


def summary(payload):
    """What the import log keeps: identifiers and counts, not the standings."""
    snapshot = payload.get("snapshot") if isinstance(payload.get("snapshot"), dict) else {}
    season = snapshot.get("season") if isinstance(snapshot.get("season"), dict) else {}
    regions = snapshot.get("regions") if isinstance(snapshot.get("regions"), list) else []
    return {
        "version": payload.get("version"),
        "source_system": payload.get("source_system"),
        "generated_at": payload.get("generated_at"),
        "season": payload.get("season"),
        "snapshot": {
            "season": {key: season.get(key) for key in ("id", "name", "league_slug")},
            "published_at": snapshot.get("published_at"),
            "regions": len(regions),
            "rows": sum(len(r.get("ranking") or []) for r in regions if isinstance(r, dict)),
        },
    }


def _extra(payload):
    return {
        "source_system": str(payload.get("source_system") or "")[:80],
        "source_season_id": _source_season_id(payload),
    }


@transaction.atomic
def ingest(payload, key):
    version = clean_int(require_value(payload, "version"), "version", required=True)
    if version != SUPPORTED_VERSION:
        raise PayloadValidationError(
            f"Unsupported season-breaks version {version}; this server accepts {SUPPORTED_VERSION}.",
            field="version",
        )
    source_system = clean_string(require_value(payload, "source_system"), "source_system", 80, required=True)
    parse_payload_datetime(require_value(payload, "generated_at"), "generated_at")
    snapshot, published_at = clean_snapshot(require_mapping(payload, "snapshot"))

    season = clean_string(payload.get("season"), "season", 20)
    if not season and published_at:
        season = season_name_for_date(published_at.date())
    if not SEASON_PATTERN.match(season or ""):
        raise PayloadValidationError("season must look like 2026/2027.", field="season")

    start = idempotency.begin(
        SeasonBreaksImportEvent, RESULT_FIELD, key, summary(payload), payload_hash(payload),
        extra=_extra(payload),
    )
    source_season_id = snapshot["season"]["id"]
    current = SeasonBreakSnapshot.objects.filter(
        source_system=source_system, source_season_id=source_season_id
    ).first()
    if start.replayed and current is not None and current.idempotency_key == key:
        return IngestResult(SeasonBreaksImportEvent.STATUS_REPLAYED, current, start.event)

    record, created = SeasonBreakSnapshot.objects.update_or_create(
        source_system=source_system,
        source_season_id=source_season_id,
        defaults={
            "name": snapshot["season"]["name"],
            "slug": snapshot["season"]["slug"],
            "league_name": snapshot["season"]["league"],
            "league_slug": snapshot["season"]["league_slug"],
            "season": season,
            "published_at": published_at,
            "snapshot": snapshot,
            "idempotency_key": key,
        },
    )
    idempotency.finish(start.event, RESULT_FIELD, record)
    return IngestResult(
        SeasonBreaksImportEvent.STATUS_IMPORTED if created else "updated", record, start.event
    )


def record_failure(payload, key, message):
    payload = payload if isinstance(payload, dict) else {}
    return idempotency.record_failure(
        SeasonBreaksImportEvent, RESULT_FIELD, key, summary(payload), message, extra=_extra(payload)
    )


def serialize(result):
    record = result.obj
    return {
        "id": record.pk,
        "source_id": f"season:{record.source_season_id}",
        "season": record.season,
        "league": record.league_slug,
        "counts": {
            "regions": len(record.regions),
            "teams": sum(len(region["ranking"]) for region in record.regions),
        },
    }
