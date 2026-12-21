"""What the committee's judges list knows about judges."""

# shortcut: views are filtered in Python over the annotated list (a few hundred judges); move to SQL past a few thousand.

from dataclasses import dataclass
from datetime import timedelta

from django.db.models import Case, Count, Exists, F, Min, OuterRef, Q, Subquery, Value, When
from django.utils.translation import gettext, ngettext

from .activity_counts import activity_stat_sum_subquery
from .domain import accreditation_policy as policy
from .models import (
    AccreditationProposal,
    AccreditationReviewCase,
    Feedback,
    JudgeActivityStat,
    JudgeProfile,
)

VIEW_KEYS = ("all", "propose", "pending", "review", "expiring", "inactive")
DECIDER_VIEWS = frozenset({"propose", "pending", "review"})
EXPIRY_WINDOW = timedelta(days=60)


@dataclass(frozen=True)
class AttentionState:
    key: str
    rank: int
    tone: str
    missing: int = 0
    target_level: int | None = None

    @property
    def label(self):
        if self.key == "suspended":
            return gettext("Pozastavená")
        if self.key == "pending":
            return gettext("Čaká na rozhodnutie")
        if self.key == "review":
            return gettext("Kontrola otvorená")
        if self.key == "must":
            return gettext("Treba zvýšiť")
        if self.key == "can":
            return gettext("Možno zvýšiť")
        if self.key == "missing":
            # Slovak's third form ("posudkov") comes with the translations.
            return ngettext(
                "Chýba %(n)s posudok", "Chýbajú %(n)s posudky", self.missing
            ) % {"n": self.missing}
        if self.key == "inactive":
            return gettext("Neaktívny")
        return ""

    @property
    def list_label(self):
        """What the judges list shows: only states the committee acts on (owner's call)."""
        return self.label if self.key in LIST_STATE_KEYS else ""


LIST_STATE_KEYS = frozenset({"suspended", "pending", "must", "can"})


def attention_state(
    *, active, level, suspended, pending_proposal, open_review, positive, negative, assessors
):
    """The one "Na riešenie" state of a judge: the first that applies wins."""
    if not active:
        return AttentionState("inactive", 6, "muted")
    if suspended:
        return AttentionState("suspended", 0, "bad")
    if pending_proposal:
        return AttentionState("pending", 1, "wait")
    if open_review:
        return AttentionState("review", 2, "wait")
    if level < policy.MAX_ACCREDITATION_LEVEL:
        rec = policy.recommendation(
            positive, assessors, policy.positive_ratio(positive, negative)
        )
        if rec == policy.RECOMMENDATION_MUST:
            return AttentionState("must", 3, "strong", target_level=level + 1)
        if rec == policy.RECOMMENDATION_CAN:
            return AttentionState("can", 4, "", target_level=level + 1)
        if (missing := policy.CAN_RECOMMEND.positive_count - positive) > 0:
            return AttentionState("missing", 5, "wait", missing=missing)
    return AttentionState("none", 7, "")


def worklist_queryset(*, now, season=""):
    """Judges annotated with everything the list shows; filters mirror
    accreditation_candidate_queryset in views.py."""
    active_filter = Q(
        feedbacks__source_type=Feedback.SOURCE_ADJUDICATOR,
        feedbacks__ignored=False,
        feedbacks__assessment_cycle__isnull=False,
        feedbacks__assessment_cycle__ended_at__isnull=True,
    )
    counting_filter = active_filter & Q(
        feedbacks__assessment_counts_toward_accreditation=True,
        feedbacks__assessment_expires_at__gt=now,
    )
    positive = Q(feedbacks__adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE)
    judge_stats = JudgeActivityStat.objects.filter(judge_profile=OuterRef("pk"))
    # shortcut: activity tournaments carry no date, so "latest" is the newest import; upgrade if a date is added.
    last_tournament = judge_stats.order_by("-activity_tournament_id").values(
        "activity_tournament__tournament_name"
    )[:1]
    queryset = JudgeProfile.objects.annotate(
        valid_positive=Count("feedbacks", filter=counting_filter & positive, distinct=True),
        valid_negative=Count(
            "feedbacks",
            filter=counting_filter
            & Q(feedbacks__adjudicator_assessment=Feedback.ASSESSMENT_NEGATIVE),
            distinct=True,
        ),
        valid_neutral=Count(
            "feedbacks",
            filter=active_filter
            & Q(
                feedbacks__adjudicator_assessment=Feedback.ASSESSMENT_NEUTRAL,
                feedbacks__assessment_expires_at__gt=now,
            ),
            distinct=True,
        ),
        assessor_count=Count(
            "feedbacks__source_judge_profile",
            filter=counting_filter & positive & Q(feedbacks__source_judge_profile__isnull=False),
            distinct=True,
        ),
        nearest_expiry=Min("feedbacks__assessment_expires_at", filter=counting_filter),
        has_pending_proposal=Exists(
            AccreditationProposal.objects.filter(
                judge_profile=OuterRef("pk"), status=AccreditationProposal.STATUS_PENDING
            )
        ),
        has_open_review=Exists(
            AccreditationReviewCase.objects.filter(
                judge_profile=OuterRef("pk"), status=AccreditationReviewCase.STATUS_OPEN
            )
        ),
        season_debates=activity_stat_sum_subquery(
            Case(
                When(activity_tournament__tournament__season=season, then=F("total_count")),
                default=Value(0),
            )
        )
        if season
        else Value(0),
        last_tournament_name=Subquery(last_tournament),
    )
    return queryset


def with_attention(judges):
    judges = list(judges)
    for judge in judges:
        judge.attention = attention_state(
            active=judge.active,
            level=judge.accreditation_level,
            suspended=judge.accreditation_status == JudgeProfile.ACCREDITATION_SUSPENDED,
            pending_proposal=judge.has_pending_proposal,
            open_review=judge.has_open_review,
            positive=judge.valid_positive,
            negative=judge.valid_negative,
            assessors=judge.assessor_count,
        )
        decided = judge.valid_positive + judge.valid_negative
        judge.positive_share = judge.valid_positive / decided if decided else None
        judge.share_is_low = (
            judge.positive_share is not None
            and judge.positive_share < policy.CAN_RECOMMEND.ratio
        )
    return judges


def in_view(judge, key, now):
    if key == "inactive":
        return not judge.active
    if key == "pending":
        return judge.has_pending_proposal
    if key == "review":
        return judge.has_open_review
    if not judge.active:
        return False
    if key == "propose":
        return judge.attention.key in ("must", "can")
    if key == "expiring":
        return judge.nearest_expiry is not None and judge.nearest_expiry <= now + EXPIRY_WINDOW
    return key == "all"


def view_counts(judges, now, *, can_decide):
    keys = [k for k in VIEW_KEYS if can_decide or k not in DECIDER_VIEWS]
    return {k: sum(in_view(j, k, now) for j in judges) for k in keys}
