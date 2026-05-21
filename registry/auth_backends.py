from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

from .models import VerifiedEmailIdentity
from .services import normalize_email


class VerifiedEmailOrUsernameBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        login_value = username or kwargs.get(get_user_model().USERNAME_FIELD)
        if login_value and password:
            identity = (
                VerifiedEmailIdentity.objects.select_related("user")
                .filter(normalized_email=normalize_email(login_value))
                .first()
            )
            if identity:
                user = identity.user
                if user.check_password(password) and self.user_can_authenticate(user):
                    return user
                return None
        return super().authenticate(
            request,
            username=username,
            password=password,
            **kwargs,
        )
