"""Payload sanitizing and field validation shared by API ingest modules.

Sanitized payloads are what the import log stores and what idempotency hashes
are computed from. Personal network data, URLs and secrets never reach the
database.
"""

from datetime import timezone as datetime_timezone
import hashlib
import json

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .errors import PayloadValidationError


SENSITIVE_KEY_PARTS = ("url", "ip_address", "remote_addr", "admin_user")
SENSITIVE_EXACT_KEYS = {"ip", "request_ip", "private_url", "private_urls"}
SENSITIVE_SECRET_PARTS = (
    "authorization",
    "cookie",
    "csrf",
    "password",
    "secret",
    "session",
    "token",
)
ROOT_PAYLOAD_FIELDS = {
    "source_system",
    "feedback_id",
    "idempotency_key",
    "version",
    "created_at",
    "updated_at",
    "confirmed_at",
    "confirmed",
    "ignored",
    "score",
    "tournament",
    "round",
    "debate",
    "target",
    "source",
    "answers",
}
ACTIVITY_ROOT_PAYLOAD_FIELDS = {
    "source_system",
    "idempotency_key",
    "version",
    "season",
    "tournament",
    "break_tournament",
    "adjudicators",
}
SECTION_PAYLOAD_FIELDS = {
    "tournament": {
        "id",
        "slug",
        "name",
        "short_name",
        "season",
        "league",
        "league_slug",
        "format",
        "league_format",
    },
    "round": {"seq", "name", "abbreviation"},
    "debate": {"id"},
    "target": {
        "judge_profile_id",
        "local_adjudicator_id",
        "name",
        "email",
        "role",
    },
    "source": {
        "type",
        "judge_profile_id",
        "external_id",
        "email",
        "local_id",
        "display_name",
        "name",
    },
    "answer": {
        "question_reference",
        "question_text",
        "answer_type",
        "raw_value",
        "value",
    },
    "season": {"id", "slug", "name", "league", "league_slug"},
    "break_tournament": {
        "id",
        "counts_for_break",
        "frozen_at",
        "region",
        "region_name",
        "region_slug",
    },
    "adjudicator_stat": {
        "judge_profile_id",
        "local_adjudicator_id",
        "name",
        "email",
        "chair_count",
        "panellist_count",
        "unknown_count",
        "fsdl_count",
        "trainee_count",
        "attendance_count",
        "total_count",
    },
}


def sanitize_value(value):
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            key_text = str(key)
            lowered = key_text.lower()
            if lowered in SENSITIVE_EXACT_KEYS or any(
                part in lowered
                for part in (*SENSITIVE_KEY_PARTS, *SENSITIVE_SECRET_PARTS)
            ):
                continue
            cleaned[key_text] = sanitize_value(item)
        return cleaned
    if isinstance(value, list):
        return [sanitize_value(item) for item in value]
    if isinstance(value, str) and (
        value.startswith("http://") or value.startswith("https://")
    ):
        return "[redacted-url]"
    return value


def sanitize_section(data, allowed_fields):
    if not isinstance(data, dict):
        return {}
    return {
        field: sanitize_value(data[field])
        for field in allowed_fields
        if field in data
    }


def sanitize_payload(value):
    if not isinstance(value, dict):
        return {}
    sanitized = {
        field: sanitize_value(value[field])
        for field in ROOT_PAYLOAD_FIELDS
        if field in value
    }
    for section in ("tournament", "round", "debate", "target", "source"):
        if section in sanitized:
            sanitized[section] = sanitize_section(
                value.get(section), SECTION_PAYLOAD_FIELDS[section]
            )
    if "answers" in value and isinstance(value["answers"], list):
        sanitized["answers"] = [
            sanitize_section(answer, SECTION_PAYLOAD_FIELDS["answer"])
            for answer in value["answers"]
            if isinstance(answer, dict)
        ]
    return sanitized


def sanitize_activity_stats_payload(value):
    if not isinstance(value, dict):
        return {}
    sanitized = {
        field: sanitize_value(value[field])
        for field in ACTIVITY_ROOT_PAYLOAD_FIELDS
        if field in value
    }
    for section in ("season", "tournament", "break_tournament"):
        if section in sanitized:
            sanitized[section] = sanitize_section(
                value.get(section), SECTION_PAYLOAD_FIELDS[section]
            )
    if "adjudicators" in value and isinstance(value["adjudicators"], list):
        sanitized["adjudicators"] = [
            sanitize_section(row, SECTION_PAYLOAD_FIELDS["adjudicator_stat"])
            for row in value["adjudicators"]
            if isinstance(row, dict)
        ]
    return sanitized


def payload_hash(payload):
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def clean_string(value, field, max_length, required=False):
    if value in ("", None):
        if required:
            raise PayloadValidationError(f"Missing required field: {field}", field=field)
        return ""
    text = str(value).strip()
    if not text and required:
        raise PayloadValidationError(f"Missing required field: {field}", field=field)
    if len(text) > max_length:
        raise PayloadValidationError(
            f"Field is too long (max {max_length} characters): {field}", field=field
        )
    return text


def clean_int(value, field, required=False, positive=False):
    if value in ("", None):
        if required:
            raise PayloadValidationError(f"Missing required field: {field}", field=field)
        return None
    if isinstance(value, bool):
        raise PayloadValidationError(f"Invalid integer: {field}", field=field)
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise PayloadValidationError(f"Invalid integer: {field}", field=field) from exc
    if positive and parsed < 0:
        raise PayloadValidationError(f"Integer must not be negative: {field}", field=field)
    return parsed


def parse_payload_datetime(value, field="datetime"):
    if not value:
        return None
    try:
        parsed = parse_datetime(str(value))
    except ValueError:
        parsed = None
    if parsed is None:
        raise PayloadValidationError(f"Invalid ISO 8601 datetime: {field}", field=field)
    if timezone.is_naive(parsed):
        return timezone.make_aware(parsed, datetime_timezone.utc)
    return parsed


def require_mapping(payload, key, prefix=""):
    value = payload.get(key)
    if not isinstance(value, dict):
        field = f"{prefix}{key}"
        raise PayloadValidationError(f"Missing or invalid object: {field}", field=field)
    return value


def require_value(payload, key, prefix=""):
    value = payload.get(key)
    if value in ("", None):
        field = f"{prefix}{key}"
        raise PayloadValidationError(f"Missing required field: {field}", field=field)
    return value


def require_list(payload, key):
    value = payload.get(key)
    if not isinstance(value, list):
        raise PayloadValidationError(f"Missing or invalid list: {key}", field=key)
    return value
