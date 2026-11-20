"""Idempotency for API imports, shared by every ingest endpoint.

Each endpoint has an event model (``ImportEvent``, ``JudgeActivityImportEvent``)
with a unique ``idempotency_key``, a ``payload_hash`` and a nullable foreign key
to what the import produced (the *result field*). The rules:

* Same key + same payload after a successful import → replay (HTTP 200),
  nothing is written again.
* Same key + different payload after a successful import → 409 conflict.
* A key whose previous attempt failed (or never finished) is simply retried;
  a failure never locks a key.
* Recording a failure never touches an event that already imported.
* Two concurrent first requests with the same key serialize on the unique
  index: the second waits, then sees the first one's result and replays.
"""

from dataclasses import dataclass
import logging

from django.db import IntegrityError, transaction

from .errors import PayloadConflictError
from .payload import payload_hash


logger = logging.getLogger("registry.api")


@dataclass
class IdempotentStart:
    event: object
    replayed: bool


def begin(model, result_field, key, sanitized, digest, extra=None):
    """Claim ``key`` for this request. Must run inside ``transaction.atomic``."""
    extra = extra or {}
    try:
        with transaction.atomic():
            model.objects.create(
                idempotency_key=key,
                status=model.STATUS_RECEIVED,
                received_payload=sanitized,
                payload_hash=digest,
                error_message="",
                **extra,
            )
    except IntegrityError:
        pass  # the key exists; handled below with the row locked

    event = model.objects.select_for_update().get(idempotency_key=key)
    if getattr(event, f"{result_field}_id") is not None:
        if event.payload_hash != digest:
            raise PayloadConflictError(
                "Idempotency-Key was already used with a different payload."
            )
        event.status = model.STATUS_REPLAYED
        event.error_message = ""
        event.save(update_fields=["status", "error_message", "updated_at"])
        return IdempotentStart(event=event, replayed=True)

    # New, previously failed, or interrupted attempt: (re)start it.
    event.status = model.STATUS_RECEIVED
    event.received_payload = sanitized
    event.payload_hash = digest
    event.error_message = ""
    for field, value in extra.items():
        setattr(event, field, value)
    event.save()
    return IdempotentStart(event=event, replayed=False)


def finish(event, result_field, result):
    setattr(event, result_field, result)
    event.status = event.STATUS_IMPORTED
    event.error_message = ""
    event.save(update_fields=["status", result_field, "error_message", "updated_at"])
    return event


def record_failure(model, result_field, key, sanitized, message, extra=None):
    """Log a failed attempt without disturbing a successful import."""
    if not key or len(key) > 255:
        return None
    extra = extra or {}
    with transaction.atomic():
        event = model.objects.select_for_update().filter(idempotency_key=key).first()
        if event is not None and getattr(event, f"{result_field}_id") is not None:
            logger.warning(
                "api.failure_after_success key=%s message=%s", key, message
            )
            return event
        if event is None:
            event = model(idempotency_key=key)
        event.status = model.STATUS_FAILED
        event.received_payload = sanitized
        event.payload_hash = payload_hash(sanitized)
        event.error_message = str(message)[:2000]
        for field, value in extra.items():
            setattr(event, field, value)
        event.save()
        return event
