from urllib.parse import urlencode

from django.conf import settings
from django.shortcuts import redirect
from django.urls import Resolver404, resolve, reverse
from django.utils import translation
from django.utils.cache import patch_vary_headers


TWO_FACTOR_SESSION_KEY = "two_factor_verified_user_id"

PRIVILEGED_PERMISSIONS = (
    "registry.manage_accreditation",
    "registry.decide_accreditationproposal",
)


def user_requires_two_factor(user):
    """Accounts that can change accreditation data must use 2FA."""
    if not getattr(settings, "REQUIRE_2FA_FOR_STAFF", False):
        return False
    if not user or not user.is_authenticated:
        return False
    return (
        user.is_superuser
        or user.is_staff
        or any(user.has_perm(permission) for permission in PRIVILEGED_PERMISSIONS)
    )


class TwoFactorRequiredMiddleware:
    exempt_url_names = {
        "healthcheck",
        "javascript_catalog",
        "login",
        "logout",
        "set_language",
        "two_factor_verify",
    }
    # Pages a staff account without 2FA may still open: the setup itself.
    setup_url_names = {
        "account_settings",
        "two_factor_setup",
        "account_email_change_confirm",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if self._requires_verification(request):
            verify_url = reverse("two_factor_verify")
            next_url = request.get_full_path()
            return redirect(f"{verify_url}?{urlencode({'next': next_url})}")
        if self._requires_setup(request):
            return redirect(f"{reverse('two_factor_setup')}#two-factor")
        return self.get_response(request)

    def _requires_setup(self, request):
        user = getattr(request, "user", None)
        if not user_requires_two_factor(user):
            return False
        config = getattr(user, "two_factor_config", None)
        if config and config.enabled:
            return False
        name = self._url_name(request)
        if request.path_info.startswith("/api/"):
            return False
        return name not in self.exempt_url_names | self.setup_url_names

    def _requires_verification(self, request):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False

        if self._is_exempt(request):
            return False

        config = getattr(user, "two_factor_config", None)
        if not config or not config.enabled:
            return False

        return request.session.get(TWO_FACTOR_SESSION_KEY) != user.pk

    def _url_name(self, request):
        try:
            return resolve(request.path_info).url_name
        except Resolver404:
            return None

    def _is_exempt(self, request):
        return self._url_name(request) in self.exempt_url_names


class LanguageCookieMiddleware:
    """Activate the language chosen in the topbar switcher.

    Unlike django.middleware.locale.LocaleMiddleware, this ignores the browser's
    Accept-Language header: Slovak stays the default until the user explicitly
    switches to another language, which is remembered in a cookie.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self.supported = {code for code, _name in settings.LANGUAGES}

    def __call__(self, request):
        language = request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME)
        if language not in self.supported:
            language = settings.LANGUAGE_CODE
        translation.activate(language)
        request.LANGUAGE_CODE = language
        response = self.get_response(request)
        response.headers.setdefault("Content-Language", language)
        patch_vary_headers(response, ("Cookie",))
        return response
