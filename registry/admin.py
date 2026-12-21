from django import forms
from django.contrib import admin

from .models import (
    ResultsImportEvent,
    Team,
    TeamMember,
    Person,
    PersonEmail,
    PersonIdentifier,
    AuditLog,
    ActivityLeague,
    ActivityLeagueSeason,
    ActivitySeasonRegion,
    AdjudicatorAssessment,
    AccreditationCycle,
    AccreditationEvent,
    AccreditationProposal,
    AccreditationReviewCase,
    AccountVerificationChallenge,
    AssessorAuthorization,
    Complaint,
    Feedback,
    FeedbackAnswer,
    ImportEvent,
    JudgeAccreditationMilestone,
    JudgeActivityImportEvent,
    JudgeActivityRoundRecord,
    JudgeActivityStat,
    JudgeActivityTournament,
    JudgeProfile,
    JudgeProfileMergeAlias,
    JudgeProfileMergeIgnore,
    RegistrySiteSettings,
    TeamFeedback,
    Tournament,
    UserJudgeProfileClaim,
    UserPersonClaim,
    UserTwoFactorConfig,
    VerifiedEmailIdentity,
)
from . import audit
from .services import DECIDE_PERMISSION, increase_accreditation


class FeedbackAnswerInline(admin.TabularInline):
    model = FeedbackAnswer
    extra = 0
    readonly_fields = ["question_reference", "question_text", "answer_type", "raw_value", "normalized_value"]
    can_delete = False


class JudgeProfileAdminForm(forms.ModelForm):
    class Meta:
        model = JudgeProfile
        fields = "__all__"

    def clean_accreditation_level(self):
        level = self.cleaned_data["accreditation_level"]
        if self.instance.pk:
            current_level = JudgeProfile.objects.only("accreditation_level").get(
                pk=self.instance.pk
            ).accreditation_level
            if level != current_level and level != current_level + 1:
                raise forms.ValidationError(
                    "V administrácii je podporené iba zvýšenie o 1 stupeň. "
                    "Zníženie alebo väčší skok sprav cez stránku akreditácií."
                )
        return level


@admin.register(JudgeProfile)
class JudgeProfileAdmin(admin.ModelAdmin):
    form = JudgeProfileAdminForm
    list_display = [
        "name",
        "primary_email",
        "external_id",
        "accreditation_level",
        "accreditation_status",
        "active",
        "last_activity_at",
        "updated_at",
    ]
    list_filter = ["active", "accreditation_level", "accreditation_status"]
    search_fields = ["name", "primary_email", "external_id"]
    readonly_fields = [
        "public_id",
        "last_activity_at",
        "activity_baseline_at",
        "created_at",
        "updated_at",
    ]

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        # Raising a level or changing the status is a committee decision;
        # without the decide permission the admin may only look.
        if not request.user.has_perm(DECIDE_PERMISSION):
            fields += ["accreditation_level", "accreditation_status"]
        return fields

    def save_model(self, request, obj, form, change):
        if change and "accreditation_level" in form.changed_data:
            previous_level = JudgeProfile.objects.only("accreditation_level").get(
                pk=obj.pk
            ).accreditation_level
            obj.accreditation_level = previous_level
            super().save_model(request, obj, form, change)
            increase_accreditation(
                obj,
                user=request.user,
                note="Zvýšenie cez Django administráciu.",
            )
            return
        super().save_model(request, obj, form, change)


@admin.register(JudgeProfileMergeAlias)
class JudgeProfileMergeAliasAdmin(admin.ModelAdmin):
    list_display = [
        "source_name",
        "source_primary_email",
        "source_external_id",
        "target_profile",
        "created_at",
    ]
    search_fields = [
        "source_name",
        "source_primary_email",
        "source_external_id",
        "target_profile__name",
        "target_profile__primary_email",
    ]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(JudgeProfileMergeIgnore)
