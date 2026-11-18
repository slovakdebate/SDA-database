import hashlib
import re
import secrets
import unicodedata
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from .models import (
    AccountVerificationChallenge,
    JudgeProfile,
    RegistrySiteSettings,
    UserJudgeProfileClaim,
    VerifiedEmailIdentity,
)
from .services import judge_email_keys, normalize_email


REGISTRATION_SUCCESS_MESSAGE = gettext_lazy(
    "Na tento email sme poslali odkaz na dokončenie registrácie."
)

REGISTRATION_EMAIL_NOT_FOUND_MESSAGE = gettext_lazy(
    "Email nie je v záznamoch pre registráciu. V záznamoch sú iba rozhodcovia "
    "a rozhodkyne, ktorí rozhodovali v sezóne 2026/2027 alebo neskôr. "
    "Ak ste nerozhodovali v týchto sezónach a máte záujem o prístup k dátam, "
    "kontaktujte administrátora databázy na tabbycat@sda.sk."
)

REGISTRATION_EMAIL_IN_USE_MESSAGE = gettext_lazy(
    "Tento email už používa existujúci účet. Ak sa neviete prihlásiť, použite "
    "obnovu hesla alebo kontaktujte administrátora databázy na tabbycat@sda.sk."
)

USERNAME_MAX_LENGTH = 150


class ChallengeUnavailableError(Exception):
    pass


def registration_is_enabled():
    return RegistrySiteSettings.load().registration_enabled


def challenge_token_hash(token):
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def challenge_expiration():
    ttl_seconds = getattr(settings, "ACCOUNT_VERIFICATION_TOKEN_TTL_SECONDS", 3600)
    return timezone.now() + timedelta(seconds=ttl_seconds)


def build_verification_challenge(purpose, email, *, user=None, judge_profile=None):
    token = secrets.token_urlsafe(32)
    challenge = AccountVerificationChallenge.objects.create(
        purpose=purpose,
        email=email,
        normalized_email=normalize_email(email),
        token_hash=challenge_token_hash(token),
        expires_at=challenge_expiration(),
        user=user,
        judge_profile=judge_profile,
    )
    return challenge, token


def challenge_for_token(purpose, token, *, lock=False):
    queryset = AccountVerificationChallenge.objects
    if lock:
        queryset = queryset.select_for_update()
    return queryset.filter(
        purpose=purpose,
        token_hash=challenge_token_hash(token),
    ).first()


def unique_claimable_judge_for_email(email):
    key = normalize_email(email)
    if not key:
        return None

    matches = {}
    for profile in JudgeProfile.objects.filter(primary_email__iexact=key):
        matches[profile.pk] = profile
    for profile in JudgeProfile.objects.exclude(additional_emails=[]).only(
        "id",
        "name",
        "primary_email",
        "additional_emails",
    ):
        if key in judge_email_keys(profile):
            matches[profile.pk] = profile

    if len(matches) != 1:
        return None

    profile = next(iter(matches.values()))
    if UserJudgeProfileClaim.objects.filter(judge_profile=profile).exists():
        return None
    return profile


def account_email_is_available(email, *, exclude_user=None):
    key = normalize_email(email)
    if not key:
        return False
    identities = VerifiedEmailIdentity.objects.filter(normalized_email=key)
    users = get_user_model().objects.filter(email__iexact=email)
    if exclude_user:
        identities = identities.exclude(user=exclude_user)
        users = users.exclude(pk=exclude_user.pk)
    return not identities.exists() and not users.exists()


def username_base_for_judge_profile(judge_profile):
    surname = (judge_profile.name or "").strip().split(" ")[-1]
    ascii_surname = (
        unicodedata.normalize("NFKD", surname)
        .encode("ascii", "ignore")
        .decode("ascii")
        .casefold()
    )
    username = re.sub(r"[^a-z0-9_.+-]+", "", ascii_surname)
    return username or "user"


def available_registration_username(judge_profile):
    user_model = get_user_model()
    base = username_base_for_judge_profile(judge_profile)[:USERNAME_MAX_LENGTH]
    if not user_model.objects.filter(username__iexact=base).exists():
        return base

    counter = 2
    while True:
        suffix = str(counter)
        candidate = f"{base[: USERNAME_MAX_LENGTH - len(suffix)]}{suffix}"
        if not user_model.objects.filter(username__iexact=candidate).exists():
            return candidate
        counter += 1


