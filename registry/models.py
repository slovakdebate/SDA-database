import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy as _

from .seasons import (
    normalize_season_name,
    season_bounds,
    season_name_for_date,
    season_slug_for_name,
)


def accreditation_level_label(value):
    if value is None:
        return gettext("maximum")
    return gettext("%(level)s. Stupeň") % {"level": value}


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Person(TimeStampedModel):
    """One human being, whatever roles they have (judge, debater, both).

    A judge's identity is still edited on its JudgeProfile and mirrored here
    on every save (see registry/people.py); people who only debate exist
    only as a Person. The public_id equals the judge profile's public_id when
    the person is a judge, so existing links keep working.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=255)
    normalized_name = models.CharField(max_length=255, blank=True, db_index=True, editable=False)
    primary_email = models.EmailField(blank=True)
    hide_name_publicly = models.BooleanField(
        _("Skryť meno verejne"),
        default=False,
        help_text=_("Na verejných stránkach sa zobrazí ako anonymný rečník."),
    )
    merged_into = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="merged_from",
        editable=False,
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _("Osoba")
        verbose_name_plural = _("Osoby")

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        from .normalize import normalize_person_name

        self.normalized_name = normalize_person_name(self.name)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "name" in update_fields:
            kwargs["update_fields"] = {*update_fields, "normalized_name"}
        super().save(*args, **kwargs)


class PersonEmail(TimeStampedModel):
    """An email known for a person. Not unique across people: siblings and
    their parents often share one address."""

    ORIGIN_JUDGE_PROFILE = "judge_profile"
    ORIGIN_API = "api"
    ORIGIN_MANUAL = "manual"
    ORIGIN_REGISTRATION = "registration"
    ORIGIN_CHOICES = [
        (ORIGIN_JUDGE_PROFILE, _("Profil rozhodcu")),
        (ORIGIN_API, _("Import z Tabbycatu")),
        (ORIGIN_MANUAL, _("Ručne")),
        (ORIGIN_REGISTRATION, _("Registrácia")),
    ]

    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="emails")
    email = models.EmailField()
    normalized_email = models.CharField(max_length=254, db_index=True, editable=False)
    origin = models.CharField(max_length=20, choices=ORIGIN_CHOICES, default=ORIGIN_MANUAL)
    verified = models.BooleanField(default=False)

    class Meta:
        ordering = ["person", "normalized_email"]
        constraints = [
            models.UniqueConstraint(
                fields=["person", "normalized_email"], name="unique_person_email"
            )
        ]

    def __str__(self):
        return self.email

    def save(self, *args, **kwargs):
        from .normalize import normalize_email

        self.normalized_email = normalize_email(self.email)
        super().save(*args, **kwargs)


class PersonIdentifier(TimeStampedModel):
    """An ID a source system uses for this person, e.g. a Tabbycat speaker."""

    KIND_JUDGE_EXTERNAL_ID = "judge_external_id"
    KIND_SPEAKER = "speaker"
    KIND_ADJUDICATOR = "adjudicator"

    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="identifiers")
    source_system = models.CharField(max_length=80, blank=True)
    kind = models.CharField(max_length=40)
    value = models.CharField(max_length=128)

    class Meta:
        ordering = ["source_system", "kind", "value"]
        constraints = [
            models.UniqueConstraint(
                fields=["source_system", "kind", "value"], name="unique_person_identifier"
            )
        ]

    def __str__(self):
        return f"{self.source_system}:{self.kind}:{self.value}"


class JudgeProfile(TimeStampedModel):
    ACCREDITATION_ACTIVE = "active"
    ACCREDITATION_SUSPENDED = "suspended"
    ACCREDITATION_STATUS_CHOICES = [
        (ACCREDITATION_ACTIVE, _("Aktívna")),
        (ACCREDITATION_SUSPENDED, _("Pozastavená")),
    ]
    ACCREDITATION_LEVEL_CHOICES = [
        (0, _("0. Stupeň")),
        (1, _("1. Stupeň")),
        (2, _("2. Stupeň")),
        (3, _("3. Stupeň")),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=255)
    primary_email = models.EmailField(blank=True)
    additional_emails = models.JSONField(default=list, blank=True)
    external_id = models.CharField(max_length=128, blank=True, null=True, unique=True)
    active = models.BooleanField(default=True)
    last_activity_at = models.DateTimeField(null=True, blank=True)
    activity_baseline_at = models.DateTimeField(null=True, blank=True)
    accreditation_level = models.PositiveSmallIntegerField(
        choices=ACCREDITATION_LEVEL_CHOICES, default=0
    )
    accreditation_status = models.CharField(
        max_length=20,
        choices=ACCREDITATION_STATUS_CHOICES,
        default=ACCREDITATION_ACTIVE,
    )
    notes = models.TextField(blank=True)
    person = models.OneToOneField(
        Person,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="judge_profile",
        editable=False,
    )

    class Meta:
        ordering = ["name", "primary_email"]
        permissions = [
            ("view_dashboard", "Can view SDA judges dashboard"),
            ("merge_judgeprofile", "Can merge judge profiles"),
            ("manage_accreditation", "Can manage judge accreditation"),
        ]

    def __str__(self):
        return self.name

    IDENTITY_FIELDS = frozenset({"name", "primary_email", "additional_emails", "external_id"})

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        update_fields = kwargs.get("update_fields")
        if (
            self.person_id is None
            or update_fields is None
            or self.IDENTITY_FIELDS.intersection(update_fields)
        ):
            from .people import sync_person_from_judge

            sync_person_from_judge(self)

    @property
    def next_accreditation_level(self):
        from .domain.accreditation_policy import MAX_ACCREDITATION_LEVEL

        if self.accreditation_level >= MAX_ACCREDITATION_LEVEL:
            return None
        return self.accreditation_level + 1


class JudgeProfileMergeAlias(TimeStampedModel):
    target_profile = models.ForeignKey(
        JudgeProfile, on_delete=models.CASCADE, related_name="merge_aliases"
    )
    source_public_id = models.UUIDField(unique=True)
    source_name = models.CharField(max_length=255)
    source_primary_email = models.EmailField(blank=True)
    source_additional_emails = models.JSONField(default=list, blank=True)
    source_email_keys = models.JSONField(default=list, blank=True)
    source_external_id = models.CharField(max_length=128, blank=True, db_index=True)
    reason = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="judge_profile_merge_aliases_created",
    )

    class Meta:
        ordering = ["source_name", "source_primary_email"]
        indexes = [
            models.Index(fields=["source_primary_email"]),
            models.Index(fields=["target_profile", "source_name"]),
        ]

    def __str__(self):
        return f"{self.source_name} → {self.target_profile}"


class JudgeProfileMergeIgnore(TimeStampedModel):
    pair_key = models.CharField(max_length=80, unique=True)
    profile_a_public_id = models.UUIDField()
    profile_b_public_id = models.UUIDField()
    profile_a_name = models.CharField(max_length=255)
    profile_b_name = models.CharField(max_length=255)
    note = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="judge_profile_merge_ignores_created",
    )

    class Meta:
        ordering = ["profile_a_name", "profile_b_name"]

    def __str__(self):
        return f"{self.profile_a_name} / {self.profile_b_name}"


class AccreditationCycle(TimeStampedModel):
    END_PROMOTED = "promoted"
    END_MANUAL = "manual"
    END_MERGED = "merged"
    END_CHOICES = [
        (END_PROMOTED, _("Zvýšenie akreditácie")),
        (END_MANUAL, _("Manuálne ukončenie")),
        (END_MERGED, _("Spojenie profilov")),
    ]

    judge_profile = models.ForeignKey(
        JudgeProfile, on_delete=models.CASCADE, related_name="accreditation_cycles"
    )
    start_level = models.PositiveSmallIntegerField(
        choices=JudgeProfile.ACCREDITATION_LEVEL_CHOICES
    )
    target_level = models.PositiveSmallIntegerField(
        choices=JudgeProfile.ACCREDITATION_LEVEL_CHOICES, null=True, blank=True
    )
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=40, choices=END_CHOICES, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-started_at", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["judge_profile"],
                condition=Q(ended_at__isnull=True),
                name="unique_open_accreditation_cycle_per_judge",
            )
        ]

    def __str__(self):
        return (
            f"{self.judge_profile} "
            f"{accreditation_level_label(self.start_level)} → "
            f"{accreditation_level_label(self.target_level)}"
        )

    @property
    def is_open(self):
        return self.ended_at is None


class AccreditationEvent(TimeStampedModel):
    ACTION_LEVEL_INCREASED = "level_increased"
    ACTION_LEVEL_DECREASED = "level_decreased"
    ACTION_SUSPENDED = "suspended"
    ACTION_RESTORED = "restored"
    ACTION_NOTE = "note"
    ACTION_CHOICES = [
        (ACTION_LEVEL_INCREASED, _("Zvýšenie akreditácie")),
        (ACTION_LEVEL_DECREASED, _("Zníženie akreditácie")),
        (ACTION_SUSPENDED, _("Pozastavenie")),
        (ACTION_RESTORED, _("Obnovenie")),
        (ACTION_NOTE, _("Poznámka")),
    ]

    judge_profile = models.ForeignKey(
        JudgeProfile, on_delete=models.CASCADE, related_name="accreditation_events"
    )
    cycle = models.ForeignKey(
        AccreditationCycle,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="events",
    )
    action = models.CharField(max_length=40, choices=ACTION_CHOICES)
    from_level = models.PositiveSmallIntegerField(null=True, blank=True)
    to_level = models.PositiveSmallIntegerField(null=True, blank=True)
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20, blank=True)
    note = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accreditation_events_created",
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_action_display()}: {self.judge_profile}"


class AccreditationProposal(TimeStampedModel):
    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"
    STATUS_CHOICES = [
        (STATUS_PENDING, _("Čaká na rozhodnutie")),
        (STATUS_APPROVED, _("Schválené")),
        (STATUS_REJECTED, _("Odmietnuté")),
    ]

    judge_profile = models.ForeignKey(
        JudgeProfile,
        on_delete=models.CASCADE,
        related_name="accreditation_proposals",
    )
    target_level = models.PositiveSmallIntegerField(
        choices=[(1, _("1. Stupeň")), (2, _("2. Stupeň")), (3, _("3. Stupeň"))]
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    proposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accreditation_proposals_created",
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accreditation_proposals_decided",
    )
    proposed_at = models.DateTimeField(default=timezone.now)
    decided_at = models.DateTimeField(null=True, blank=True)
    proposal_note = models.TextField(blank=True)
    decision_note = models.TextField(blank=True)
    hidden_after_approval = models.BooleanField(default=False)

    class Meta:
        ordering = ["-proposed_at", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["judge_profile", "target_level"],
                condition=Q(status="pending"),
                name="unique_pending_accreditation_proposal_per_target",
            )
        ]
        indexes = [
            models.Index(fields=["status", "target_level", "proposed_at"]),
            models.Index(fields=["judge_profile", "status", "hidden_after_approval"]),
        ]
        permissions = [
            ("decide_accreditationproposal", "Can decide accreditation proposals"),
        ]

    def __str__(self):
        return (
            f"{self.judge_profile} → "
            f"{accreditation_level_label(self.target_level)} ({self.get_status_display()})"
        )

    def clean(self):
        super().clean()
        if self.status == self.STATUS_REJECTED and not self.decision_note.strip():
            raise ValidationError(_("Odmietnutie musí mať komentár."))


class AccreditationReviewCase(TimeStampedModel):
    KIND_REJECTED_INCREASE = "rejected_increase"
    KIND_SUSPENSION_REVIEW = "suspension_review"
    KIND_CHOICES = [
        (KIND_REJECTED_INCREASE, _("Zamietnuté zvýšenie")),
        (KIND_SUSPENSION_REVIEW, _("Posúdenie pozastavenia")),
    ]

    STATUS_OPEN = "open"
    STATUS_INCREASE_APPROVED = "increase_approved"
    STATUS_INCREASE_REJECTED = "increase_rejected"
    STATUS_SUSPENDED = "suspended"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (STATUS_OPEN, _("Otvorené")),
        (STATUS_INCREASE_APPROVED, _("Zvýšenie potvrdené")),
        (STATUS_INCREASE_REJECTED, _("Zvýšenie zamietnuté")),
        (STATUS_SUSPENDED, _("Akreditácia pozastavená")),
        (STATUS_CANCELLED, _("Návrh zrušený")),
    ]

    judge_profile = models.ForeignKey(
        JudgeProfile, on_delete=models.CASCADE, related_name="accreditation_review_cases"
    )
    kind = models.CharField(max_length=40, choices=KIND_CHOICES)
    status = models.CharField(max_length=40, choices=STATUS_CHOICES, default=STATUS_OPEN)
    target_level = models.PositiveSmallIntegerField(
        choices=JudgeProfile.ACCREDITATION_LEVEL_CHOICES
    )
    source_proposal = models.ForeignKey(
        AccreditationProposal,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="review_cases",
    )
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accreditation_review_cases_opened",
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accreditation_review_cases_decided",
    )
    opened_at = models.DateTimeField(default=timezone.now)
    decided_at = models.DateTimeField(null=True, blank=True)
    opening_note = models.TextField(blank=True)
    decision_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-opened_at", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["judge_profile", "kind", "target_level"],
                condition=Q(status="open"),
                name="unique_open_accreditation_review_case",
            )
        ]
        indexes = [
            models.Index(fields=["status", "kind", "opened_at"]),
            models.Index(fields=["judge_profile", "status"]),
        ]

    def __str__(self):
        return (
            f"{self.judge_profile} / {self.get_kind_display()} / "
            f"{accreditation_level_label(self.target_level)}"
        )


class AssessorAuthorization(TimeStampedModel):
    TARGET_LEVEL_CHOICES = [
        (1, _("1. Stupeň")),
        (2, _("2. Stupeň")),
        (3, _("3. Stupeň")),
    ]

    judge_profile = models.ForeignKey(
        JudgeProfile,
        on_delete=models.CASCADE,
        related_name="assessor_authorizations",
    )
    target_level = models.PositiveSmallIntegerField(choices=TARGET_LEVEL_CHOICES)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["judge_profile__name", "target_level"]
        constraints = [
            models.UniqueConstraint(
                fields=["judge_profile", "target_level"],
                name="unique_assessor_authorization_per_target",
            )
        ]
        indexes = [
            models.Index(fields=["target_level", "active"]),
        ]

    def __str__(self):
        return (
            f"{self.judge_profile} → "
            f"{accreditation_level_label(self.target_level)}"
        )


class UserTwoFactorConfig(TimeStampedModel):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="two_factor_config",
    )
    secret = models.CharField(max_length=64)
    enabled = models.BooleanField(default=False)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_verified_counter = models.PositiveBigIntegerField(null=True, blank=True)
    failed_attempt_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("2FA nastavenie")
        verbose_name_plural = _("2FA nastavenia")

    def __str__(self):
        return f"2FA: {self.user}"


class PublicationSettings(TimeStampedModel):
    """What the public part of the site may show (single row).

    Category switches live in ``categories`` keyed by the names in
    registry/domain/publication.py, so a new category needs no migration.
    Everything is off until someone with manage_publication turns it on.
    """

    singleton_id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    site_public = models.BooleanField(
        _("Web je verejný"),
        default=False,
        help_text=_("Vypnuté: celý web je dostupný iba po prihlásení."),
    )
    # {category key: "admin" | "signed_in" | "public"}; a missing key is "admin".
    categories = models.JSONField(default=dict, blank=True)
    retention_seasons = models.PositiveSmallIntegerField(
        _("Počet verejných sezón"),
        default=0,
        help_text=_("Koľko posledných sezón ostáva verejných; 0 znamená bez obmedzenia."),
    )

    class Meta:
        verbose_name = _("Nastavenia zverejnenia")
        verbose_name_plural = _("Nastavenia zverejnenia")
        permissions = [("manage_publication", "Can change what the public site shows")]

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        settings_object, _created = cls.objects.get_or_create(pk=1)
        return settings_object


class RegistrySiteSettings(TimeStampedModel):
    singleton_id = models.PositiveSmallIntegerField(
        primary_key=True, default=1, editable=False
    )
    registration_enabled = models.BooleanField(
        _("Registrácia rozhodcov"), default=False
    )
    debater_registration_enabled = models.BooleanField(
        _("Registrácia debatérov"), default=False
    )

    class Meta:
        verbose_name = _("Nastavenia databázy")
        verbose_name_plural = _("Nastavenia databázy")

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        settings_object, _created = cls.objects.get_or_create(pk=1)
        return settings_object

    def __str__(self):
        return gettext("Nastavenia databázy")


class VerifiedEmailIdentity(TimeStampedModel):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="verified_email_identity",
    )
    email = models.EmailField()
    normalized_email = models.CharField(max_length=254, unique=True)
    verified_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["normalized_email"]
        verbose_name = _("Overený prihlasovací email")
        verbose_name_plural = _("Overené prihlasovacie emaily")

    def __str__(self):
        return self.email

    def save(self, *args, **kwargs):
        self.normalized_email = str(self.email or "").strip().casefold()
        super().save(*args, **kwargs)
        if self.user_id:
            type(self.user).objects.filter(pk=self.user_id).exclude(
                email=self.email
            ).update(email=self.email)


class UserJudgeProfileClaim(TimeStampedModel):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="judge_profile_claim",
    )
    judge_profile = models.OneToOneField(
        JudgeProfile,
        on_delete=models.CASCADE,
        related_name="user_claim",
    )
    claimed_email = models.EmailField(blank=True)
    claimed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["judge_profile__name", "claimed_at"]
        verbose_name = _("Prepojenie účtu s profilom")
        verbose_name_plural = _("Prepojenia účtov s profilmi")

    def __str__(self):
        return f"{self.user} -> {self.judge_profile}"


class UserPersonClaim(TimeStampedModel):
    """An account that belongs to a person who is not (only) a judge.

    Judges keep their UserJudgeProfileClaim; debaters who register get this.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="person_claim",
    )
    person = models.OneToOneField(
        Person,
        on_delete=models.CASCADE,
        related_name="user_claim",
    )
    claimed_email = models.EmailField(blank=True)
    claimed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["person__name", "claimed_at"]
        verbose_name = _("Prepojenie účtu s osobou")
        verbose_name_plural = _("Prepojenia účtov s osobami")

    def __str__(self):
        return f"{self.user} -> {self.person}"


