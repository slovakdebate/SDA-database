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
from typing import Callable, Optional
import zlib

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.db import DataError, IntegrityError, OperationalError
from django.http import JsonResponse
from django.template.loader import render_to_string
from django.utils import translation
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from ..self_profile import judge_profile_context
from .auth import authenticate
from .errors import ApiError, PayloadValidationError
from .identity import judge_for_emails
from .ingest import activity, feedback, results, season_breaks


logger = logging.getLogger("registry.api")

MAX_IDEMPOTENCY_KEY_LENGTH = 255


@dataclass(frozen=True)
class Endpoint:
    name: str
    scope: str
    ingest: Callable
    record_failure: Callable
    serialize: Callable
    # Request body limit in bytes; None means DATA_UPLOAD_MAX_MEMORY_SIZE.
    max_body_bytes: Optional[int] = None
    allow_gzip: bool = False


@dataclass(frozen=True)
class ReadEndpoint:
    name: str
    scope: str
    max_body_bytes: Optional[int] = None
    allow_gzip: bool = False


JUDGE_PROFILE = ReadEndpoint(name="judge-profile", scope="profile:read", max_body_bytes=16 * 1024)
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
RESULTS = Endpoint(
    name="results",
    scope="results:write",
    ingest=results.ingest,
    record_failure=results.record_failure,
    serialize=results.serialize,
    max_body_bytes=10 * 1024 * 1024,
    allow_gzip=True,
)
SEASON_BREAKS = Endpoint(
    name="season-breaks",
    scope="results:write",
    ingest=season_breaks.ingest,
    record_failure=season_breaks.record_failure,
    serialize=season_breaks.serialize,
    max_body_bytes=5 * 1024 * 1024,
    allow_gzip=True,
)
# A gzip body may expand to at most this much JSON.
MAX_DECOMPRESSED_BYTES = 50 * 1024 * 1024


def _too_large():
    return ApiError("Request body is too large.", code="payload_too_large", status=413)


def _read_body(request, endpoint):
    limit = endpoint.max_body_bytes or settings.DATA_UPLOAD_MAX_MEMORY_SIZE
    try:
        declared = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        declared = 0
    if declared > limit:
        raise _too_large()
    body = request.read(limit + 1)
    if len(body) > limit:
        raise _too_large()

    encoding = request.headers.get("Content-Encoding", "").strip().lower()
    if encoding in ("", "identity"):
        return body
    if encoding != "gzip" or not endpoint.allow_gzip:
        raise ApiError(
            "Unsupported Content-Encoding.", code="unsupported_media_type", status=415
        )
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        data = decompressor.decompress(body, MAX_DECOMPRESSED_BYTES + 1)
    except zlib.error as exc:
        raise ApiError("Body is not valid gzip.", code="invalid_json") from exc
    if len(data) > MAX_DECOMPRESSED_BYTES or decompressor.unconsumed_tail:
        raise _too_large()
    return data


def _parse_json_object(request, endpoint):
    content_type = request.content_type or ""
    if content_type and content_type != "application/json":
        raise ApiError(
            "Content-Type must be application/json.",
            code="unsupported_media_type",
            status=415,
        )
    body = _read_body(request, endpoint)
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
            payload = _parse_json_object(request, endpoint)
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
results_api = ingest_view(RESULTS)
season_breaks_api = ingest_view(SEASON_BREAKS)


def _judge_profile_html(request):
    if request.method != "POST":
        raise ApiError(
            "Only POST is allowed.", code="method_not_allowed", status=405, headers={"Allow": "POST"}
        )
    client = authenticate(request)
    if JUDGE_PROFILE.scope not in client.scopes:
        raise ApiError(
            f"This token lacks the '{JUDGE_PROFILE.scope}' scope.", code="forbidden_scope", status=403
        )
    payload = _parse_json_object(request, JUDGE_PROFILE)
    emails = payload.get("emails")
    if not isinstance(emails, list) or not emails or not all(isinstance(e, str) for e in emails):
        raise PayloadValidationError("Expected a list of emails.", field="emails")
    judge = judge_for_emails(emails)
    if judge is None:
        raise ApiError("No single judge has these emails.", code="judge_not_found", status=404)
    language = payload.get("language")
    with translation.override(language if language in dict(settings.LANGUAGES) else settings.LANGUAGE_CODE):
        return render_to_string(
            "registration/judge_profile_body.html",
            judge_profile_context(request, judge, preload_posudky=payload.get("preload_posudky") is True),
            request,
        )


@login_not_required
@csrf_exempt
@never_cache
def judge_profile_api(request):
    """Môj profil as HTML, for Compass to show a judge matched by email.

    Page numbers come in the query string, as on Môj profil; emails only in the
    body, so they stay out of access logs.
    """
    try:
        html = _judge_profile_html(request)
    except ApiError as exc:
        _log(JUDGE_PROFILE, None, "", exc.status, exc.code)
        return exc.response()
    _log(JUDGE_PROFILE, None, "", 200)
    return JsonResponse({"html": html})