class JudgeProfileMergeIgnoreAdmin(admin.ModelAdmin):
    list_display = ["profile_a_name", "profile_b_name", "created_by", "created_at"]
    search_fields = ["profile_a_name", "profile_b_name", "note"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(AccreditationCycle)
class AccreditationCycleAdmin(admin.ModelAdmin):
    list_display = [
        "judge_profile",
        "start_level",
        "target_level",
        "started_at",
        "ended_at",
        "end_reason",
    ]
    list_filter = ["start_level", "target_level", "end_reason"]
    search_fields = ["judge_profile__name", "judge_profile__primary_email"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(AccreditationEvent)
class AccreditationEventAdmin(admin.ModelAdmin):
    """Accreditation history is evidence; it is never edited or deleted."""

    list_display = ["judge_profile", "action", "from_level", "to_level", "created_at"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    list_filter = ["action", "from_level", "to_level", "from_status", "to_status"]
    search_fields = ["judge_profile__name", "note"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(AccreditationProposal)
class AccreditationProposalAdmin(admin.ModelAdmin):
    list_display = [
        "judge_profile",
        "target_level",
        "status",
        "proposed_by",
        "decided_by",
        "proposed_at",
        "decided_at",
    ]
    list_filter = ["status", "target_level", "hidden_after_approval"]
    search_fields = [
        "judge_profile__name",
        "judge_profile__primary_email",
        "proposal_note",
        "decision_note",
    ]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(AccreditationReviewCase)
class AccreditationReviewCaseAdmin(admin.ModelAdmin):
    list_display = [
        "judge_profile",
        "kind",
        "status",
        "target_level",
        "opened_at",
        "decided_at",
    ]
    list_filter = ["kind", "status", "target_level"]
    search_fields = [
        "judge_profile__name",
        "judge_profile__primary_email",
        "opening_note",
        "decision_note",
    ]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(AssessorAuthorization)
class AssessorAuthorizationAdmin(admin.ModelAdmin):
    list_display = ["judge_profile", "target_level", "active", "updated_at"]
    list_filter = ["target_level", "active", "judge_profile__accreditation_level"]
    search_fields = ["judge_profile__name", "judge_profile__primary_email"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(Tournament)
class TournamentAdmin(admin.ModelAdmin):
    list_display = [
        "name",
        "short_name",
        "season_ref",
        "league_season",
        "source_system",
        "tabbycat_id",
    ]
    list_select_related = ["season_ref", "league_season__league"]
    list_filter = ["season_ref", "league_season", "source_system"]
    search_fields = ["name", "short_name", "slug"]
    readonly_fields = ["season", "source_season", "created_at", "updated_at"]

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "season_ref":
            kwargs["help_text"] = "Pri vybranej ligovej sezóne sa sezóna nastaví podľa nej."
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = [
        "judge_profile",
        "tournament",
        "source_feedback_id",
        "source_type",
        "adjudicator_assessment",
        "assessment_target_level",
        "assessment_expires_at",
        "assessment_counts_toward_accreditation",
        "ignored",
        "confirmed",
        "confirmed_at",
    ]
    list_filter = [
        "ignored",
        "confirmed",
        "source_type",
        "adjudicator_assessment",
        "assessment_target_level",
        "assessment_counts_toward_accreditation",
        "tournament__season",
    ]
    search_fields = [
        "judge_profile__name",
        "judge_profile__primary_email",
        "source_feedback_id",
        "idempotency_key",
        "source_display_name",
    ]
    readonly_fields = [
        "imported_at",
        "created_at",
        "updated_at",
        "raw_payload_hash",
        "assessment_expires_at",
        "assessment_target_level",
        "assessor_accreditation_level",
        "assessment_counts_toward_accreditation",
        "assessment_ineligibility_reason",
    ]
    inlines = [FeedbackAnswerInline]


class TypedFeedbackAdmin(FeedbackAdmin):
    source_type = None

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        return queryset.filter(source_type=self.source_type)

    def has_add_permission(self, request):
        return request.user.has_perm("registry.add_feedback")

    def has_change_permission(self, request, obj=None):
        return request.user.has_perm("registry.change_feedback")

    def has_delete_permission(self, request, obj=None):
        return request.user.has_perm("registry.delete_feedback")

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("registry.view_feedback") or self.has_change_permission(
            request, obj
        )


@admin.register(AdjudicatorAssessment)
class AdjudicatorAssessmentAdmin(TypedFeedbackAdmin):
    source_type = Feedback.SOURCE_ADJUDICATOR


@admin.register(TeamFeedback)
class TeamFeedbackAdmin(TypedFeedbackAdmin):
    source_type = Feedback.SOURCE_TEAM


@admin.register(FeedbackAnswer)
class FeedbackAnswerAdmin(admin.ModelAdmin):
    list_display = ["feedback", "question_reference", "answer_type"]
    search_fields = ["question_reference", "question_text", "feedback__judge_profile__name"]


@admin.register(ImportEvent)
class ImportEventAdmin(admin.ModelAdmin):
    list_display = ["idempotency_key", "status", "source_system", "source_feedback_id", "updated_at"]
    list_filter = ["status", "source_system"]
    search_fields = ["idempotency_key", "source_feedback_id", "error_message"]
    readonly_fields = [
        "idempotency_key",
        "source_system",
        "source_feedback_id",
        "status",
        "received_payload",
        "payload_hash",
        "error_message",
        "feedback",
        "created_at",
        "updated_at",
    ]


class JudgeActivityStatInline(admin.TabularInline):
    model = JudgeActivityStat
    extra = 0
    readonly_fields = [
        "judge_profile",
        "source_judge_profile_id",
        "local_adjudicator_id",
        "source_name",
        "source_email",
        "chair_count",
        "panellist_count",
        "unknown_count",
        "fsdl_count",
        "trainee_count",
        "total_count",
        "created_at",
        "updated_at",
    ]
    can_delete = False


@admin.register(JudgeActivityTournament)
class JudgeActivityTournamentAdmin(admin.ModelAdmin):
    list_display = [
        "tournament",
        "tournament__season_ref",
        "tournament__league_season",
        "tournament_short_name",
        "tournament_name",
        "source_system",
        "frozen_at",
        "updated_at",
    ]
    list_filter = [
        "tournament__league_season__league",
        "tournament__league_season",
        "tournament__region",
        "tournament__season_ref",
        "source_system",
        "tournament__is_fsdl",
        "counts_for_break",
    ]
    search_fields = [
        "tournament__season",
        "season_name",
        "tournament_name",
        "tournament_short_name",
        "tournament_slug",
    ]
    list_select_related = [
        "tournament__season_ref",
        "tournament__league_season__league",
    ]
    readonly_fields = [
        "season_slug",
        "season_name",
        "tournament_season",
        "league",
        "created_at",
        "updated_at",
    ]
    raw_id_fields = ["tournament"]
    inlines = [JudgeActivityStatInline]

    def has_add_permission(self, request):
        return False  # rows come from imports only


@admin.register(ActivityLeague)
class ActivityLeagueAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "updated_at"]
    search_fields = ["name", "slug"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(ActivityLeagueSeason)
class ActivityLeagueSeasonAdmin(admin.ModelAdmin):
    list_display = ["league", "name", "slug", "updated_at"]
    list_filter = ["league"]
    search_fields = ["league__name", "name", "slug"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(ActivitySeasonRegion)
class ActivitySeasonRegionAdmin(admin.ModelAdmin):
    list_display = ["season", "name", "slug", "updated_at"]
    list_filter = ["season__league", "season"]
    search_fields = ["season__league__name", "season__name", "name", "slug"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(JudgeActivityStat)
class JudgeActivityStatAdmin(admin.ModelAdmin):
    list_display = [
        "judge_profile",
        "activity_tournament",
        "chair_count",
        "panellist_count",
        "unknown_count",
        "fsdl_count",
        "trainee_count",
        "total_count",
    ]
    list_filter = ["activity_tournament__season_name", "activity_tournament__league", "activity_tournament__tournament__is_fsdl"]
    search_fields = [
        "judge_profile__name",
        "judge_profile__primary_email",
        "source_name",
        "source_email",
    ]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(JudgeActivityRoundRecord)
class JudgeActivityRoundRecordAdmin(admin.ModelAdmin):
    list_display = [
        "judge_profile",
        "activity_tournament",
        "round_number",
        "raw_value",
        "observed_level",
        "source_column_header",
    ]
    list_filter = ["raw_value", "observed_level", "activity_tournament__tournament__season"]
    search_fields = [
        "judge_profile__name",
        "activity_tournament__tournament_name",
        "activity_tournament__tournament_short_name",
        "source_column_header",
        "source_name",
    ]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(JudgeAccreditationMilestone)
class JudgeAccreditationMilestoneAdmin(admin.ModelAdmin):
    list_display = [
        "judge_profile",
        "level",
        "achieved_on",
        "activity_tournament",
        "debates_since_previous_level",
        "shadow_debates_since_previous_level",
        "cumulative_debates",
    ]
    list_filter = ["level", "source_system", "achieved_on"]
    search_fields = [
        "judge_profile__name",
        "judge_profile__primary_email",
        "activity_tournament__tournament_name",
        "activity_tournament__tournament_short_name",
        "source_code",
    ]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(JudgeActivityImportEvent)
class JudgeActivityImportEventAdmin(admin.ModelAdmin):
    list_display = ["idempotency_key", "status", "source_system", "source_activity_id", "updated_at"]
    list_filter = ["status", "source_system"]
    search_fields = ["idempotency_key", "source_activity_id", "error_message"]
    readonly_fields = [
        "idempotency_key",
        "source_system",
        "source_activity_id",
        "status",
        "received_payload",
        "payload_hash",
        "error_message",
        "activity_tournament",
        "created_at",
        "updated_at",
    ]


@admin.register(UserTwoFactorConfig)
class UserTwoFactorConfigAdmin(admin.ModelAdmin):
    list_display = ["user", "enabled", "confirmed_at", "locked_until", "updated_at"]
    list_filter = ["enabled", "confirmed_at"]
    search_fields = ["user__username", "user__email"]
    # The TOTP secret is the second factor itself; never show it.
    fields = [
        "user",
        "enabled",
        "confirmed_at",
        "failed_attempt_count",
        "locked_until",
        "created_at",
        "updated_at",
    ]
    readonly_fields = [
        "user",
        "enabled",
        "confirmed_at",
        "failed_attempt_count",
        "locked_until",
        "created_at",
        "updated_at",
    ]
    actions = ["reset_two_factor"]

    def has_add_permission(self, request):
        return False

    @admin.action(description="Resetovať 2FA (používateľ si ho nastaví znova)")
    def reset_two_factor(self, request, queryset):
        from .two_factor import generate_totp_secret

        count = 0
        for config in queryset:
            config.enabled = False
            config.secret = generate_totp_secret()
            config.confirmed_at = None
            config.last_verified_counter = None
            config.failed_attempt_count = 0
            config.locked_until = None
            config.save()
            audit.record(request.user, "two_factor.reset", summary=config.user.get_username())
            count += 1
        self.message_user(request, f"2FA resetované: {count}")


@admin.register(RegistrySiteSettings)
class RegistrySiteSettingsAdmin(admin.ModelAdmin):
    fields = ["registration_enabled", "debater_registration_enabled", "created_at", "updated_at"]
    readonly_fields = ["created_at", "updated_at"]

    def has_add_permission(self, request):
        return not RegistrySiteSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(VerifiedEmailIdentity)
class VerifiedEmailIdentityAdmin(admin.ModelAdmin):
    list_display = ["email", "user", "verified_at", "updated_at"]
    search_fields = ["email", "normalized_email", "user__username", "user__email"]
    readonly_fields = ["normalized_email", "verified_at", "created_at", "updated_at"]


@admin.register(UserJudgeProfileClaim)
class UserJudgeProfileClaimAdmin(admin.ModelAdmin):
    list_display = ["judge_profile", "user", "claimed_email", "claimed_at"]
    search_fields = [
        "judge_profile__name",
        "judge_profile__primary_email",
        "user__username",
        "user__email",
        "claimed_email",
    ]
    readonly_fields = ["claimed_at", "created_at", "updated_at"]


@admin.register(UserPersonClaim)
class UserPersonClaimAdmin(admin.ModelAdmin):
    list_display = ["person", "user", "claimed_email", "claimed_at"]
    search_fields = ["person__name", "user__username", "user__email", "claimed_email"]
    raw_id_fields = ["person", "user"]
    readonly_fields = ["claimed_at", "created_at", "updated_at"]


@admin.register(AccountVerificationChallenge)
class AccountVerificationChallengeAdmin(admin.ModelAdmin):
    list_display = ["purpose", "email", "user", "judge_profile", "person", "expires_at", "used_at"]
    list_filter = ["purpose", "used_at", "expires_at"]
    search_fields = ["email", "normalized_email", "user__username", "judge_profile__name"]
    readonly_fields = [
        "purpose",
        "email",
        "normalized_email",
        "token_hash",
        "expires_at",
        "used_at",
        "user",
        "judge_profile",
        "person",
        "created_at",
        "updated_at",
    ]

    def has_add_permission(self, request):
        return False


@admin.register(Complaint)
class ComplaintAdmin(admin.ModelAdmin):
    list_display = ["judge_profile", "club", "complaint_date", "status", "updated_at"]
    list_filter = ["status", "complaint_date"]
    search_fields = ["judge_profile__name", "club", "description"]
    readonly_fields = ["created_at", "updated_at"]


class ReadOnlyAdminMixin:
    """History models: visible in the admin, never edited or deleted there."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AuditLog)
class AuditLogAdmin(ReadOnlyAdminMixin, admin.ModelAdmin):
    list_display = ["created_at", "actor_label", "action", "judge_label", "summary"]
    list_filter = ["action"]
    search_fields = ["actor_label", "action", "judge_label", "summary", "object_id"]
    date_hierarchy = "created_at"


class PersonEmailInline(admin.TabularInline):
    model = PersonEmail
    extra = 0
    fields = ["email", "origin", "verified"]


class PersonIdentifierInline(admin.TabularInline):
    model = PersonIdentifier
    extra = 0
    fields = ["source_system", "kind", "value"]


@admin.register(Person)
class PersonAdmin(admin.ModelAdmin):
    list_display = ["name", "primary_email", "is_judge", "hide_name_publicly", "merged_into", "updated_at"]
    list_filter = ["hide_name_publicly"]
    search_fields = ["name", "normalized_name", "primary_email", "emails__normalized_email"]
    readonly_fields = ["public_id", "normalized_name", "merged_into", "created_at", "updated_at"]
    inlines = [PersonEmailInline, PersonIdentifierInline]

    @admin.display(boolean=True, description="Rozhodca")
    def is_judge(self, obj):
        return hasattr(obj, "judge_profile")


@admin.register(ResultsImportEvent)
class ResultsImportEventAdmin(ReadOnlyAdminMixin, admin.ModelAdmin):
    list_display = ["updated_at", "status", "source_tournament_id", "tournament", "idempotency_key"]
    list_filter = ["status"]
    search_fields = ["idempotency_key", "source_tournament_id", "error_message"]


class TeamMemberInline(admin.TabularInline):
    model = TeamMember
    extra = 0
    fields = ["name", "person", "anonymous"]
    readonly_fields = ["name", "person", "anonymous"]
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    """Imported teams; corrections are made in Tabbycat and re-exported."""

    list_display = ["name", "tournament", "institution", "season_team_name"]
    list_filter = ["tournament"]
    search_fields = ["name", "members__name"]
    readonly_fields = ["tournament", "source_id", "institution", "season_team_source_id"]
    inlines = [TeamMemberInline]