class AccountVerificationChallenge(TimeStampedModel):
    PURPOSE_REGISTRATION = "registration"
    PURPOSE_EMAIL_CHANGE = "email_change"
    PURPOSE_CHOICES = [
        (PURPOSE_REGISTRATION, _("Registrácia")),
        (PURPOSE_EMAIL_CHANGE, _("Zmena emailu")),
    ]

    purpose = models.CharField(max_length=32, choices=PURPOSE_CHOICES)
    email = models.EmailField()
    normalized_email = models.CharField(max_length=254, db_index=True)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="account_verification_challenges",
    )
    judge_profile = models.ForeignKey(
        JudgeProfile,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="account_verification_challenges",
    )
    person = models.ForeignKey(
        Person,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="account_verification_challenges",
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["purpose", "normalized_email", "expires_at"]),
        ]
        verbose_name = _("Overovací odkaz účtu")
        verbose_name_plural = _("Overovacie odkazy účtov")

    def __str__(self):
        return f"{self.get_purpose_display()}: {self.email}"

    def is_usable(self, at=None):
        at = at or timezone.now()
        return self.used_at is None and self.expires_at > at


class Tournament(TimeStampedModel):
    source_system = models.CharField(max_length=80)
    tabbycat_id = models.BigIntegerField()
    slug = models.SlugField(max_length=120)
    name = models.CharField(max_length=255)
    short_name = models.CharField(max_length=80, blank=True)
    # Text copy of season_ref.name, derived in save(); source_season is what
    # Tabbycat last sent.
    season = models.CharField(max_length=20, blank=True)
    source_season = models.CharField(max_length=40, blank=True)
    # Staff-set assignment; imports only fill what is still empty.
    season_ref = models.ForeignKey(
        "Season", on_delete=models.PROTECT, null=True, blank=True, related_name="tournaments"
    )
    league_season = models.ForeignKey(
        "ActivityLeagueSeason",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="assigned_tournaments",
    )
    region = models.ForeignKey(
        "ActivitySeasonRegion",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="assigned_tournaments",
    )
    is_fsdl = models.BooleanField(default=False)
    league_format = models.CharField(max_length=120, blank=True)
    # Filled by the results import (docs/results-api.md).
    league_slug = models.CharField(max_length=80, blank=True)
    starts_on = models.DateField(null=True, blank=True)
    ends_on = models.DateField(null=True, blank=True)
    format = models.JSONField(default=dict, blank=True)
    break_tournament = models.JSONField(default=dict, blank=True)
    results_idempotency_key = models.CharField(max_length=255, blank=True, editable=False)
    results_generated_at = models.DateTimeField(null=True, blank=True, editable=False)
    results_imported_at = models.DateTimeField(null=True, blank=True, editable=False)

    # Who may see this tournament (registry/domain/publication.py). "hidden" =
    # staff only, "signed_in" = anyone signed in, "visible" = the public.
    PUBLICATION_INHERIT = "inherit"
    PUBLICATION_HIDDEN = "hidden"
    PUBLICATION_SIGNED_IN = "signed_in"
    PUBLICATION_VISIBLE = "visible"
    PUBLICATION_CHOICES = [
        (PUBLICATION_INHERIT, _("Podľa kategórie Turnaje")),
        (PUBLICATION_HIDDEN, _("Len správcovia")),
        (PUBLICATION_SIGNED_IN, _("Len prihlásení")),
        (PUBLICATION_VISIBLE, _("Verejnosť")),
    ]
    publication = models.CharField(
        _("Zverejnenie"),
        max_length=10,
        choices=PUBLICATION_CHOICES,
        default=PUBLICATION_INHERIT,
    )

    class Meta:
        ordering = ["-season", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["source_system", "tabbycat_id"],
                name="unique_tournament_per_source",
            )
        ]

    @property
    def has_results(self):
        return self.results_imported_at is not None

    def __str__(self):
        return self.short_name or self.name

    def clean(self):
        super().clean()
        # save() would silently replace a mismatching season_ref.
        if (
            self.season_ref_id
            and self.league_season_id
            and self.league_season.season_id not in (None, self.season_ref_id)
        ):
            raise ValidationError({"season_ref": _("Sezóna musí sedieť s ligovou sezónou.")})
        if self.region_id and self.region.season_id != self.league_season_id:
            raise ValidationError({"region": _("Región musí patriť vybranej ligovej sezóne.")})

    def save(self, *args, **kwargs):
        touched = []
        if self.league_season_id and self.league_season.season_id:
            self.season_ref = self.league_season.season
            touched.append("season_ref")
        if self.season_ref_id:
            self.season = self.season_ref.name
            touched.append("season")
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            kwargs["update_fields"] = list(update_fields) + touched
        super().save(*args, **kwargs)


