from urllib.parse import urlencode

from django.shortcuts import redirect
from django.urls import Resolver404, resolve, reverse


TWO_FACTOR_SESSION_KEY = "two_factor_verified_user_id"


class TwoFactorRequiredMiddleware:
    exempt_url_names = {
        "healthcheck",
        "login",
        "logout",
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
