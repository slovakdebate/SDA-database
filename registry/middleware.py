from urllib.parse import urlencode

from django.conf import settings
from django.shortcuts import redirect
from django.urls import Resolver404, resolve, reverse
from django.utils import translation
from django.utils.cache import patch_vary_headers


TWO_FACTOR_SESSION_KEY = "two_factor_verified_user_id"


class TwoFactorRequiredMiddleware:
    exempt_url_names = {
        "healthcheck",
        "javascript_catalog",
        "login",
        "logout",
        "set_language",
        "tabbycat_feedback_api",
        "two_factor_verify",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if self._requires_verification(request):
            verify_url = reverse("two_factor_verify")
            next_url = request.get_full_path()
            return redirect(f"{verify_url}?{urlencode({'next': next_url})}")
        return self.get_response(request)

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

    def _is_exempt(self, request):
        try:
            match = resolve(request.path_info)
        except Resolver404:
            return False
        return match.url_name in self.exempt_url_names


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