class Feedback(TimeStampedModel):
    SOURCE_TEAM = "team"
    SOURCE_ADJUDICATOR = "adjudicator"
    SOURCE_UNKNOWN = "unknown"
    SOURCE_CHOICES = [
        (SOURCE_TEAM, _("Tím")),
        (SOURCE_ADJUDICATOR, _("Rozhodca")),
        (SOURCE_UNKNOWN, _("Neznámy")),
    ]
    ASSESSMENT_POSITIVE = "positive"
    ASSESSMENT_NEUTRAL = "neutral"
    ASSESSMENT_NEGATIVE = "negative"
    ASSESSMENT_CHOICES = [
        (ASSESSMENT_POSITIVE, _("Pozitívny")),
        (ASSESSMENT_NEUTRAL, _("Neutrálny")),
        (ASSESSMENT_NEGATIVE, _("Negatívny")),
    ]

    source_system = models.CharField(max_length=80)
    source_feedback_id = models.CharField(max_length=128)
    idempotency_key = models.CharField(max_length=255, unique=True)
    payload_version = models.PositiveIntegerField(default=1)

    judge_profile = models.ForeignKey(
        JudgeProfile, on_delete=models.PROTECT, related_name="feedbacks"
    )
    source_judge_profile = models.ForeignKey(
        JudgeProfile,
        on_delete=models.PROTECT,
        related_name="feedbacks_given",
        null=True,
        blank=True,
    )
    tournament = models.ForeignKey(
        Tournament, on_delete=models.PROTECT, related_name="feedbacks"
    )

    round_seq = models.PositiveIntegerField(null=True, blank=True)
    round_name = models.CharField(max_length=120, blank=True)
    round_abbreviation = models.CharField(max_length=40, blank=True)
    debate_id = models.BigIntegerField(null=True, blank=True)

    source_type = models.CharField(
        max_length=40, choices=SOURCE_CHOICES, default=SOURCE_UNKNOWN
    )
    source_local_id = models.CharField(max_length=128, blank=True)
    source_display_name = models.CharField(max_length=255, blank=True)
    target_judge_role = models.CharField(max_length=80, blank=True)
    adjudicator_assessment = models.CharField(
        max_length=20, choices=ASSESSMENT_CHOICES, blank=True
    )
    assessment_expires_at = models.DateTimeField(null=True, blank=True)
    assessment_cycle = models.ForeignKey(
        AccreditationCycle,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="feedbacks",
    )
    assessment_target_level = models.PositiveSmallIntegerField(
        choices=JudgeProfile.ACCREDITATION_LEVEL_CHOICES, null=True, blank=True
    )
    assessor_accreditation_level = models.PositiveSmallIntegerField(
        choices=JudgeProfile.ACCREDITATION_LEVEL_CHOICES, default=0
    )
    assessment_counts_toward_accreditation = models.BooleanField(default=False)
    assessment_ineligibility_reason = models.CharField(max_length=255, blank=True)

    confirmed = models.BooleanField(default=False)
    ignored = models.BooleanField(default=False)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    source_created_at = models.DateTimeField(null=True, blank=True)
    source_updated_at = models.DateTimeField(null=True, blank=True)
    raw_payload_hash = models.CharField(max_length=64)
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-confirmed_at", "-source_updated_at", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["source_system", "source_feedback_id"],
                name="unique_feedback_per_source",
            )
        ]
        indexes = [
            models.Index(fields=["source_system", "source_feedback_id"]),
            models.Index(fields=["idempotency_key"]),
            models.Index(fields=["ignored", "confirmed_at"]),
            models.Index(fields=["source_type", "adjudicator_assessment"]),
            models.Index(fields=["assessment_cycle", "assessment_expires_at"]),
            models.Index(fields=["assessment_counts_toward_accreditation"]),
        ]

    def __str__(self):
        return f"{self.judge_profile} / {self.tournament} / {self.source_feedback_id}"


