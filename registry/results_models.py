"""Tournament results imported from Tabbycat (docs/results-api.md).

Every row here belongs to one Tournament and is replaced as a whole when the
tournament is exported again. People are linked through Person (debaters) and
JudgeProfile/Person (adjudicators); those links survive re-imports because
the Tabbycat IDs are kept as PersonIdentifier rows.

Imported from registry/models.py so Django registers the models.
"""

from django.db import models
from django.utils.translation import gettext_lazy as _


class ResultsRow(models.Model):
    """Common fields: the owning tournament and the Tabbycat ID."""

    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="+"
    )
    source_id = models.BigIntegerField(null=True, blank=True)

    class Meta:
        abstract = True


class Institution(ResultsRow):
    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="institutions"
    )
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=40, blank=True)
    region = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _("Inštitúcia")
        verbose_name_plural = _("Inštitúcie")

    def __str__(self):
        return self.name


class BreakCategory(ResultsRow):
    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="break_categories"
    )
    slug = models.CharField(max_length=80, blank=True)
    name = models.CharField(max_length=100)
    is_general = models.BooleanField(default=True)
    break_size = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["tournament", "name"]

    def __str__(self):
        return self.name


class SpeakerCategory(ResultsRow):
    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="speaker_categories"
    )
    slug = models.CharField(max_length=80, blank=True)
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ["tournament", "name"]

    def __str__(self):
        return self.name


class Team(ResultsRow):
    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="teams"
    )
    name = models.CharField(max_length=255)
    short_name = models.CharField(max_length=80, blank=True)
    code_name = models.CharField(max_length=150, blank=True)
    institution = models.ForeignKey(
        Institution, on_delete=models.SET_NULL, null=True, blank=True, related_name="teams"
    )
    # The seasonbreaks.BreakTeam the team belongs to, to follow it over a season.
    season_team_source_id = models.BigIntegerField(null=True, blank=True)
    season_team_name = models.CharField(max_length=150, blank=True)
    break_categories = models.ManyToManyField(BreakCategory, blank=True, related_name="teams")

    class Meta:
        ordering = ["tournament", "name"]
        verbose_name = _("Tím")
        verbose_name_plural = _("Tímy")

    def __str__(self):
        return self.name


class TeamMember(ResultsRow):
    """A speaker of a team at one tournament."""

    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="team_members"
    )
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="members")
    person = models.ForeignKey(
        "registry.Person", on_delete=models.PROTECT, related_name="team_memberships"
    )
    name = models.CharField(max_length=255, help_text=_("Meno, ako bolo v Tabbycate."))
    anonymous = models.BooleanField(default=False)
    speaker_categories = models.ManyToManyField(SpeakerCategory, blank=True, related_name="members")

    class Meta:
        ordering = ["team", "name"]
        verbose_name = _("Rečník tímu")
        verbose_name_plural = _("Rečníci tímov")

    def __str__(self):
        return self.name


class TournamentAdjudicator(ResultsRow):
    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="adjudicators"
    )
    person = models.ForeignKey(
        "registry.Person", on_delete=models.PROTECT, related_name="adjudications"
    )
    name = models.CharField(max_length=255)
    institution = models.ForeignKey(
        Institution, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    anonymous = models.BooleanField(default=False)
    trainee = models.BooleanField(default=False)
    independent = models.BooleanField(default=False)
    adj_core = models.BooleanField(default=False)

    class Meta:
        ordering = ["tournament", "name"]

    def __str__(self):
        return self.name


class Round(ResultsRow):
    STAGE_PRELIMINARY = "preliminary"
    STAGE_ELIMINATION = "elimination"
    STAGE_CHOICES = [
        (STAGE_PRELIMINARY, _("Základné kolo")),
        (STAGE_ELIMINATION, _("Vyraďovacie kolo")),
    ]

    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="rounds"
    )
    seq = models.PositiveIntegerField()
    name = models.CharField(max_length=80)
    abbreviation = models.CharField(max_length=20, blank=True)
    stage = models.CharField(max_length=20, choices=STAGE_CHOICES)
    break_category = models.ForeignKey(
        BreakCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name="rounds"
    )
    silent = models.BooleanField(default=False)
    starts_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["tournament", "seq"]

    def __str__(self):
        return self.name


