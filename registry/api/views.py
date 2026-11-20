"""HTTP layer of the machine API.

Every write endpoint shares one request pipeline (``ingest_view``):

    method → bearer token → scope → content type → size → JSON object
    → Idempotency-Key → source_system bound to the client → ingest

Errors leave as the JSON envelope from ``errors.py``. Validation failures are
also written to the endpoint's import log; unexpected exceptions are logged
with a traceback and answered with 500 so the client retries.
"""

from dataclasses import dataclass
import json
import logging
from typing import Callable

from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import RequestDataTooBig
from django.db import DataError, IntegrityError, OperationalError
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from .auth import authenticate
from .errors import ApiError, PayloadValidationError
from .ingest import activity, feedback


logger = logging.getLogger("registry.api")

MAX_IDEMPOTENCY_KEY_LENGTH = 255


@dataclass(frozen=True)
class Endpoint:
    name: str
    scope: str
    ingest: Callable
    record_failure: Callable
    serialize: Callable


FEEDBACK = Endpoint(
    name="feedback",
    scope="feedback:write",
    ingest=feedback.ingest,
    record_failure=feedback.record_failure,
    serialize=feedback.serialize,
)
ACTIVITY = Endpoint(
    name="activity",
    scope="activity:write",
    ingest=activity.ingest,
    record_failure=activity.record_failure,
    serialize=activity.serialize,
)


def _parse_json_object(request):
    content_type = request.content_type or ""
    if content_type and content_type != "application/json":
        raise ApiError(
            "Content-Type must be application/json.",
            code="unsupported_media_type",
            status=415,
        )
    try:
        body = request.body
    except RequestDataTooBig as exc:
        raise ApiError(
            "Request body is too large.", code="payload_too_large", status=413
        ) from exc
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApiError("Request body is not valid JSON.", code="invalid_json") from exc
    if not isinstance(payload, dict):
        raise ApiError("Request body must be a JSON object.", code="invalid_json")
    return payload


def _idempotency_key(request, payload):
    key = request.headers.get("Idempotency-Key", "").strip()
    if not key:
        raise PayloadValidationError(
            "Missing Idempotency-Key header.", field="Idempotency-Key"
        )
    if len(key) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise PayloadValidationError(
            f"Idempotency-Key is longer than {MAX_IDEMPOTENCY_KEY_LENGTH} characters.",
            field="Idempotency-Key",
        )
    body_key = payload.get("idempotency_key")
    if body_key not in (None, "") and str(body_key).strip() != key:
        raise PayloadValidationError(
            "idempotency_key in the body does not match the Idempotency-Key header.",
            field="idempotency_key",
        )
    return key


def _check_source_system(client, payload):
    source_system = str(payload.get("source_system") or "").strip()
    if not source_system:
        raise PayloadValidationError(
            "Missing required field: source_system", field="source_system"
        )
    if client.source_system and source_system != client.source_system:
        raise ApiError(
            f"This token may only send data for source_system '{client.source_system}'.",
            code="forbidden_source",
            status=403,
            field="source_system",
        )


def _log(endpoint, client, key, status, code=""):
    logger.info(
        "api.request endpoint=%s client=%s key=%s status=%s code=%s",
        endpoint.name,
        getattr(client, "name", "-"),
        key or "-",
        status,
        code or "-",
    )


def ingest_view(endpoint):
    def view(request):
        client = None
        key = ""
        payload = None
        try:
            if request.method != "POST":
                raise ApiError(
                    "Only POST is allowed.",
                    code="method_not_allowed",
                    status=405,
                    headers={"Allow": "POST"},
                )
            client = authenticate(request)
            if endpoint.scope not in client.scopes:
                raise ApiError(
                    f"This token lacks the '{endpoint.scope}' scope.",
                    code="forbidden_scope",
                    status=403,
                )
            key = request.headers.get("Idempotency-Key", "").strip()
            payload = _parse_json_object(request)
            key = _idempotency_key(request, payload)
            _check_source_system(client, payload)
            result = endpoint.ingest(payload, key)
        except ApiError as exc:
            if exc.status == 400 and client is not None and key:
                endpoint.record_failure(payload or {}, key, exc.message)
            if exc.status == 401:
                logger.warning(
                    "api.unauthorized endpoint=%s code=%s", endpoint.name, exc.code
                )
            _log(endpoint, client, key, exc.status, exc.code)
            return exc.response()
        except DataError:
            endpoint.record_failure(payload or {}, key, "Value rejected by the database.")
            error = PayloadValidationError("A value does not fit the database field.")
            _log(endpoint, client, key, error.status, error.code)
            return error.response()
        except (IntegrityError, OperationalError):
            # Lost a race with a concurrent write for the same record; safe to retry.
            logger.warning("api.retryable_conflict endpoint=%s key=%s", endpoint.name, key, exc_info=True)
            error = ApiError(
                "Concurrent write; retry the same request.",
                code="retry",
                status=503,
                headers={"Retry-After": "2"},
            )
            _log(endpoint, client, key, error.status, error.code)
            return error.response()
        except Exception:
            logger.exception("api.internal_error endpoint=%s key=%s", endpoint.name, key)
            try:
                endpoint.record_failure(payload or {}, key, "Internal server error.")
            except Exception:  # pragma: no cover - never mask the original error
                logger.exception("api.record_failure_failed key=%s", key)
            _log(endpoint, client, key, 500, "internal_error")
            return ApiError(
                "Internal server error.", code="internal_error", status=500
            ).response()

        http_status = 200 if result.status == "replayed" else 201
        _log(endpoint, client, key, http_status, result.status)
        return JsonResponse(
            {
                "status": result.status,
                "idempotency_key": key,
                **endpoint.serialize(result),
            },
            status=http_status,
        )

    view.__name__ = f"api_{endpoint.name}"
    return login_not_required(csrf_exempt(view))


feedback_api = ingest_view(FEEDBACK)
activity_api = ingest_view(ACTIVITY)