class AdjudicatorAssessment(Feedback):
    class Meta:
        proxy = True
        default_permissions = ()
        verbose_name = _("Posudok")
        verbose_name_plural = _("Posudky")


class TeamFeedback(Feedback):
    class Meta:
        proxy = True
        default_permissions = ()
        verbose_name = _("Spätná väzba")
        verbose_name_plural = _("Spätné väzby")


class FeedbackAnswer(TimeStampedModel):
    feedback = models.ForeignKey(
        Feedback, on_delete=models.CASCADE, related_name="answers"
    )
    question_reference = models.CharField(max_length=160)
    question_text = models.TextField(blank=True)
    answer_type = models.CharField(max_length=80)
    raw_value = models.JSONField(null=True, blank=True)
    normalized_value = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ["question_reference", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["feedback", "question_reference"],
                name="unique_answer_per_feedback_question",
                condition=~Q(question_reference=""),
            )
        ]

    def __str__(self):
        return self.question_reference or self.question_text[:60]


class ImportEvent(TimeStampedModel):
    STATUS_RECEIVED = "received"
    STATUS_IMPORTED = "imported"
    STATUS_REPLAYED = "replayed"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_RECEIVED, _("Prijaté")),
        (STATUS_IMPORTED, _("Importované")),
        (STATUS_REPLAYED, _("Duplicitné")),
        (STATUS_FAILED, _("Chyba")),
    ]

    idempotency_key = models.CharField(max_length=255, unique=True)
    source_system = models.CharField(max_length=80, blank=True)
    source_feedback_id = models.CharField(max_length=128, blank=True)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_RECEIVED
    )
    received_payload = models.JSONField(default=dict, blank=True)
    payload_hash = models.CharField(max_length=64, blank=True)
    error_message = models.TextField(blank=True)
    feedback = models.ForeignKey(
        Feedback, on_delete=models.SET_NULL, null=True, blank=True, related_name="imports"
    )

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["status", "updated_at"]),
            models.Index(fields=["source_system", "source_feedback_id"]),
        ]

    def __str__(self):
        return f"{self.status}: {self.idempotency_key}"