class Motion(ResultsRow):
    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="motions"
    )
    round = models.ForeignKey(Round, on_delete=models.CASCADE, related_name="motions")
    seq = models.PositiveIntegerField(default=1)
    reference = models.CharField(max_length=100, blank=True)
    text = models.TextField()
    info_slide = models.TextField(blank=True)

    class Meta:
        ordering = ["round", "seq"]
        verbose_name = _("Téza")
        verbose_name_plural = _("Tézy")

    def __str__(self):
        return self.reference or self.text[:60]


class Debate(ResultsRow):
    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="debates"
    )
    round = models.ForeignKey(Round, on_delete=models.CASCADE, related_name="debates")
    motion = models.ForeignKey(
        Motion, on_delete=models.SET_NULL, null=True, blank=True, related_name="debates"
    )
    forfeit = models.BooleanField(default=False)

    class Meta:
        ordering = ["round", "source_id"]


class DebateTeam(ResultsRow):
    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="debate_teams"
    )
    debate = models.ForeignKey(Debate, on_delete=models.CASCADE, related_name="sides")
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="debate_sides")
    # Tabbycat's DebateSide: 0, 1, … for the sides; -1 is a bye (no opponent).
    SIDE_BYE = -1
    side = models.SmallIntegerField()
    side_name = models.CharField(max_length=40, blank=True)
    win = models.BooleanField(null=True, blank=True)
    points = models.PositiveSmallIntegerField(null=True, blank=True)
    score = models.FloatField(null=True, blank=True)
    votes_given = models.PositiveSmallIntegerField(null=True, blank=True)
    votes_possible = models.PositiveSmallIntegerField(null=True, blank=True)
    cross_examination = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["debate", "side"]


class Speech(ResultsRow):
    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="speeches"
    )
    debate_team = models.ForeignKey(DebateTeam, on_delete=models.CASCADE, related_name="speeches")
    # The member may belong to another team when a swing speaker stepped in.
    member = models.ForeignKey(TeamMember, on_delete=models.CASCADE, related_name="speeches")
    position = models.PositiveSmallIntegerField()
    reply = models.BooleanField(default=False)
    score = models.FloatField(null=True, blank=True)
    rank = models.PositiveSmallIntegerField(null=True, blank=True)
    ghost = models.BooleanField(default=False)
    criteria = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["debate_team", "reply", "position"]


class DebateAdjudication(ResultsRow):
    ROLE_CHAIR = "chair"
    ROLE_PANELLIST = "panellist"
    ROLE_TRAINEE = "trainee"
    ROLE_CHOICES = [
        (ROLE_CHAIR, _("Predseda")),
        (ROLE_PANELLIST, _("Člen panelu")),
        (ROLE_TRAINEE, _("Shadow")),
    ]

    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="debate_adjudications"
    )
    debate = models.ForeignKey(Debate, on_delete=models.CASCADE, related_name="panel")
    adjudicator = models.ForeignKey(
        TournamentAdjudicator, on_delete=models.CASCADE, related_name="debates"
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)

    class Meta:
        ordering = ["debate", "role"]


class TeamStanding(ResultsRow):
    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="team_standings"
    )
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="standings")
    rank = models.PositiveIntegerField(null=True, blank=True)
    rank_tied = models.BooleanField(default=False)
    metrics = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["tournament", "rank"]


class SpeakerStanding(ResultsRow):
    KIND_SUBSTANTIVE = "substantive"
    KIND_REPLY = "reply"
    KIND_CHOICES = [(KIND_SUBSTANTIVE, _("Rečníci")), (KIND_REPLY, _("Repliky"))]

    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="speaker_standings"
    )
    member = models.ForeignKey(TeamMember, on_delete=models.CASCADE, related_name="standings")
    speaker_category = models.ForeignKey(
        SpeakerCategory, on_delete=models.CASCADE, null=True, blank=True, related_name="standings"
    )
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default=KIND_SUBSTANTIVE)
    rank = models.PositiveIntegerField(null=True, blank=True)
    rank_tied = models.BooleanField(default=False)
    metrics = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["tournament", "kind", "speaker_category", "rank"]