def send_registration_challenge(request, email):
    if not account_email_is_available(email):
        return None
    judge_profile = unique_claimable_judge_for_email(email)
    if judge_profile is None:
        return None
    challenge, token = build_verification_challenge(
        AccountVerificationChallenge.PURPOSE_REGISTRATION,
        email,
        judge_profile=judge_profile,
    )
    link = request.build_absolute_uri(
        reverse("registration_complete", args=[token])
    )
    send_mail(
        gettext("Dokončenie registrácie do Databázy Rozhodcov"),
        gettext(
            "Registráciu dokončíš otvorením tohto odkazu:\n\n"
            "%(link)s\n\n"
            "Odkaz platí obmedzený čas. Ak registrácia nebola vyžiadaná, email ignoruj."
        )
        % {"link": link},
        settings.DEFAULT_FROM_EMAIL,
        [email],
    )
    return challenge


def send_email_change_challenge(request, user, email):
    if not account_email_is_available(email, exclude_user=user):
        return None
    challenge, token = build_verification_challenge(
        AccountVerificationChallenge.PURPOSE_EMAIL_CHANGE,
        email,
        user=user,
    )
    link = request.build_absolute_uri(
        reverse("account_email_change_confirm", args=[token])
    )
    send_mail(
        gettext("Potvrdenie nového emailu v Databáze Rozhodcov"),
        gettext(
            "Nový email účtu potvrdíš otvorením tohto odkazu:\n\n"
            "%(link)s\n\n"
            "Ak zmena nebola vyžiadaná, email ignoruj."
        )
        % {"link": link},
        settings.DEFAULT_FROM_EMAIL,
        [email],
    )
    return challenge


def registration_challenge_is_usable(challenge):
    return (
        challenge
        and registration_is_enabled()
        and challenge.judge_profile_id
        and challenge.is_usable()
    )


def create_registration_account(token, password):
    user_model = get_user_model()
    with transaction.atomic():
        challenge = challenge_for_token(
            AccountVerificationChallenge.PURPOSE_REGISTRATION,
            token,
            lock=True,
        )
        if not registration_challenge_is_usable(challenge):
            raise ChallengeUnavailableError

        judge_profile = JudgeProfile.objects.select_for_update().filter(
            pk=challenge.judge_profile_id
        ).first()
        if (
            judge_profile is None
            or UserJudgeProfileClaim.objects.filter(judge_profile=judge_profile).exists()
            or not account_email_is_available(challenge.email)
        ):
            raise ChallengeUnavailableError

        user = user_model(
            username=available_registration_username(judge_profile),
            email=challenge.email,
            is_active=True,
        )
        user.set_password(password)
        try:
            user.save()
            VerifiedEmailIdentity.objects.create(
                user=user,
                email=challenge.email,
                normalized_email=challenge.normalized_email,
            )
            UserJudgeProfileClaim.objects.create(
                user=user,
                judge_profile=judge_profile,
                claimed_email=challenge.email,
            )
        except IntegrityError as exc:
            raise ChallengeUnavailableError from exc

        challenge.used_at = timezone.now()
        challenge.save(update_fields=["used_at", "updated_at"])
        return user


def confirm_email_change(user, token):
    with transaction.atomic():
        challenge = challenge_for_token(
            AccountVerificationChallenge.PURPOSE_EMAIL_CHANGE,
            token,
            lock=True,
        )
        if (
            challenge is None
            or challenge.user_id != user.pk
            or not challenge.is_usable()
            or not account_email_is_available(challenge.email, exclude_user=user)
        ):
            raise ChallengeUnavailableError

        try:
            identity, _created = VerifiedEmailIdentity.objects.update_or_create(
                user=user,
                defaults={
                    "email": challenge.email,
                    "normalized_email": challenge.normalized_email,
                    "verified_at": timezone.now(),
                },
            )
        except IntegrityError as exc:
            raise ChallengeUnavailableError from exc

        user.email = identity.email
        user.save(update_fields=["email"])
        challenge.used_at = timezone.now()
        challenge.save(update_fields=["used_at", "updated_at"])
        return identity