class SeasonManager(models.Manager):
    def for_name(self, name):
        """Return (creating if needed) the season identified by ``name``.

        Returns ``None`` for a name that does not follow the "YYYY/YYYY"
        convention, because such a season has no date range and therefore
        cannot anchor an accreditation.
        """
        canonical = normalize_season_name(name)
        if not canonical:
            return None
        bounds = season_bounds(canonical)
        season, _created = self.get_or_create(
            name=canonical,
            defaults={
                "slug": season_slug_for_name(canonical),
                "starts_on": bounds[0],
                "ends_on": bounds[1],
            },
        )
        return season

    def for_date(self, value):
        """Return (creating if needed) the season that contains ``value``."""
        if value is None:
            return None
        return self.for_name(season_name_for_date(value))


class Season(TimeStampedModel):
    """A league-independent season window.

    Seasons sit *above* leagues: ``ActivityLeagueSeason`` is a league's slice of
    a season, while an accreditation belongs to the season that contains the day
    it was achieved, whatever league the judge was active in — or none at all.
    """

    name = models.CharField(max_length=40, unique=True)
    slug = models.SlugField(max_length=80, unique=True)
    starts_on = models.DateField()
    ends_on = models.DateField()

    objects = SeasonManager()

    class Meta:
        ordering = ["-starts_on"]

    def __str__(self):
        return self.name

    def contains(self, value):
        return self.starts_on <= value <= self.ends_on