class BreakResult(ResultsRow):
    tournament = models.ForeignKey(
        "registry.Tournament", on_delete=models.CASCADE, related_name="break_results"
    )
    break_category = models.ForeignKey(BreakCategory, on_delete=models.CASCADE, related_name="results")
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="break_results")
    rank = models.PositiveIntegerField(null=True, blank=True)
    break_rank = models.PositiveIntegerField(null=True, blank=True)
    remark = models.CharField(max_length=10, blank=True)

    class Meta:
        ordering = ["break_category", "break_rank", "rank"]


class ResultsImportEvent(models.Model):
    """Import log for /api/v1/results/ (same shape as the other event logs)."""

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

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    idempotency_key = models.CharField(max_length=255, unique=True)
    source_system = models.CharField(max_length=80, blank=True)
    source_tournament_id = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_RECEIVED)
    received_payload = models.JSONField(default=dict, blank=True)
    payload_hash = models.CharField(max_length=64, blank=True)
    error_message = models.TextField(blank=True)
    tournament = models.ForeignKey(
        "registry.Tournament",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="results_imports",
    )

    class Meta:
        ordering = ["-updated_at"]
        indexes = [models.Index(fields=["status", "updated_at"])]

    def __str__(self):
        return f"{self.status}: {self.idempotency_key}"


class SeasonBreakSnapshot(models.Model):
    """A league season's published break standings, exactly as Tabbycat shows them.

    Tabbycat's seasonbreaks app computes the regional rankings (best N−1
    tournaments, quotas, manual advances) and publishes a frozen public
    snapshot. Databáza SDA stores that snapshot as sent and never recomputes
    it; /api/v1/season-breaks/ replaces it when Tabbycat publishes again.
    """

    created_at = models.DateTimeField(auto_now_add=True)
    imported_at = models.DateTimeField(auto_now=True)
    source_system = models.CharField(max_length=80)
    source_season_id = models.BigIntegerField()
    name = models.CharField(max_length=150)
    slug = models.CharField(max_length=100, blank=True)
    league_name = models.CharField(max_length=80)
    league_slug = models.CharField(max_length=80)
    season = models.CharField(max_length=20, db_index=True)
    published_at = models.DateTimeField(null=True, blank=True)
    snapshot = models.JSONField(default=dict, blank=True)
    idempotency_key = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-season", "league_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["source_system", "source_season_id"],
                name="unique_season_break_snapshot_source",
            )
        ]

    def __str__(self):
        return f"{self.league_name} {self.season}"

    @property
    def regions(self):
        return self.snapshot.get("regions") or []

    def region(self, region_id):
        return next((region for region in self.regions if region.get("id") == region_id), None)

    @property
    def show_global_ranking(self):
        return bool(self.snapshot.get("show_global_ranking"))

    @property
    def global_ranking(self):
        return self.snapshot.get("global_ranking") or []


class SeasonBreaksImportEvent(models.Model):
    """Import log for /api/v1/season-breaks/ (same shape as the other event logs)."""

    STATUS_RECEIVED = "received"
    STATUS_IMPORTED = "imported"
    STATUS_REPLAYED = "replayed"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = ResultsImportEvent.STATUS_CHOICES

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    idempotency_key = models.CharField(max_length=255, unique=True)
    source_system = models.CharField(max_length=80, blank=True)
    source_season_id = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_RECEIVED)
    received_payload = models.JSONField(default=dict, blank=True)
    payload_hash = models.CharField(max_length=64, blank=True)
    error_message = models.TextField(blank=True)
    snapshot = models.ForeignKey(
        SeasonBreakSnapshot,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="imports",
    )

    class Meta:
        ordering = ["-updated_at"]
        indexes = [models.Index(fields=["status", "updated_at"])]

    def __str__(self):
        return f"{self.status}: {self.idempotency_key}"
