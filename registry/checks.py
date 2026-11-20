"""Django system checks for API client configuration."""

from django.conf import settings
from django.core.checks import Error, Warning, register


@register()
def api_clients_check(app_configs, **kwargs):
    messages = []
    clients = getattr(settings, "API_CLIENTS", {}) or {}
    min_length = getattr(settings, "API_MIN_TOKEN_LENGTH", 32)
    all_tokens = []
    for name, config in clients.items():
        tokens = [token for token in config.get("tokens") or [] if token]
        all_tokens.extend(tokens)
        if not tokens:
            messages.append(
                Warning(
                    f"API client '{name}' has no token configured; its requests get HTTP 503.",
                    hint=f"Set API_TOKENS_{name.upper()} to a random token of at least {min_length} characters.",
                    id="registry.W001",
                )
            )
        for token in tokens:
            if len(token) < min_length and not settings.DEBUG:
                messages.append(
                    Error(
                        f"An API token for client '{name}' is shorter than {min_length} characters.",
                        hint="Generate one with: python -c 'import secrets; print(secrets.token_urlsafe(48))'",
                        id="registry.E001",
                    )
                )
    if len(all_tokens) != len(set(all_tokens)):
        messages.append(
            Error(
                "The same API token is configured for more than one client.",
                hint="Each client needs its own token so scopes and logs stay separate.",
                id="registry.E002",
            )
        )
    return messages