class ActivityLeague(TimeStampedModel):
    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(max_length=80, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class ActivityLeagueSeason(TimeStampedModel):
    league = models.ForeignKey(
        ActivityLeague,
        on_delete=models.PROTECT,
        related_name="seasons",
    )
    season = models.ForeignKey(
        Season,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="league_seasons",
    )
    name = models.CharField(max_length=40)
    slug = models.SlugField(max_length=80)

    class Meta:
        ordering = ["league__name", "-name"]
        constraints = [
            models.UniqueConstraint(
                fields=["league", "name"],
                name="unique_activity_league_season_name",
            ),
            models.UniqueConstraint(
                fields=["league", "slug"],
                name="unique_activity_league_season_slug",
            ),
        ]

    def __str__(self):
        return f"{self.league} / {self.name}"

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and not {"name", "season", "season_id"} & set(update_fields):
            return super().save(*args, **kwargs)
        with transaction.atomic():
            # The name decides the season; one without a year range leaves it as it is.
            season = Season.objects.for_name(self.name)
            if season is not None and season.pk != self.season_id:
                self.season = season
                if update_fields is not None:
                    kwargs["update_fields"] = list(update_fields) + ["season"]
            super().save(*args, **kwargs)
            if self.season_id:
                # Otherwise Tournament.save() would move them silently at the next import.
                Tournament.objects.filter(league_season=self).exclude(
                    season_ref=self.season_id, season=self.season.name
                ).update(season_ref=self.season_id, season=self.season.name)


class ActivitySeasonRegion(TimeStampedModel):
    season = models.ForeignKey(
        ActivityLeagueSeason,
        on_delete=models.PROTECT,
        related_name="regions",
    )
    name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=80)

    class Meta:
        ordering = ["season__league__name", "-season__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["season", "name"],
                name="unique_activity_season_region_name",
            ),
            models.UniqueConstraint(
                fields=["season", "slug"],
                name="unique_activity_season_region_slug",
            ),
        ]

    def __str__(self):
        return f"{self.season} / {self.name}"


