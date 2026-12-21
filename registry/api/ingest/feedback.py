"""POST /api/v1/feedback/ — one Tabbycat feedback record per request."""

from django.conf import settings
from django.db import transaction
from django.db.models import Q

from ...models import Feedback, ImportEvent, Tournament
from ...tournament_catalog import suggest_assignment
from ...services import (
    build_assessment_metadata,
    normalize_assessment_value,
    record_feedback_activity,
    replace_answers,
)
from .. import idempotency
from ..errors import PayloadValidationError
from ..identity import resolve_source_judge, resolve_target_judge
from ..payload import (
    clean_int,
    clean_string,
    parse_payload_datetime,
    payload_hash,
    require_list,
    require_mapping,
    require_value,
    sanitize_payload,
)
from . import IngestResult


RESULT_FIELD = "feedback"


def extract_adjudicator_assessment(answers):
    """The posudok result, read only from the configured assessment question."""
    references = {
        str(reference).casefold()
        for reference in getattr(settings, "ASSESSMENT_QUESTION_REFERENCES", ())
    }
    for answer in answers:
        if not isinstance(answer, dict):
            continue
        reference = str(answer.get("question_reference") or "").strip().casefold()
        if reference not in references:
            continue
        for key in ("value", "raw_value"):
            normalized = normalize_assessment_value(answer.get(key))
            if normalized:
                return normalized
    return ""


def upsert_tournament(payload, source_system, source_created_at):
    data = require_mapping(payload, "tournament")
    tabbycat_id = clean_int(data.get("id"), "tournament.id", required=True)
    source_season = clean_string(data.get("season"), "tournament.season", 20)
    defaults = {
        "slug": clean_string(data.get("slug") or tabbycat_id, "tournament.slug", 120),
        "name": clean_string(
            data.get("name") or "Turnaj bez názvu", "tournament.name", 255
        ),
        "short_name": clean_string(data.get("short_name"), "tournament.short_name", 80),
        "league_format": clean_string(
            data.get("league") or data.get("format") or data.get("league_format") or "",
            "tournament.league",
            120,
        ),
    }
    if source_season:
        defaults["source_season"] = source_season
    tournament, created = Tournament.objects.update_or_create(
        source_system=source_system,
        tabbycat_id=tabbycat_id,
        defaults=defaults,
    )
    suggest_assignment(
        tournament,
        season_name=source_season,
        held_on=source_created_at.date() if source_created_at else None,
        created=created,
    )
    return tournament


def clean_source_type(source):
    source_type = clean_string(
        source.get("type") or Feedback.SOURCE_UNKNOWN, "source.type", 40
    )
    allowed = {value for value, _label in Feedback._meta.get_field("source_type").choices}
    if source_type not in allowed:
        raise PayloadValidationError(
            f"Invalid source.type; expected one of: {', '.join(sorted(allowed))}",
            field="source.type",
        )
    return source_type


def build_feedback_values(payload, key, digest, judge, source_judge, tournament, source_type, created_at):
    round_data = payload.get("round") or {}
    debate_data = payload.get("debate") or {}
    source_data = payload.get("source") or {}
    target_data = require_mapping(payload, "target")
    ignored = bool(payload.get("ignored", False))
    assessment = (
        extract_adjudicator_assessment(payload["answers"])
        if source_type == Feedback.SOURCE_ADJUDICATOR
        else ""
    )
    assessment_metadata = build_assessment_metadata(
        judge, source_judge, source_type, assessment, created_at, ignored
    )
    return {
        "idempotency_key": key,
        "payload_version": clean_int(payload.get("version") or 1, "version", positive=True),
        "judge_profile": judge,
        "source_judge_profile": source_judge,
        "tournament": tournament,
        "round_seq": clean_int(round_data.get("seq"), "round.seq", positive=True),
        "round_name": clean_string(round_data.get("name"), "round.name", 120),
        "round_abbreviation": clean_string(
            round_data.get("abbreviation"), "round.abbreviation", 40
        ),
        "debate_id": clean_int(debate_data.get("id"), "debate.id"),
        "source_type": source_type,
        "source_local_id": clean_string(source_data.get("local_id"), "source.local_id", 128),
        "source_display_name": clean_string(
            source_data.get("display_name"), "source.display_name", 255
        ),
        "target_judge_role": clean_string(target_data.get("role"), "target.role", 80),
        "adjudicator_assessment": assessment,
        **assessment_metadata,
        "confirmed": bool(payload.get("confirmed", False)),
        "ignored": ignored,
        "confirmed_at": parse_payload_datetime(payload.get("confirmed_at"), "confirmed_at"),
        "source_created_at": created_at,
        "source_updated_at": parse_payload_datetime(payload.get("updated_at"), "updated_at"),
        "raw_payload_hash": digest,
    }


def event_extra(payload):
    return {
        "source_system": str(payload.get("source_system") or "")[:80],
        "source_feedback_id": str(payload.get("feedback_id") or "")[:128],
    }


@transaction.atomic
def ingest(payload, key):
    sanitized = sanitize_payload(payload)
    digest = payload_hash(sanitized)
    source_system = clean_string(
        require_value(payload, "source_system"), "source_system", 80, required=True
    )
    source_feedback_id = clean_string(
        require_value(payload, "feedback_id"), "feedback_id", 128, required=True
    )
    require_list(payload, "answers")
    created_at = parse_payload_datetime(payload.get("created_at"), "created_at")

    start = idempotency.begin(
        ImportEvent, RESULT_FIELD, key, sanitized, digest, extra=event_extra(payload)
    )
    if start.replayed:
        return IngestResult(ImportEvent.STATUS_REPLAYED, start.event.feedback, start.event)

    source_data = payload.get("source") or {}
    if not isinstance(source_data, dict):
        raise PayloadValidationError("Invalid object: source", field="source")
    source_type = clean_source_type(source_data)
    judge = resolve_target_judge(require_mapping(payload, "target"), source_system)
    source_judge = resolve_source_judge(source_data, source_system, source_type)
    tournament = upsert_tournament(payload, source_system, created_at)

    values = build_feedback_values(
        payload, key, digest, judge, source_judge, tournament, source_type, created_at
    )
    feedback = (
        Feedback.objects.select_for_update()
        .filter(
            Q(idempotency_key=key)
            | Q(source_system=source_system, source_feedback_id=source_feedback_id)
        )
        .first()
    )
    status = ImportEvent.STATUS_IMPORTED
    if feedback is None:
        feedback = Feedback.objects.create(
            source_system=source_system,
            source_feedback_id=source_feedback_id,
            **values,
        )
    else:
        status = "updated"
        for field, value in values.items():
            setattr(feedback, field, value)
        feedback.source_system = source_system
        feedback.source_feedback_id = source_feedback_id
        feedback.save()

    replace_answers(feedback, payload["answers"])
    record_feedback_activity(feedback)
    idempotency.finish(start.event, RESULT_FIELD, feedback)
    return IngestResult(status, feedback, start.event)


def record_failure(payload, key, message):
    return idempotency.record_failure(
        ImportEvent,
        RESULT_FIELD,
        key,
        sanitize_payload(payload),
        message,
        extra=event_extra(payload if isinstance(payload, dict) else {}),
    )


def serialize(result):
    return {
        "id": result.obj.pk,
        "source_id": result.obj.source_feedback_id,
        "judge_public_id": str(result.obj.judge_profile.public_id),
    }
