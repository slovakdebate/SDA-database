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
    Person,
    PersonEmail,
    RegistrySiteSettings,
    TeamMember,
    UserJudgeProfileClaim,
    UserPersonClaim,
    VerifiedEmailIdentity,
)
from .services import judge_email_keys, normalize_email


REGISTRATION_REQUEST_RECEIVED_MESSAGE = gettext_lazy(
    "Ak je tento email v záznamoch databázy a ešte k nemu neexistuje účet, "
    "poslali sme naň odkaz na dokončenie registrácie. V záznamoch sú rozhodcovia "
    "a rozhodkyne, ktorí rozhodovali v sezóne 2026/2027 alebo neskôr, a debatéri "
    "a debatérky z turnajov v Tabbycate. Ak už účet "
    "máte, použite obnovu hesla. Ak do niekoľkých minút nič nepríde, kontaktujte "
    "administrátora databázy na tabbycat@sda.sk."
)

USERNAME_MAX_LENGTH = 150


class ChallengeUnavailableError(Exception):
    pass


def judge_registration_is_enabled(settings_row=None):
    return (settings_row or RegistrySiteSettings.load()).registration_enabled


def debater_registration_is_enabled(settings_row=None):
    return (settings_row or RegistrySiteSettings.load()).debater_registration_enabled


def registration_is_enabled():
    """Whether the sign-up form is open at all (judges, debaters or both)."""
    settings_row = RegistrySiteSettings.load()
    return judge_registration_is_enabled(settings_row) or debater_registration_is_enabled(settings_row)


def challenge_token_hash(token):
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def challenge_expiration():
    ttl_seconds = getattr(settings, "ACCOUNT_VERIFICATION_TOKEN_TTL_SECONDS", 3600)
    return timezone.now() + timedelta(seconds=ttl_seconds)


def build_verification_challenge(purpose, email, *, user=None, judge_profile=None, person=None):
    token = secrets.token_urlsafe(32)
    challenge = AccountVerificationChallenge.objects.create(
        purpose=purpose,
        email=email,
        normalized_email=normalize_email(email),
        token_hash=challenge_token_hash(token),
        expires_at=challenge_expiration(),
        user=user,
        judge_profile=judge_profile,
        person=person,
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


def unique_claimable_debater_for_email(email):
    """The one debater (a Person with team memberships) this email belongs to.

    Emails are not unique across people (siblings and parents share them),
    so an address known for more than one person registers nobody.
    """
    key = normalize_email(email)
    if not key:
        return None
    person_ids = set(
        PersonEmail.objects.filter(normalized_email=key).values_list("person_id", flat=True)
    )
    person_ids |= set(
        Person.objects.filter(primary_email__iexact=key).values_list("pk", flat=True)
    )
    people = list(Person.objects.filter(pk__in=person_ids, merged_into__isnull=True))
    if len(people) != 1:
        return None
    person = people[0]
    if not TeamMember.objects.filter(person=person).exists():
        return None
    if UserPersonClaim.objects.filter(person=person).exists():
        return None
    if UserJudgeProfileClaim.objects.filter(judge_profile__person=person).exists():
        return None
    return person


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
    """Username from the surname (works for a JudgeProfile or a Person)."""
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
    settings_row = RegistrySiteSettings.load()
    judge_profile = person = None
    if judge_registration_is_enabled(settings_row):
        judge_profile = unique_claimable_judge_for_email(email)
    if judge_profile is None and debater_registration_is_enabled(settings_row):
        person = unique_claimable_debater_for_email(email)
    if judge_profile is None and person is None:
        return None
    challenge, token = build_verification_challenge(
        AccountVerificationChallenge.PURPOSE_REGISTRATION,
        email,
        judge_profile=judge_profile,
        person=person,
    )
    link = request.build_absolute_uri(
        reverse("registration_complete", args=[token])
    )
    send_mail(
        gettext("Dokončenie registrácie do Databázy SDA"),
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
        gettext("Potvrdenie nového emailu v Databáze SDA"),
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
    """A link works only while registration for its kind of account is on."""
    if not challenge or not challenge.is_usable():
        return False
    settings_row = RegistrySiteSettings.load()
    if challenge.judge_profile_id:
        return judge_registration_is_enabled(settings_row)
    if challenge.person_id:
        return debater_registration_is_enabled(settings_row)
    return False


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

        if challenge.judge_profile_id:
            owner = JudgeProfile.objects.select_for_update().filter(
                pk=challenge.judge_profile_id
            ).first()
            taken = owner is None or UserJudgeProfileClaim.objects.filter(judge_profile=owner).exists()
        else:
            owner = Person.objects.select_for_update().filter(
                pk=challenge.person_id, merged_into__isnull=True
            ).first()
            taken = (
                owner is None
                or UserPersonClaim.objects.filter(person=owner).exists()
                or UserJudgeProfileClaim.objects.filter(judge_profile__person=owner).exists()
            )
        if taken or not account_email_is_available(challenge.email):
            raise ChallengeUnavailableError

        user = user_model(
            username=available_registration_username(owner),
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
            if challenge.judge_profile_id:
                UserJudgeProfileClaim.objects.create(
                    user=user, judge_profile=owner, claimed_email=challenge.email
                )
            else:
                UserPersonClaim.objects.create(user=user, person=owner, claimed_email=challenge.email)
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
