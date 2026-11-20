"""Bearer-token authentication for machine clients.

Clients and their tokens are configured in ``settings.API_CLIENTS`` from
environment variables; see docs/tabbycat-api.md for rotation.
"""

from dataclasses import dataclass
import hmac

from django.conf import settings

from .errors import ApiError


@dataclass(frozen=True)
class ApiClient:
    name: str
    scopes: frozenset
    source_system: str


def configured_clients():
    clients = getattr(settings, "API_CLIENTS", {}) or {}
    return {
        name: config
        for name, config in clients.items()
        if any(token for token in config.get("tokens") or [])
    }


def authenticate(request):
    """Return the ApiClient for the request's bearer token or raise ApiError."""
    clients = configured_clients()
    if not clients:
        raise ApiError(
            "No API client is configured on this server.",
            code="not_configured",
            status=503,
        )

    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise ApiError(
            "Missing bearer token.",
            code="unauthorized",
            status=401,
            headers={"WWW-Authenticate": "Bearer"},
        )

    matched = None
    presented = token.encode("utf-8")
    # Compare against every token (no early exit) so timing does not reveal
    # which client or how many tokens exist.
    for name, config in clients.items():
        for candidate in config.get("tokens") or []:
            if hmac.compare_digest(presented, str(candidate).encode("utf-8")):
                matched = name
    if matched is None:
        raise ApiError(
            "Invalid bearer token.",
            code="unauthorized",
            status=401,
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )

    config = clients[matched]
    return ApiClient(
        name=matched,
        scopes=frozenset(config.get("scopes") or ()),
        source_system=str(config.get("source_system") or ""),
    )