class JudgeActivityTournament(TimeStampedModel):
    source_system = models.CharField(max_length=80)
    source_season_id = models.CharField(max_length=128)
    source_break_tournament_id = models.CharField(max_length=128)
    source_tournament_id = models.BigIntegerField()
    season_slug = models.SlugField(max_length=120)
    season_name = models.CharField(max_length=120)
    league = models.CharField(max_length=40, blank=True)
    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.PROTECT,
        related_name="activity_records",
    )
    tournament_slug = models.SlugField(max_length=120)
    tournament_name = models.CharField(max_length=255)
    tournament_short_name = models.CharField(max_length=80, blank=True)
    tournament_season = models.CharField(max_length=40, blank=True)
    counts_for_break = models.BooleanField(default=True)
    frozen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-frozen_at", "-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["source_system", "source_season_id", "source_break_tournament_id"],
                name="unique_activity_tournament_per_source",
            )
        ]
        indexes = [
            models.Index(fields=["source_system", "source_season_id"]),
            models.Index(fields=["season_slug", "tournament_slug"]),
        ]

    def __str__(self):
        return f"{self.season_name} / {self.tournament_short_name or self.tournament_name}"


class JudgeActivityStat(TimeStampedModel):
    activity_tournament = models.ForeignKey(
        JudgeActivityTournament, on_delete=models.CASCADE, related_name="stats"
    )
    judge_profile = models.ForeignKey(
        JudgeProfile, on_delete=models.CASCADE, related_name="activity_stats"
    )
    source_judge_profile_id = models.CharField(max_length=128, blank=True)
    local_adjudicator_id = models.CharField(max_length=128, blank=True)
    source_name = models.CharField(max_length=255, blank=True)
    source_email = models.EmailField(blank=True)
    chair_count = models.PositiveIntegerField(default=0)
    panellist_count = models.PositiveIntegerField(default=0)
    unknown_count = models.PositiveIntegerField(default=0)
    fsdl_count = models.PositiveIntegerField(default=0)
    trainee_count = models.PositiveIntegerField(default=0)
    attendance_count = models.PositiveIntegerField(default=0)
    total_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["activity_tournament", "judge_profile__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["activity_tournament", "judge_profile"],
                name="unique_activity_stat_per_tournament_judge",
            )
        ]
        indexes = [
            models.Index(fields=["judge_profile", "total_count"]),
        ]

    def __str__(self):
        return f"{self.judge_profile} / {self.activity_tournament}"


class JudgeActivityRoundRecord(TimeStampedModel):
    VALUE_SHADOW = "0"
    VALUE_LEVEL_ONE = "1"
    VALUE_LEVEL_TWO = "2"
    VALUE_LEVEL_THREE = "3"
    VALUE_ATTENDANCE = "x"
    VALUE_CHOICES = [
        (VALUE_SHADOW, _("Shadow")),
        (VALUE_LEVEL_ONE, _("1. Stupeň")),
        (VALUE_LEVEL_TWO, _("2. Stupeň")),
        (VALUE_LEVEL_THREE, _("3. Stupeň")),
        (VALUE_ATTENDANCE, _("Účasť bez rozhodovania")),
    ]

    activity_tournament = models.ForeignKey(
        JudgeActivityTournament, on_delete=models.CASCADE, related_name="round_records"
    )
    judge_profile = models.ForeignKey(
        JudgeProfile, on_delete=models.CASCADE, related_name="activity_round_records"
    )
    source_system = models.CharField(max_length=80)
    source_name = models.CharField(max_length=255, blank=True)
    round_number = models.PositiveSmallIntegerField()
    raw_value = models.CharField(max_length=20, choices=VALUE_CHOICES)
    observed_level = models.PositiveSmallIntegerField(null=True, blank=True)
    attended_without_judging = models.BooleanField(default=False)
    source_row = models.PositiveIntegerField()
    source_column = models.PositiveIntegerField()
    source_column_header = models.CharField(max_length=80)

    class Meta:
        ordering = ["activity_tournament", "round_number", "judge_profile__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["activity_tournament", "judge_profile", "round_number", "source_row"],
                name="unique_activity_round_record",
            )
        ]
        indexes = [
            models.Index(fields=["judge_profile", "observed_level"]),
            models.Index(fields=["activity_tournament", "round_number"]),
        ]

    def __str__(self):
        return f"{self.judge_profile} / {self.activity_tournament} / {self.round_number}"


