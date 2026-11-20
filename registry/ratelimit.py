"""Small fixed-window rate limiter for sign-in and account endpoints.

Counters live in the default cache. Production uses the database cache
(see CACHES in settings) so every gunicorn worker and dyno shares them.
"""

from dataclasses import dataclass
import hashlib

from django.conf import settings
from django.core.cache import cache


@dataclass(frozen=True)
class Limit:
    scope: str
    max_hits: int
    window_seconds: int


LOGIN_PER_IP = Limit("login-ip", 30, 15 * 60)
LOGIN_PER_USERNAME = Limit("login-user", 10, 15 * 60)
PASSWORD_RESET_PER_IP = Limit("reset-ip", 10, 60 * 60)
PASSWORD_RESET_PER_EMAIL = Limit("reset-email", 3, 60 * 60)
REGISTRATION_PER_IP = Limit("register-ip", 10, 60 * 60)
REGISTRATION_PER_EMAIL = Limit("register-email", 3, 60 * 60)


def client_ip(request):
    """The client address, honouring X-Forwarded-For only behind a trusted proxy.

    Heroku's router (and the reverse proxies in docs/deployment.md) append
    the connecting client as the last X-Forwarded-For entry, so that entry
    is the one the client cannot forge.
    """
    if getattr(settings, "SECURE_PROXY_SSL_HEADER", None):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        parts = [part.strip() for part in forwarded.split(",") if part.strip()]
        if parts:
            return parts[-1]
    return request.META.get("REMOTE_ADDR", "")


def _cache_key(limit, identifier):
    digest = hashlib.sha256(str(identifier).casefold().encode("utf-8")).hexdigest()
    return f"ratelimit:{limit.scope}:{digest}"


def hit(limit, identifier):
    """Count one attempt; return True while the caller is within the limit."""
    if not identifier:
        return True
    key = _cache_key(limit, identifier)
    cache.add(key, 0, timeout=limit.window_seconds)
    try:
        count = cache.incr(key)
    except ValueError:  # expired between add() and incr()
        cache.set(key, 1, timeout=limit.window_seconds)
        count = 1
    return count <= limit.max_hits


def is_limited(limit, identifier):
    """True when the limit is already exhausted, without counting a hit."""
    if not identifier:
        return False
    return (cache.get(_cache_key(limit, identifier)) or 0) >= limit.max_hits


def reset(limit, identifier):
    cache.delete(_cache_key(limit, identifier))
