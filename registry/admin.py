from django.contrib import admin

from .models import (
    AccreditationCycle,
    AccreditationEvent,
    AccreditationProposal,
    AccreditationReviewCase,
    AssessorAuthorization,
    Complaint,
    Feedback,
    FeedbackAnswer,
    ImportEvent,
    JudgeProfile,
    Tournament,
    UserTwoFactorConfig,
)


class FeedbackAnswerInline(admin.TabularInline):
    model = FeedbackAnswer
    extra = 0
    readonly_fields = ["question_reference", "question_text", "answer_type", "raw_value", "normalized_value"]
    can_delete = False


@admin.register(JudgeProfile)
class JudgeProfileAdmin(admin.ModelAdmin):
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
    list_display = ["judge_profile", "action", "from_level", "to_level", "created_at"]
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
    list_display = ["name", "short_name", "season", "source_system", "tabbycat_id"]
    list_filter = ["season", "source_system"]
    search_fields = ["name", "short_name", "slug"]
    readonly_fields = ["created_at", "updated_at"]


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


@admin.register(UserTwoFactorConfig)
class UserTwoFactorConfigAdmin(admin.ModelAdmin):
    list_display = ["user", "enabled", "confirmed_at", "updated_at"]
    list_filter = ["enabled", "confirmed_at"]
    search_fields = ["user__username", "user__email"]
    readonly_fields = [
        "user",
        "secret",
        "confirmed_at",
        "last_verified_counter",
        "created_at",
        "updated_at",
    ]


@admin.register(Complaint)
class ComplaintAdmin(admin.ModelAdmin):
    list_display = ["judge_profile", "club", "complaint_date", "status", "updated_at"]
    list_filter = ["status", "complaint_date"]
    search_fields = ["judge_profile__name", "club", "description"]
    readonly_fields = ["created_at", "updated_at"]