class JudgeAccreditationMilestone(TimeStampedModel):
    SOURCE_REFEREE_OFFICIALS = "referee-officials-xlsx"
    SOURCE_LIVE = "live-accreditation"

    judge_profile = models.ForeignKey(
        JudgeProfile,
        on_delete=models.CASCADE,
        related_name="historical_accreditation_milestones",
    )
    level = models.PositiveSmallIntegerField(
        choices=[(1, _("1. Stupeň")), (2, _("2. Stupeň")), (3, _("3. Stupeň"))]
    )
    achieved_on = models.DateField()
    season = models.ForeignKey(
        Season,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="accreditation_milestones",
    )
    activity_tournament = models.ForeignKey(
        JudgeActivityTournament,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accreditation_milestones",
    )
    source_system = models.CharField(max_length=80, default=SOURCE_REFEREE_OFFICIALS)
    source_code = models.CharField(max_length=80, blank=True)
    debates_since_previous_level = models.PositiveIntegerField(default=0)
    debates_since_previous_level_pending = models.BooleanField(default=False)
    shadow_debates_since_previous_level = models.PositiveIntegerField(default=0)
    cumulative_debates = models.PositiveIntegerField(default=0)
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["judge_profile__name", "level"]
        constraints = [
            models.UniqueConstraint(
                fields=["judge_profile", "level", "source_system"],
                name="unique_historical_accreditation_milestone",
            )
        ]
        indexes = [
            models.Index(fields=["source_system", "level"]),
            models.Index(fields=["achieved_on"]),
            models.Index(fields=["season", "level"]),
        ]

    def __str__(self):
        return f"{self.judge_profile} / {accreditation_level_label(self.level)}"

    def save(self, *args, **kwargs):
        """Keep ``season`` in step with ``achieved_on``.

        The achieved date is the only trustworthy season signal: a milestone may
        have no activity tournament at all (every accreditation granted inside
        the app is like that), and a tournament it does have may belong to a
        different league or even a different season.
        """
        season = Season.objects.for_date(self.achieved_on)
        if season is not None and season.pk != self.season_id:
            self.season = season
            update_fields = kwargs.get("update_fields")
            if update_fields is not None and "season" not in update_fields:
                kwargs["update_fields"] = list(update_fields) + ["season"]
        super().save(*args, **kwargs)


class JudgeActivityImportEvent(TimeStampedModel):
    STATUS_RECEIVED = "received"
    STATUS_IMPORTED = "imported"
    STATUS_REPLAYED = "replayed"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_RECEIVED, _("Prijaté")),
        (STATUS_IMPORTED, _("Importované")),
        (STATUS_REPLAYED, _("Duplicitné")),
        (STATUS_FAILED, _("Chyba")),
    ]

    idempotency_key = models.CharField(max_length=255, unique=True)
    source_system = models.CharField(max_length=80, blank=True)
    source_activity_id = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_RECEIVED
    )
    received_payload = models.JSONField(default=dict, blank=True)
    payload_hash = models.CharField(max_length=64, blank=True)
    error_message = models.TextField(blank=True)
    activity_tournament = models.ForeignKey(
        JudgeActivityTournament,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="imports",
    )

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["status", "updated_at"]),
            models.Index(fields=["source_system", "source_activity_id"]),
        ]

    def __str__(self):
        return f"{self.status}: {self.idempotency_key}"


class Complaint(TimeStampedModel):
    STATUS_OPEN = "open"
    STATUS_RESOLVED = "resolved"
    STATUS_DISMISSED = "dismissed"
    STATUS_CHOICES = [
        (STATUS_OPEN, _("Otvorená")),
        (STATUS_RESOLVED, _("Vyriešená")),
        (STATUS_DISMISSED, _("Zamietnutá")),
    ]

    judge_profile = models.ForeignKey(
        JudgeProfile, on_delete=models.CASCADE, related_name="complaints"
    )
    club = models.CharField(max_length=255)
    complaint_date = models.DateField()
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OPEN)

    class Meta:
        ordering = ["-complaint_date", "-created_at"]
        indexes = [
            models.Index(fields=["judge_profile", "complaint_date"]),
            models.Index(fields=["status", "complaint_date"]),
        ]

    def __str__(self):
        return f"{self.judge_profile} / {self.club} / {self.complaint_date}"


class AuditLog(models.Model):
    """Append-only record of who changed what.

    Rows are written by registry/audit.py and can be neither edited nor
    deleted through the ORM or the admin; the record of committee decisions
    must stay trustworthy.
    """

    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_entries",
    )
    # Kept even if the user account is later deleted.
    actor_label = models.CharField(max_length=255, blank=True)
    action = models.CharField(max_length=80, db_index=True)
    judge_profile = models.ForeignKey(
        JudgeProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_entries",
    )
    judge_label = models.CharField(max_length=255, blank=True)
    object_type = models.CharField(max_length=80, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    summary = models.TextField(blank=True)
    data = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = _("Záznam auditu")
        verbose_name_plural = _("Audit")
        indexes = [models.Index(fields=["judge_profile", "created_at"])]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.actor_label}: {self.action}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError("Audit entries cannot be changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Audit entries cannot be deleted.")


# Tournament results live in their own module; importing them here registers
# them with Django.
from .results_models import (  # noqa: E402,F401
    BreakCategory,
    BreakResult,
    Debate,
    DebateAdjudication,
    DebateTeam,
    Institution,
    Motion,
    ResultsImportEvent,
    Round,
    SeasonBreakSnapshot,
    SeasonBreaksImportEvent,
    SpeakerCategory,
    SpeakerStanding,
    Speech,
    Team,
    TeamMember,
    TeamStanding,
    TournamentAdjudicator,
)
