from dataclasses import dataclass
from datetime import timedelta
import re
import unicodedata

from django.db import transaction
from django.db.models import Count, Max, Q
from django.db.models.deletion import ProtectedError
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from .activity_counts import activity_totals_for_judge_period
from .models import (
    ActivityLeague,
    ActivityLeagueSeason,
    ActivitySeasonRegion,
    AccreditationCycle,
    AccreditationEvent,
    AccreditationProposal,
    AccreditationReviewCase,
    AssessorAuthorization,
    Complaint,
    Feedback,
    FeedbackAnswer,
    JudgeAccreditationMilestone,
    JudgeActivityRoundRecord,
    JudgeActivityStat,
    JudgeProfile,
    JudgeProfileMergeAlias,
    JudgeProfileMergeIgnore,
    Season,
    UserJudgeProfileClaim,
)
from .seasons import season_name_for_date
from .domain import accreditation_policy as policy
from . import audit
from .api.errors import PayloadConflictError, PayloadValidationError  # noqa: F401
from .api.payload import (  # noqa: F401  (re-exported for importers)
    clean_int,
    clean_string,
    parse_payload_datetime,
    payload_hash,
    sanitize_value,
)


@dataclass
class ActivityDeactivationCandidate:
    judge: JudgeProfile
    reference_at: object
    reference_reason: str
    due_at: object
    limit_days: int


@dataclass
class DuplicateProfileSuggestion:
    source: JudgeProfile
    target: JudgeProfile
    confidence: str
    score: int
    reasons: list[str]
    default_selected: bool
    pair_key: str

    @property
    def has_activity_stats(self):
        return (
            getattr(self.source, "merge_activity_total", 0)
            or getattr(self.target, "merge_activity_total", 0)
        )

    @property
    def value(self):
        return f"{self.source.public_id}:{self.target.public_id}"


@dataclass
class LeftoverProfile:
    judge: JudgeProfile
    target_public_id: str
    blockers: list[str]


MERGED_INTO_RE = re.compile(r"Merged into ([0-9a-fA-F-]{36})")


ACTIVITY_LEAGUE_ALIASES = {
    "sdl": "SDL",
    "slovak debate league": "SDL",
    "jdl": "JDL 2. kat",
    "junior debate league": "JDL 2. kat",
}


ASSESSMENT_VALUE_MAP = {
    "pozitívny": Feedback.ASSESSMENT_POSITIVE,
    "pozitivny": Feedback.ASSESSMENT_POSITIVE,
    "positive": Feedback.ASSESSMENT_POSITIVE,
    "neutrálny": Feedback.ASSESSMENT_NEUTRAL,
    "neutralny": Feedback.ASSESSMENT_NEUTRAL,
    "neutral": Feedback.ASSESSMENT_NEUTRAL,
    "negatívny": Feedback.ASSESSMENT_NEGATIVE,
    "negativny": Feedback.ASSESSMENT_NEGATIVE,
    "negative": Feedback.ASSESSMENT_NEGATIVE,
}


def derive_season(created_at):
    """Season label for a tournament that arrived without one."""
    if not created_at:
        return ""
    return season_name_for_date(created_at)


def normalize_email(value):
    return str(value or "").strip().casefold()


def normalize_lookup_text(value):
    return " ".join(str(value or "").strip().casefold().split())


def judge_email_values(judge):
    emails = []
    if judge.primary_email:
        emails.append(judge.primary_email)
    emails.extend(judge.additional_emails or [])
    seen = set()
    cleaned = []
    for email in emails:
        key = normalize_email(email)
        if key and key not in seen:
            seen.add(key)
            cleaned.append(email)
    return cleaned


def judge_email_keys(judge):
    return [normalize_email(email) for email in judge_email_values(judge)]


def find_profiles_by_emails(emails, exclude_pk=None):
    keys = {key for key in (normalize_email(email) for email in emails) if key}
    if not keys:
        return []
    queryset = JudgeProfile.objects.only(
        "public_id", "name", "primary_email", "additional_emails"
    )
    if exclude_pk:
        queryset = queryset.exclude(pk=exclude_pk)
    matches = []
    for judge in queryset:
        matched = keys.intersection(judge_email_keys(judge))
        if matched:
            matches.append((judge, sorted(matched)))
    return matches


def normalize_person_name(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = re.sub(r"[^0-9A-Za-z]+", " ", text.casefold())
    return " ".join(text.split())


def name_tokens(value):
    return [token for token in normalize_person_name(value).split() if token]


def surname_key(value):
    tokens = name_tokens(value)
    if len(tokens) < 2:
        return ""
    surname = tokens[-1]
    return surname if len(surname) >= 3 else ""


def duplicate_pair_key(first, second):
    public_ids = sorted([str(first.public_id), str(second.public_id)])
    return ":".join(public_ids)


def profile_merge_rank(judge):
    total_records = (
        getattr(judge, "merge_received_count", 0)
        + getattr(judge, "merge_given_count", 0)
        + getattr(judge, "merge_activity_stat_count", 0)
        + getattr(judge, "merge_event_count", 0)
        + getattr(judge, "merge_complaint_count", 0)
    )
    has_identity = bool(judge.primary_email or judge.external_id)
    created_at = judge.created_at or timezone.now()
    return (
        1 if judge.active else 0,
        total_records,
        judge.accreditation_level,
        1 if has_identity else 0,
        -created_at.timestamp(),
        -judge.pk,
    )


def choose_merge_target(first, second):
    if profile_merge_rank(first) >= profile_merge_rank(second):
        return first, second
    return second, first


def resolve_merged_judge_profile(judge, cache=None):
    if judge is None or judge.active:
        return judge
    cache = cache if cache is not None else {}
    seen = set()
    current = judge
    while current is not None and not current.active:
        if current.pk in seen:
            return judge
        seen.add(current.pk)
        match = MERGED_INTO_RE.search(current.notes or "")
        if not match:
            return current
        public_id = match.group(1)
        if public_id in cache:
            next_judge = cache[public_id]
        else:
            next_judge = JudgeProfile.objects.filter(public_id=public_id).first()
            cache[public_id] = next_judge
        if next_judge is None or next_judge.pk == current.pk:
            return current
        current = next_judge
    return current or judge


def feedback_activity_datetime(feedback):
    return feedback.source_created_at or feedback.confirmed_at or feedback.created_at


def update_judge_activity(judge, activity_at=None, activate=True):
    if judge is None or activity_at is None:
        return judge
    changed_fields = []
    if activate and not judge.active:
        judge.active = True
        changed_fields.append("active")
    if judge.last_activity_at is None or activity_at > judge.last_activity_at:
        judge.last_activity_at = activity_at
        changed_fields.append("last_activity_at")
    if changed_fields:
        judge.save(update_fields=[*changed_fields, "updated_at"])
    return judge


def record_feedback_activity(feedback):
    if feedback is None:
        return
    if feedback.ignored and feedback.source_type != Feedback.SOURCE_ADJUDICATOR:
        return
    activity_at = feedback_activity_datetime(feedback)
    update_judge_activity(feedback.judge_profile, activity_at)
    if (
        feedback.source_type == Feedback.SOURCE_ADJUDICATOR
        and feedback.source_judge_profile_id
    ):
        update_judge_activity(feedback.source_judge_profile, activity_at)


def calculate_judge_last_activity(judge):
    activity_expr = Coalesce("source_created_at", "confirmed_at", "created_at")
    received_at = (
        Feedback.objects.filter(judge_profile=judge)
        .filter(Q(ignored=False) | Q(source_type=Feedback.SOURCE_ADJUDICATOR))
        .annotate(activity_at=activity_expr)
        .aggregate(last_activity=Max("activity_at"))["last_activity"]
    )
    given_at = (
        Feedback.objects.filter(
            source_type=Feedback.SOURCE_ADJUDICATOR,
            source_judge_profile=judge,
        )
        .annotate(activity_at=activity_expr)
        .aggregate(last_activity=Max("activity_at"))["last_activity"]
    )
    activity_stats = judge.activity_stats.aggregate(
        frozen_at=Max("activity_tournament__frozen_at"),
        updated_at=Max("activity_tournament__updated_at"),
    )
    candidates = [
        value
        for value in [
            received_at,
            given_at,
            activity_stats["frozen_at"],
            activity_stats["updated_at"],
        ]
        if value is not None
    ]
    return max(candidates) if candidates else None


def judge_activity_reference(judge):
    candidates = []
    if judge.last_activity_at:
        candidates.append((judge.last_activity_at, gettext_noop("posledná aktivita")))
    if judge.activity_baseline_at:
        candidates.append(
            (judge.activity_baseline_at, gettext_noop("manuálna aktivácia"))
        )
    if candidates:
        return max(candidates, key=lambda item: item[0])
    return judge.created_at, gettext_noop("vytvorenie profilu")


def judge_inactivity_limit_days(judge):
    return 365 if judge.accreditation_level == 0 else 730


def judge_deactivation_due_at(judge):
    reference_at, _reason = judge_activity_reference(judge)
    return reference_at + timedelta(days=judge_inactivity_limit_days(judge))


def automatic_deactivation_candidates(at=None):
    at = at or timezone.now()
    candidates = []
    for judge in JudgeProfile.objects.filter(active=True).order_by("name", "primary_email"):
        reference_at, reference_reason = judge_activity_reference(judge)
        limit_days = judge_inactivity_limit_days(judge)
        due_at = reference_at + timedelta(days=limit_days)
        if due_at <= at:
            candidates.append(
                ActivityDeactivationCandidate(
                    judge=judge,
                    reference_at=reference_at,
                    reference_reason=gettext(reference_reason),
                    due_at=due_at,
                    limit_days=limit_days,
                )
            )
    candidates.sort(key=lambda candidate: (candidate.due_at, candidate.judge.name))
    return candidates


@transaction.atomic
def deactivate_inactive_judges(commit=False, user=None, at=None):
    at = at or timezone.now()
    candidates = automatic_deactivation_candidates(at)
    if not commit:
        return candidates

    candidate_ids = [candidate.judge.pk for candidate in candidates]
    locked_judges = {
        judge.pk: judge
        for judge in JudgeProfile.objects.select_for_update().filter(
            pk__in=candidate_ids,
            active=True,
        )
    }
    deactivated = []
    for candidate in candidates:
        judge = locked_judges.get(candidate.judge.pk)
        if judge is None:
            continue
        reference_at, reference_reason = judge_activity_reference(judge)
        due_at = reference_at + timedelta(days=judge_inactivity_limit_days(judge))
        if due_at > at:
            continue
        judge.active = False
        judge.save(update_fields=["active", "updated_at"])
        AccreditationEvent.objects.create(
            judge_profile=judge,
            action=AccreditationEvent.ACTION_NOTE,
            note=(
                "Automatická deaktivácia pre neaktivitu. "
                f"Referenčný dátum: {reference_at.date().isoformat()} "
                f"({reference_reason}), lehota: {judge_inactivity_limit_days(judge)} dní."
            ),
            created_by=user if getattr(user, "is_authenticated", False) else None,
        )
        candidate.judge = judge
        candidate.reference_at = reference_at
        candidate.reference_reason = gettext(reference_reason)
        candidate.due_at = due_at
        deactivated.append(candidate)
    return deactivated


def normalize_assessment_value(value):
    if value in ("", None):
        return ""
    if not isinstance(value, str):
        return ""
    key = value.strip().casefold()
    return ASSESSMENT_VALUE_MAP.get(key, "")


def assessment_expiry_from(source_created_at):
    if not source_created_at:
        return None
    return source_created_at + timedelta(days=policy.ASSESSMENT_VALIDITY_DAYS)


def get_or_create_current_cycle(judge, started_at=None):
    cycle = judge.accreditation_cycles.filter(ended_at__isnull=True).first()
    if cycle:
        target_level = judge.next_accreditation_level
        changed = []
        if cycle.start_level != judge.accreditation_level:
            cycle.start_level = judge.accreditation_level
            changed.append("start_level")
        if cycle.target_level != target_level:
            cycle.target_level = target_level
            changed.append("target_level")
        if changed:
            changed.append("updated_at")
            cycle.save(update_fields=changed)
        return cycle
    target_level = judge.next_accreditation_level
    return AccreditationCycle.objects.create(
        judge_profile=judge,
        start_level=judge.accreditation_level,
        target_level=target_level,
        started_at=started_at or timezone.now(),
    )


def assessor_is_authorized_for_target(source_judge, target_level):
    if source_judge is None or target_level is None:
        return False
    return AssessorAuthorization.objects.filter(
        judge_profile=source_judge,
        target_level=target_level,
        active=True,
    ).exists()


def build_assessment_metadata(judge, source_judge, source_type, assessment, source_created_at, ignored):
    if source_type != Feedback.SOURCE_ADJUDICATOR:
        return {
            "assessment_expires_at": None,
            "assessment_cycle": None,
            "assessment_target_level": None,
            "assessor_accreditation_level": 0,
            "assessment_counts_toward_accreditation": False,
            "assessment_ineligibility_reason": "",
        }

    cycle = get_or_create_current_cycle(judge, started_at=source_created_at)
    target_level = judge.next_accreditation_level
    assessor_level = source_judge.accreditation_level if source_judge else 0
    expires_at = assessment_expiry_from(source_created_at)
    counts = True
    reason = ""

    if ignored:
        counts = False
        reason = "ignored"
    elif target_level is None:
        counts = False
        reason = "max accreditation level"
    elif assessment == Feedback.ASSESSMENT_NEUTRAL:
        counts = False
        reason = "neutral assessment"
    elif not assessment:
        counts = False
        reason = "missing assessment result"
    elif expires_at is None:
        counts = False
        reason = "missing source created_at"
    elif source_judge is None:
        counts = False
        reason = "missing assessor profile"
    elif not assessor_is_authorized_for_target(source_judge, target_level):
        counts = False
        reason = "assessor is not authorized for target level"
    elif expires_at and expires_at <= timezone.now():
        counts = False
        reason = "expired"

    return {
        "assessment_expires_at": expires_at,
        "assessment_cycle": cycle,
        "assessment_target_level": target_level,
        "assessor_accreditation_level": assessor_level,
        "assessment_counts_toward_accreditation": counts,
        "assessment_ineligibility_reason": reason,
    }


def replace_answers(feedback, answers):
    if not isinstance(answers, list):
        raise PayloadValidationError("Chýba zoznam odpovedí alebo zoznam nie je platný.")

    FeedbackAnswer.objects.filter(feedback=feedback).delete()
    answer_objects = []
    seen_references = set()
    for answer in answers:
        if not isinstance(answer, dict):
            raise PayloadValidationError("Neplatná položka odpovede.")
        question_reference = clean_string(
            answer.get("question_reference"), "answers.question_reference", 160
        )
        if question_reference:
            if question_reference in seen_references:
                raise PayloadValidationError(
                    f"Duplicitný odkaz otázky v odpovedi: {question_reference}"
                )
            seen_references.add(question_reference)
        answer_objects.append(
            FeedbackAnswer(
                feedback=feedback,
                question_reference=question_reference,
                question_text=str(answer.get("question_text") or ""),
                answer_type=clean_string(
                    answer.get("answer_type"), "answers.answer_type", 80
                ),
                raw_value=sanitize_value(answer.get("raw_value")),
                normalized_value=sanitize_value(answer.get("value")),
            )
        )
    FeedbackAnswer.objects.bulk_create(answer_objects)


def activity_league_from_payload(league_name="", league_slug=""):
    if league_slug:
        league = ActivityLeague.objects.filter(slug__iexact=league_slug).first()
        if league is not None:
            return league
    if league_name:
        league = ActivityLeague.objects.filter(name__iexact=league_name).first()
        if league is not None:
            return league
        alias = ACTIVITY_LEAGUE_ALIASES.get(normalize_lookup_text(league_name))
        if alias:
            return ActivityLeague.objects.filter(name__iexact=alias).first()
    return None


def assign_activity_catalog_if_known(
    tournament,
    *,
    league_name,
    season_name,
    league_slug="",
    region_name="",
    region_slug="",
):
    if tournament.activity_season_id or not season_name or not (league_name or league_slug):
        return False
    league = activity_league_from_payload(league_name=league_name, league_slug=league_slug)
    if league is None:
        return False
    season = ActivityLeagueSeason.objects.filter(
        league=league,
        name__iexact=season_name,
    ).first()
    if season is None:
        return False

    region = None
    if region_slug:
        region = ActivitySeasonRegion.objects.filter(
            season=season,
            slug__iexact=region_slug,
        ).first()
    if region is None and region_name:
        region = ActivitySeasonRegion.objects.filter(
            season=season,
            name__iexact=region_name,
        ).first()
    tournament.activity_season = season
    tournament.activity_region = region
    tournament.save(update_fields=["activity_season", "activity_region", "updated_at"])
    return True


def active_assessment_queryset(judge, at=None):
    at = at or timezone.now()
    cycle = judge.accreditation_cycles.filter(ended_at__isnull=True).first()
    if cycle is None:
        return Feedback.objects.none()
    return judge.feedbacks.filter(
        source_type=Feedback.SOURCE_ADJUDICATOR,
        ignored=False,
        assessment_cycle=cycle,
        assessment_counts_toward_accreditation=True,
        assessment_expires_at__gt=at,
    )


def accreditation_summary(judge, at=None):
    at = at or timezone.now()
    cycle = get_or_create_current_cycle(judge)
    active = active_assessment_queryset(judge, at)
    positive = active.filter(adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE)
    negative = active.filter(adjudicator_assessment=Feedback.ASSESSMENT_NEGATIVE)
    positive_count = positive.count()
    negative_count = negative.count()
    assessor_count = positive.exclude(source_judge_profile__isnull=True).values(
        "source_judge_profile"
    ).distinct().count()
    ratio = policy.positive_ratio(positive_count, negative_count)
    recommendation = policy.recommendation(positive_count, assessor_count, ratio)
    complaints = recent_complaints_queryset(judge, at)
    complaint_count = complaints.count()
    complaint_club_count = complaints.values("club").distinct().count()
    complaint_should_review, complaint_must_review = policy.complaint_review(
        complaint_count, complaint_club_count
    )
    return {
        "cycle": cycle,
        "active_assessments": active,
        "positive_count": positive_count,
        "negative_count": negative_count,
        "neutral_count": judge.feedbacks.filter(
            source_type=Feedback.SOURCE_ADJUDICATOR,
            ignored=False,
            assessment_cycle=cycle,
            adjudicator_assessment=Feedback.ASSESSMENT_NEUTRAL,
        ).count(),
        "assessor_count": assessor_count,
        "ratio": ratio,
        "can_recommend": recommendation != policy.RECOMMENDATION_NONE,
        "must_recommend": recommendation == policy.RECOMMENDATION_MUST,
        "complaint_count": complaint_count,
        "complaint_club_count": complaint_club_count,
        "complaint_should_review": complaint_should_review,
        "complaint_must_review": complaint_must_review,
    }


def recent_complaints_queryset(judge, at=None):
    at = at or timezone.now()
    since = at.date() - timedelta(days=365)
    return judge.complaints.exclude(status=Complaint.STATUS_DISMISSED).filter(
        complaint_date__gte=since
    )


def feedback_counting_status(feedback, at=None):
    at = at or timezone.now()
    if feedback.source_type != Feedback.SOURCE_ADJUDICATOR:
        return False, ""
    if feedback.ignored:
        return False, "Ignored"
    if feedback.assessment_cycle_id and feedback.assessment_cycle.ended_at:
        return False, "Archivovaný cyklus"
    if feedback.assessment_expires_at and feedback.assessment_expires_at <= at:
        return False, "Expirovaný"
    if not feedback.assessment_counts_toward_accreditation:
        return False, feedback.assessment_ineligibility_reason or "Neráta sa"
    return True, "Ráta sa"


def annotated_merge_profiles():
    return JudgeProfile.objects.prefetch_related("activity_stats").annotate(
        merge_received_count=Count("feedbacks", distinct=True),
        merge_given_count=Count("feedbacks_given", distinct=True),
        merge_activity_stat_count=Count("activity_stats", distinct=True),
        merge_event_count=Count("accreditation_events", distinct=True),
        merge_complaint_count=Count("complaints", distinct=True),
    ).order_by("name", "primary_email")


def add_duplicate_candidate(candidates, first, second, confidence, score, reasons):
    pair_key = duplicate_pair_key(first, second)
    target, source = choose_merge_target(first, second)
    confidence_rank = {"high": 3, "medium": 2, "low": 1}
    existing = candidates.get(pair_key)
    next_candidate = DuplicateProfileSuggestion(
        source=source,
        target=target,
        confidence=confidence,
        score=score,
        reasons=sorted(set(reasons)),
        default_selected=confidence in {"high", "medium"},
        pair_key=pair_key,
    )
    if existing is None:
        candidates[pair_key] = next_candidate
        return
    existing_rank = confidence_rank.get(existing.confidence, 0)
    next_rank = confidence_rank.get(confidence, 0)
    if (next_rank, score) > (existing_rank, existing.score):
        candidates[pair_key] = next_candidate
    else:
        existing.reasons = sorted(set(existing.reasons + reasons))


def duplicate_profile_suggestions(include_ignored=False):
    judges = list(annotated_merge_profiles())
    for judge in judges:
        judge.merge_activity_total = sum(
            stat.total_count for stat in judge.activity_stats.all()
        )
    profile_public_ids = {str(judge.public_id) for judge in judges}
    alias_pair_keys = {
        ":".join(sorted([str(alias.source_public_id), str(alias.target_profile.public_id)]))
        for alias in JudgeProfileMergeAlias.objects.select_related("target_profile")
        if str(alias.source_public_id) in profile_public_ids
        and str(alias.target_profile.public_id) in profile_public_ids
    }
    ignored_keys = set()
    if not include_ignored:
        ignored_keys = set(JudgeProfileMergeIgnore.objects.values_list("pair_key", flat=True))
    candidates = {}

    def add_group(group, confidence, score, reason):
        group = list(group)
        for index, first in enumerate(group):
            for second in group[index + 1 :]:
                pair_key = duplicate_pair_key(first, second)
                if pair_key in ignored_keys:
                    continue
                add_duplicate_candidate(
                    candidates,
                    first,
                    second,
                    confidence,
                    score,
                    [reason],
                )

    email_groups = {}
    external_id_groups = {}
    normalized_name_groups = {}
    surname_groups = {}

    for judge in judges:
        for email_key in judge_email_keys(judge):
            email_groups.setdefault(email_key, []).append(judge)
        external_id = str(judge.external_id or "").strip().casefold()
        if external_id:
            external_id_groups.setdefault(external_id, []).append(judge)
        normalized_name = normalize_person_name(judge.name)
        if normalized_name:
            normalized_name_groups.setdefault(normalized_name, []).append(judge)
        surname = surname_key(judge.name)
        if surname:
            surname_groups.setdefault(surname, []).append(judge)

    for group in email_groups.values():
        add_group(group, "high", 100, gettext("rovnaký email"))

    for group in external_id_groups.values():
        add_group(group, "high", 100, gettext("rovnaké externé ID"))

    for pair_key in alias_pair_keys - ignored_keys:
        source_public_id, target_public_id = pair_key.split(":", 1)
        first = next(
            (judge for judge in judges if str(judge.public_id) == source_public_id),
            None,
        )
        second = next(
            (judge for judge in judges if str(judge.public_id) == target_public_id),
            None,
        )
        if first and second:
            add_duplicate_candidate(
                candidates,
                first,
                second,
                "high",
                100,
                [gettext("existujúci merge alias")],
            )

    for group in normalized_name_groups.values():
        add_group(group, "medium", 90, gettext("rovnaké meno po odstránení diakritiky"))

    for group in surname_groups.values():
        add_group(group, "low", 70, gettext("rovnaké priezvisko"))

    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(
        candidates.values(),
        key=lambda candidate: (
            order.get(candidate.confidence, 99),
            -candidate.score,
            candidate.target.name,
            candidate.source.name,
        ),
    )


def create_merge_alias(source, target, user=None, reason=""):
    emails = judge_email_values(source)
    email_keys = [normalize_email(email) for email in emails]
    alias, _ = JudgeProfileMergeAlias.objects.update_or_create(
        source_public_id=source.public_id,
        defaults={
            "target_profile": target,
            "source_name": source.name,
            "source_primary_email": source.primary_email,
            "source_additional_emails": list(source.additional_emails or []),
            "source_email_keys": email_keys,
            "source_external_id": source.external_id or "",
            "reason": reason,
            "created_by": user if getattr(user, "is_authenticated", False) else None,
        },
    )
    return alias


def merge_activity_stats(source, target):
    moved = 0
    merged = 0
    for stat in list(source.activity_stats.select_for_update().select_related("activity_tournament")):
        target_stat = JudgeActivityStat.objects.filter(
            activity_tournament=stat.activity_tournament,
            judge_profile=target,
        ).first()
        if target_stat:
            target_stat.chair_count += stat.chair_count
            target_stat.panellist_count += stat.panellist_count
            target_stat.unknown_count += stat.unknown_count
            target_stat.fsdl_count += stat.fsdl_count
            target_stat.trainee_count += stat.trainee_count
            target_stat.attendance_count += stat.attendance_count
            target_stat.total_count += stat.total_count
            target_stat.save(
                update_fields=[
                    "chair_count",
                    "panellist_count",
                    "unknown_count",
                    "fsdl_count",
                    "trainee_count",
                    "attendance_count",
                    "total_count",
                    "updated_at",
                ]
            )
            stat.delete()
            merged += 1
        else:
            stat.judge_profile = target
            stat.save(update_fields=["judge_profile", "updated_at"])
            moved += 1
    return moved, merged


def merge_historical_activity_details(source, target):
    JudgeActivityRoundRecord.objects.filter(judge_profile=source).update(judge_profile=target)
    for milestone in list(source.historical_accreditation_milestones.all()):
        conflict = JudgeAccreditationMilestone.objects.filter(
            judge_profile=target,
            level=milestone.level,
            source_system=milestone.source_system,
        ).first()
        if conflict:
            if milestone.achieved_on < conflict.achieved_on:
                conflict.achieved_on = milestone.achieved_on
                conflict.activity_tournament = milestone.activity_tournament
                conflict.source_code = milestone.source_code
                conflict.debates_since_previous_level = milestone.debates_since_previous_level
                conflict.shadow_debates_since_previous_level = (
                    milestone.shadow_debates_since_previous_level
                )
                conflict.cumulative_debates = milestone.cumulative_debates
                conflict.note = milestone.note
                conflict.save(
                    update_fields=[
                        "achieved_on",
                        "activity_tournament",
                        "source_code",
                        "debates_since_previous_level",
                        "shadow_debates_since_previous_level",
                        "cumulative_debates",
                        "note",
                        "updated_at",
                    ]
                )
            milestone.delete()
        else:
            milestone.judge_profile = target
            milestone.save(update_fields=["judge_profile", "updated_at"])


def merge_review_cases(source, target, user=None):
    moved = 0
    skipped = 0
    now = timezone.now()
    for review_case in list(source.accreditation_review_cases.all()):
        conflict = (
            review_case.status == AccreditationReviewCase.STATUS_OPEN
            and AccreditationReviewCase.objects.filter(
                judge_profile=target,
                kind=review_case.kind,
                target_level=review_case.target_level,
                status=AccreditationReviewCase.STATUS_OPEN,
            ).exists()
        )
        if conflict:
            review_case.status = AccreditationReviewCase.STATUS_CANCELLED
            review_case.decided_at = now
            review_case.decided_by = user if getattr(user, "is_authenticated", False) else None
            review_case.decision_note = (
                review_case.decision_note
                + f"\nZrušené pri merge do {target.public_id} ({target.name}), "
                + "pretože cieľový profil už má otvorený rovnaký review case."
            ).strip()
            skipped += 1
        review_case.judge_profile = target
        review_case.save(
            update_fields=[
                "judge_profile",
                "status",
                "decided_at",
                "decided_by",
                "decision_note",
                "updated_at",
            ]
        )
        moved += 1
    return moved, skipped


def cleanup_empty_cycles(judge):
    for cycle in list(judge.accreditation_cycles.all()):
        if not cycle.feedbacks.exists() and not cycle.events.exists():
            cycle.delete()


def judge_delete_blockers(judge):
    cleanup_empty_cycles(judge)
    checks = [
        (gettext("prijaté feedbacky/posudky"), judge.feedbacks),
        (gettext("udelené posudky"), judge.feedbacks_given),
        (gettext("akreditačné cykly"), judge.accreditation_cycles),
        (gettext("história akreditácie"), judge.accreditation_events),
        (gettext("sťažnosti"), judge.complaints),
        (gettext("návrhy akreditácie"), judge.accreditation_proposals),
        (gettext("review cases"), judge.accreditation_review_cases),
        (gettext("oprávnenia posudzovania"), judge.assessor_authorizations),
        (gettext("odrozhodované debaty"), judge.activity_stats),
    ]
    blockers = []
    for label, manager in checks:
        count = manager.count()
        if count:
            blockers.append(f"{label}: {count}")
    if UserJudgeProfileClaim.objects.filter(judge_profile=judge).exists():
        blockers.append(gettext("prepojený používateľský účet"))
    return blockers


def try_delete_merged_source(source):
    blockers = judge_delete_blockers(source)
    if blockers:
        return False, ", ".join(blockers)
    try:
        source.delete()
    except ProtectedError as exc:
        return False, str(exc)
    return True, ""


def delete_leftover_merged_profile(judge, user=None):
    if not JudgeProfileMergeAlias.objects.filter(source_public_id=judge.public_id).exists():
        match = MERGED_INTO_RE.search(judge.notes or "")
        if match:
            target = JudgeProfile.objects.filter(public_id=match.group(1)).first()
            if target:
                create_merge_alias(
                    judge,
                    target,
                    user=user,
                    reason="Dodatočné čistenie leftover profilu",
                )
    return try_delete_merged_source(judge)


def leftover_merged_profiles():
    leftovers = []
    aliases = {
        str(alias.source_public_id): alias
        for alias in JudgeProfileMergeAlias.objects.select_related("target_profile")
    }
    for judge in JudgeProfile.objects.filter(active=False).order_by("name", "primary_email"):
        match = MERGED_INTO_RE.search(judge.notes or "")
        alias = aliases.get(str(judge.public_id))
        if not match and not alias:
            continue
        target_public_id = str(alias.target_profile.public_id) if alias else match.group(1)
        leftovers.append(
            LeftoverProfile(
                judge=judge,
                target_public_id=target_public_id,
                blockers=judge_delete_blockers(judge),
            )
        )
    return leftovers


@dataclass
class JudgeMergeResult:
    moved_received: int = 0
    moved_given: int = 0
    moved_cycles: int = 0
    moved_events: int = 0
    moved_complaints: int = 0
    moved_proposals: int = 0
    skipped_proposals: int = 0
    moved_review_cases: int = 0
    skipped_review_cases: int = 0
    merged_authorizations: int = 0
    moved_activity_stats: int = 0
    merged_activity_stat_conflicts: int = 0
    recalculated_assessments: int = 0
    source_deleted: bool = False
    leftover_reason: str = ""
    moved_claim: bool = False


class MergeBlockedError(ValueError):
    """A merge that would lose data; nothing was changed."""


def move_user_claim(source, target):
    """Carry the source profile's account link over to the merge target.

    The claim is a one-to-one link that cascades on delete, so leaving it on
    the source would silently unlink the judge's account when the emptied
    source profile is deleted after the merge.
    """
    source_claim = (
        UserJudgeProfileClaim.objects.select_for_update()
        .filter(judge_profile=source)
        .first()
    )
    if source_claim is None:
        return False
    if UserJudgeProfileClaim.objects.filter(judge_profile=target).exists():
        raise MergeBlockedError(
            gettext(
                "Oba profily (%(source)s, %(target)s) sú prepojené s používateľským "
                "účtom. Pred spojením odpoj jeden z účtov."
            )
            % {"source": source.name, "target": target.name}
        )
    source_claim.judge_profile = target
    source_claim.save(update_fields=["judge_profile", "updated_at"])
    return True


@transaction.atomic
def merge_judge_profiles(source, target, user=None):
    if source.pk == target.pk:
        raise ValueError(gettext("Cannot merge a profile into itself."))
    source = JudgeProfile.objects.select_for_update().get(pk=source.pk)
    target = JudgeProfile.objects.select_for_update().get(pk=target.pk)
    now = timezone.now()
    result = JudgeMergeResult()
    result.moved_claim = move_user_claim(source, target)

    target_cycle = get_or_create_current_cycle(target, started_at=now)
    source_open_cycles = list(source.accreditation_cycles.filter(ended_at__isnull=True))
    create_merge_alias(
        source,
        target,
        user=user,
        reason=f"Merge do {target.public_id} ({target.name})",
    )

    result.moved_received = Feedback.objects.filter(judge_profile=source).update(
        judge_profile=target
    )
    result.moved_given = Feedback.objects.filter(source_judge_profile=source).update(
        source_judge_profile=target
    )
    (
        result.moved_activity_stats,
        result.merged_activity_stat_conflicts,
    ) = merge_activity_stats(source, target)
    merge_historical_activity_details(source, target)

    for cycle in source_open_cycles:
        Feedback.objects.filter(assessment_cycle=cycle, judge_profile=target).update(
            assessment_cycle=target_cycle
        )
        if not cycle.feedbacks.exists() and not cycle.events.exists():
            cycle.delete()
        else:
            cycle.ended_at = now
            cycle.end_reason = AccreditationCycle.END_MERGED
            cycle.notes = (
                cycle.notes
                + f"\nMerged into {target.public_id} ({target.name}) on "
                + now.date().isoformat()
            ).strip()
            cycle.save(update_fields=["ended_at", "end_reason", "notes", "updated_at"])

    result.moved_cycles = source.accreditation_cycles.filter(
        ended_at__isnull=False
    ).update(judge_profile=target)
    result.moved_events = AccreditationEvent.objects.filter(judge_profile=source).update(
        judge_profile=target
    )
    result.moved_complaints = Complaint.objects.filter(judge_profile=source).update(
        judge_profile=target
    )

    for proposal in list(source.accreditation_proposals.all()):
        conflict = (
            proposal.status == AccreditationProposal.STATUS_PENDING
            and AccreditationProposal.objects.filter(
                judge_profile=target,
                target_level=proposal.target_level,
                status=AccreditationProposal.STATUS_PENDING,
            ).exists()
        )
        if conflict:
            proposal.hidden_after_approval = True
            proposal.decision_note = (
                proposal.decision_note
                + f"\nSkipped during merge into {target.public_id} ({target.name}) "
                + "because the target profile already has a pending proposal."
            ).strip()
            result.skipped_proposals += 1
            proposal.status = AccreditationProposal.STATUS_REJECTED
            proposal.decided_at = now
            proposal.decided_by = user if getattr(user, "is_authenticated", False) else None
            proposal.judge_profile = target
            proposal.save(
                update_fields=[
                    "judge_profile",
                    "status",
                    "decided_at",
                    "decided_by",
                    "hidden_after_approval",
                    "decision_note",
                    "updated_at",
                ]
            )
            continue
        proposal.judge_profile = target
        proposal.save(update_fields=["judge_profile", "updated_at"])
        result.moved_proposals += 1

    (
        result.moved_review_cases,
        result.skipped_review_cases,
    ) = merge_review_cases(source, target, user=user)

    for authorization in list(source.assessor_authorizations.all()):
        target_auth = AssessorAuthorization.objects.filter(
            judge_profile=target,
            target_level=authorization.target_level,
        ).first()
        if target_auth:
            if authorization.active and not target_auth.active:
                target_auth.active = True
            target_auth.notes = (
                target_auth.notes
                + f"\nMerged authorization from {source.name} on "
                + now.date().isoformat()
            ).strip()
            target_auth.save(update_fields=["active", "notes", "updated_at"])
            authorization.delete()
        else:
            authorization.judge_profile = target
            authorization.save(update_fields=["judge_profile", "updated_at"])
        result.merged_authorizations += 1

    emails = list(target.additional_emails or [])
    source_emails = [source.primary_email, *(source.additional_emails or [])]
    if not target.primary_email and source.primary_email:
        target.primary_email = source.primary_email
    else:
        for email in source_emails:
            if (
                email
                and email.lower() != (target.primary_email or "").lower()
                and email not in emails
            ):
                emails.append(email)
    target.additional_emails = emails
    source_external_id = source.external_id
    if source_external_id and not target.external_id:
        target.external_id = source_external_id
        source.external_id = None
        source.save(update_fields=["external_id", "updated_at"])
    target.notes = (
        target.notes
        + f"\nMerged profile {source.public_id} ({source.name}) on "
        + now.date().isoformat()
    ).strip()
    target.save()

    source.active = False
    if source_external_id:
        source.external_id = None
    source.notes = (
        source.notes
        + f"\nMerged into {target.public_id} ({target.name}) on "
        + now.date().isoformat()
    ).strip()
    source.save(update_fields=["active", "external_id", "notes", "updated_at"])
    target.last_activity_at = calculate_judge_last_activity(target)
    target.save(update_fields=["last_activity_at", "updated_at"])
    # Feedback rows moved over still carry eligibility computed for the source
    # profile (e.g. "not authorized" for a duplicate without authorizations).
    result.recalculated_assessments = len(recalculate_open_assessments([target.pk]))
    result.source_deleted, result.leftover_reason = try_delete_merged_source(source)
    audit.record(
        user, "profile.merged", judge=target,
        summary=f"{source.name} ({source.public_id}) → {target.name}",
        data={
            "source_public_id": str(source.public_id),
            "moved_received": result.moved_received,
            "moved_given": result.moved_given,
            "moved_claim": result.moved_claim,
            "source_deleted": result.source_deleted,
        },
    )
    return result


ASSESSMENT_METADATA_FIELDS = [
    "assessment_expires_at",
    "assessment_cycle",
    "assessment_target_level",
    "assessor_accreditation_level",
    "assessment_counts_toward_accreditation",
    "assessment_ineligibility_reason",
]


def recalculate_open_assessments(profile_pks, extra_filter=None):
    """Recompute accreditation eligibility of assessments in open cycles.

    Covers assessments received or written by the given profiles. Archived
    cycles stay untouched. Returns a list of (feedback, before, after) for the
    rows whose state changed.
    """
    profile_filter = Q(judge_profile__in=profile_pks) | Q(source_judge_profile__in=profile_pks)
    if extra_filter is not None:
        profile_filter |= extra_filter
    queryset = (
        Feedback.objects.filter(
            source_type=Feedback.SOURCE_ADJUDICATOR,
            assessment_cycle__isnull=False,
            assessment_cycle__ended_at__isnull=True,
        )
        .filter(profile_filter)
        .select_related("judge_profile", "source_judge_profile", "assessment_cycle")
    )
    changes = []
    for feedback in queryset:
        before = (
            feedback.assessment_counts_toward_accreditation,
            feedback.assessment_ineligibility_reason,
            feedback.assessment_target_level,
        )
        metadata = build_assessment_metadata(
            feedback.judge_profile,
            feedback.source_judge_profile,
            feedback.source_type,
            feedback.adjudicator_assessment,
            feedback.source_created_at,
            feedback.ignored,
        )
        for field, value in metadata.items():
            setattr(feedback, field, value)
        after = (
            feedback.assessment_counts_toward_accreditation,
            feedback.assessment_ineligibility_reason,
            feedback.assessment_target_level,
        )
        if before != after:
            feedback.save(update_fields=[*ASSESSMENT_METADATA_FIELDS, "updated_at"])
            changes.append((feedback, before, after))
    return changes


UNAUTHORIZED_ASSESSOR_REASON = "assessor is not authorized for target level"


def is_fresh_import_duplicate(judge):
    """True for a profile that carries nothing an admin set by hand."""
    return (
        judge.accreditation_level == 0
        and not judge.assessor_authorizations.exists()
        and not judge.historical_accreditation_milestones.exists()
        and not UserJudgeProfileClaim.objects.filter(judge_profile=judge).exists()
    )


def find_import_duplicate_pairs():
    """Return (pairs, skipped) of (duplicate, original, email) for same-email profiles.

    The oldest active profile with an email is the original. A newer one is
    merged automatically only when it is a fresh import duplicate; the rest
    are reported for a manual merge.
    """
    groups = {}
    for judge in JudgeProfile.objects.filter(active=True).order_by("created_at", "pk"):
        for key in judge_email_keys(judge):
            groups.setdefault(key, []).append(judge)

    seen = set()
    pairs = []
    skipped = []
    for email, members in groups.items():
        members = [m for m in members if m.pk not in seen]
        if len(members) < 2:
            continue
        original, *newer = members
        for duplicate in newer:
            if is_fresh_import_duplicate(duplicate):
                pairs.append((duplicate, original, email))
                seen.add(duplicate.pk)
            else:
                skipped.append((duplicate, original, email))
    return pairs, skipped


def unauthorized_open_assessments():
    return Feedback.objects.filter(
        source_type=Feedback.SOURCE_ADJUDICATOR,
        assessment_cycle__isnull=False,
        assessment_cycle__ended_at__isnull=True,
        assessment_ineligibility_reason=UNAUTHORIZED_ASSESSOR_REASON,
    )


@dataclass
class ImportRepairResult:
    merged: list
    skipped: list
    recalculated_on_merge: int
    recalculated_changes: list

    @property
    def now_counting(self):
        return sum(1 for _, _, after in self.recalculated_changes if after[0])


def repair_import_duplicates(user=None):
    """Merge same-email import duplicates and recount 'not authorized' assessments.

    Also recounts assessments whose assessor got an authorization only after
    the assessment was imported. Run inside a transaction.
    """
    pairs, skipped = find_import_duplicate_pairs()
    recalculated_on_merge = 0
    for duplicate, original, _ in pairs:
        recalculated_on_merge += merge_judge_profiles(
            duplicate, original, user=user
        ).recalculated_assessments
    changes = recalculate_open_assessments(
        [], extra_filter=Q(assessment_ineligibility_reason=UNAUTHORIZED_ASSESSOR_REASON)
    )
    return ImportRepairResult(pairs, skipped, recalculated_on_merge, changes)


def assign_milestone_seasons(milestones):
    """Set ``season`` from ``achieved_on`` on milestones headed for bulk_create.

    ``bulk_create`` bypasses ``Model.save()``, so every bulk writer has to run
    its rows through here or they land in the database without a season.
    """
    cache = {}
    for milestone in milestones:
        name = season_name_for_date(milestone.achieved_on)
        if name not in cache:
            cache[name] = Season.objects.for_name(name)
        milestone.season = cache[name]
    return milestones


def record_live_accreditation_milestone(judge, level, note=""):
    if JudgeAccreditationMilestone.objects.filter(
        judge_profile=judge,
        level=level,
    ).exists():
        return None

    achieved_on = timezone.localdate()
    previous_milestone = None
    pending = False
    if level > 1:
        previous_milestone = (
            JudgeAccreditationMilestone.objects.filter(
                judge_profile=judge,
                level=level - 1,
            )
            .order_by("achieved_on", "created_at")
            .first()
        )
        pending = previous_milestone is None

    cumulative_totals = activity_totals_for_judge_period(judge, achieved_on)
    period_totals = (
        {"total_count": 0, "trainee_count": 0}
        if pending
        else activity_totals_for_judge_period(
            judge,
            achieved_on,
            start_date=previous_milestone.achieved_on if previous_milestone else None,
        )
    )
    return JudgeAccreditationMilestone.objects.create(
        judge_profile=judge,
        level=level,
        achieved_on=achieved_on,
        source_system=JudgeAccreditationMilestone.SOURCE_LIVE,
        source_code=JudgeAccreditationMilestone.SOURCE_LIVE,
        debates_since_previous_level=period_totals["total_count"],
        debates_since_previous_level_pending=pending,
        shadow_debates_since_previous_level=period_totals["trainee_count"],
        cumulative_debates=cumulative_totals["total_count"],
        note=note,
    )


DECIDE_PERMISSION = "registry.decide_accreditationproposal"


def ensure_not_own_profile(user, judge_profile_id):
    """Nobody decides about the judge profile linked to their own account."""
    if user is None or not getattr(user, "is_authenticated", False):
        return
    if UserJudgeProfileClaim.objects.filter(
        user=user, judge_profile_id=judge_profile_id
    ).exists():
        raise ValueError(
            gettext("O akreditácii vlastného profilu nemôžeš rozhodovať.")
        )


@transaction.atomic
def increase_accreditation(judge, user=None, note=""):
    ensure_not_own_profile(user, judge.pk)
    judge = JudgeProfile.objects.select_for_update().get(pk=judge.pk)
    if judge.accreditation_level >= policy.MAX_ACCREDITATION_LEVEL:
        raise ValueError(gettext("Judge is already at maximum accreditation level."))
    cycle = get_or_create_current_cycle(judge)
    old_level = judge.accreditation_level
    old_status = judge.accreditation_status
    new_level = old_level + 1
    now = timezone.now()
    cycle.ended_at = now
    cycle.end_reason = AccreditationCycle.END_PROMOTED
    cycle.notes = (cycle.notes + "\n" + note).strip() if note else cycle.notes
    cycle.save(update_fields=["ended_at", "end_reason", "notes", "updated_at"])
    judge.accreditation_level = new_level
    judge.accreditation_status = JudgeProfile.ACCREDITATION_ACTIVE
    judge.save(update_fields=["accreditation_level", "accreditation_status", "updated_at"])
    new_cycle = AccreditationCycle.objects.create(
        judge_profile=judge,
        start_level=new_level,
        target_level=judge.next_accreditation_level,
        started_at=now,
    )
    AccreditationEvent.objects.create(
        judge_profile=judge,
        cycle=new_cycle,
        action=AccreditationEvent.ACTION_LEVEL_INCREASED,
        from_level=old_level,
        to_level=new_level,
        from_status=old_status,
        to_status=JudgeProfile.ACCREDITATION_ACTIVE,
        note=note,
        created_by=user,
    )
    record_live_accreditation_milestone(judge, new_level, note=note)
    audit.record(
        user, "accreditation.increased", judge=judge,
        summary=f"{old_level} → {new_level}", data={"note": note},
    )
    return new_cycle


@transaction.atomic
def decrease_accreditation(judge, user=None, note=""):
    ensure_not_own_profile(user, judge.pk)
    judge = JudgeProfile.objects.select_for_update().get(pk=judge.pk)
    if judge.accreditation_level <= 0:
        raise ValueError(gettext("Judge is already at the minimum accreditation level."))
    cycle = get_or_create_current_cycle(judge)
    old_level = judge.accreditation_level
    old_status = judge.accreditation_status
    new_level = old_level - 1
    now = timezone.now()
    cycle.ended_at = now
    cycle.end_reason = AccreditationCycle.END_MANUAL
    cycle.notes = (cycle.notes + "\n" + note).strip() if note else cycle.notes
    cycle.save(update_fields=["ended_at", "end_reason", "notes", "updated_at"])
    judge.accreditation_level = new_level
    judge.save(update_fields=["accreditation_level", "updated_at"])
    new_cycle = AccreditationCycle.objects.create(
        judge_profile=judge,
        start_level=new_level,
        target_level=judge.next_accreditation_level,
        started_at=now,
    )
    AccreditationEvent.objects.create(
        judge_profile=judge,
        cycle=new_cycle,
        action=AccreditationEvent.ACTION_LEVEL_DECREASED,
        from_level=old_level,
        to_level=new_level,
        from_status=old_status,
        to_status=old_status,
        note=note,
        created_by=user,
    )
    audit.record(
        user, "accreditation.decreased", judge=judge,
        summary=f"{old_level} → {judge.accreditation_level}", data={"note": note},
    )
    return new_cycle


@transaction.atomic
def set_accreditation_status(judge, status, user=None, note=""):
    ensure_not_own_profile(user, judge.pk)
    judge = JudgeProfile.objects.select_for_update().get(pk=judge.pk)
    if status not in {
        JudgeProfile.ACCREDITATION_ACTIVE,
        JudgeProfile.ACCREDITATION_SUSPENDED,
    }:
        raise ValueError(gettext("Unsupported accreditation status."))
    old_status = judge.accreditation_status
    if old_status == status:
        return None
    judge.accreditation_status = status
    judge.save(update_fields=["accreditation_status", "updated_at"])
    action = (
        AccreditationEvent.ACTION_SUSPENDED
        if status == JudgeProfile.ACCREDITATION_SUSPENDED
        else AccreditationEvent.ACTION_RESTORED
    )
    event = AccreditationEvent.objects.create(
        judge_profile=judge,
        cycle=judge.accreditation_cycles.filter(ended_at__isnull=True).first(),
        action=action,
        from_level=judge.accreditation_level,
        to_level=judge.accreditation_level,
        from_status=old_status,
        to_status=status,
        note=note,
        created_by=user,
    )
    audit.record(
        user, f"accreditation.{action}", judge=judge,
        summary=f"{old_status} → {status}", data={"note": note},
    )
    return event


def open_accreditation_review_case(
    judge,
    kind,
    target_level,
    user=None,
    note="",
    source_proposal=None,
):
    review_case, created = AccreditationReviewCase.objects.get_or_create(
        judge_profile=judge,
        kind=kind,
        target_level=target_level,
        status=AccreditationReviewCase.STATUS_OPEN,
        defaults={
            "source_proposal": source_proposal,
            "opened_by": user,
            "opening_note": note,
        },
    )
    changed_fields = []
    if source_proposal and review_case.source_proposal_id is None:
        review_case.source_proposal = source_proposal
        changed_fields.append("source_proposal")
    if note and not review_case.opening_note:
        review_case.opening_note = note
        changed_fields.append("opening_note")
    if changed_fields:
        review_case.save(update_fields=[*changed_fields, "updated_at"])
    return review_case, created


def relevant_review_assessments(review_case):
    opened_at = review_case.opened_at
    return (
        review_case.judge_profile.feedbacks.select_related(
            "tournament", "source_judge_profile", "assessment_cycle"
        )
        .prefetch_related("answers")
        .filter(
            source_type=Feedback.SOURCE_ADJUDICATOR,
            assessment_target_level=review_case.target_level,
        )
        .filter(
            Q(source_created_at__gte=opened_at)
            | Q(source_created_at__isnull=True, created_at__gte=opened_at)
        )
    )


def review_case_assessment_counts(review_case):
    assessments = relevant_review_assessments(review_case)
    included = assessments.filter(ignored=False)
    return {
        "total": included.count(),
        "positive": included.filter(
            adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE
        ).count(),
        "neutral": included.filter(
            adjudicator_assessment=Feedback.ASSESSMENT_NEUTRAL
        ).count(),
        "negative": included.filter(
            adjudicator_assessment=Feedback.ASSESSMENT_NEGATIVE
        ).count(),
        "remaining": policy.remaining_review_assessments(included.count()),
    }


def close_review_case(review_case, status, user=None, note=""):
    review_case = (
        AccreditationReviewCase.objects.select_for_update()
        .select_related("judge_profile")
        .get(pk=review_case.pk)
    )
    if review_case.status != AccreditationReviewCase.STATUS_OPEN:
        raise ValueError(gettext("Kontrola už nie je v otvorenom stave."))
    review_case.status = status
    review_case.decided_by = user
    review_case.decided_at = timezone.now()
    review_case.decision_note = note
    review_case.save(
        update_fields=[
            "status",
            "decided_by",
            "decided_at",
            "decision_note",
            "updated_at",
        ]
    )
    audit.record(
        user, f"review.{status}", judge=review_case.judge_profile, obj=review_case,
        summary=review_case.get_kind_display(), data={"note": note},
    )
    return review_case


@transaction.atomic
def approve_increase_review_case(review_case, user=None, note=""):
    ensure_not_own_profile(user, review_case.judge_profile_id)
    review_case = (
        AccreditationReviewCase.objects.select_for_update()
        .select_related("judge_profile")
        .get(pk=review_case.pk)
    )
    if review_case.kind != AccreditationReviewCase.KIND_REJECTED_INCREASE:
        raise ValueError(gettext("Tento kontrolný prípad nie je návrh na zvýšenie."))
    if review_case.status != AccreditationReviewCase.STATUS_OPEN:
        raise ValueError(gettext("Kontrola už nie je v otvorenom stave."))
    judge = JudgeProfile.objects.select_for_update().get(pk=review_case.judge_profile_id)
    if judge.next_accreditation_level != review_case.target_level:
        raise ValueError(gettext("Cieľ kontroly už nezodpovedá aktuálnemu stupňu profilu."))
    increase_accreditation(judge, user=user, note=note or review_case.opening_note)
    AccreditationProposal.objects.filter(
        judge_profile_id=review_case.judge_profile_id,
        target_level=review_case.target_level,
        status=AccreditationProposal.STATUS_REJECTED,
        hidden_after_approval=False,
    ).update(hidden_after_approval=True, updated_at=timezone.now())
    return close_review_case(
        review_case,
        AccreditationReviewCase.STATUS_INCREASE_APPROVED,
        user=user,
        note=note,
    )


@transaction.atomic
def reject_increase_review_case(review_case, user=None, note=""):
    ensure_not_own_profile(user, review_case.judge_profile_id)
    note = (note or "").strip()
    if not note:
        raise ValueError(gettext("Zamietnutie musí mať komentár."))
    if review_case.kind != AccreditationReviewCase.KIND_REJECTED_INCREASE:
        raise ValueError(gettext("Tento kontrolný prípad nie je návrh na zvýšenie."))
    return close_review_case(
        review_case,
        AccreditationReviewCase.STATUS_INCREASE_REJECTED,
        user=user,
        note=note,
    )


@transaction.atomic
def suspend_review_case(review_case, user=None, note=""):
    ensure_not_own_profile(user, review_case.judge_profile_id)
    if review_case.kind != AccreditationReviewCase.KIND_SUSPENSION_REVIEW:
        raise ValueError(gettext("Tento kontrolný prípad nie je návrh na pozastavenie."))
    if review_case.status != AccreditationReviewCase.STATUS_OPEN:
        raise ValueError(gettext("Kontrola už nie je v otvorenom stave."))
    set_accreditation_status(
        review_case.judge_profile,
        JudgeProfile.ACCREDITATION_SUSPENDED,
        user=user,
        note=note or review_case.opening_note,
    )
    return close_review_case(
        review_case,
        AccreditationReviewCase.STATUS_SUSPENDED,
        user=user,
        note=note,
    )


@transaction.atomic
def cancel_review_case(review_case, user=None, note=""):
    ensure_not_own_profile(user, review_case.judge_profile_id)
    if review_case.kind != AccreditationReviewCase.KIND_SUSPENSION_REVIEW:
        raise ValueError(gettext("Zrušiť sa dá iba návrh na pozastavenie."))
    return close_review_case(
        review_case,
        AccreditationReviewCase.STATUS_CANCELLED,
        user=user,
        note=note,
    )


def maybe_open_suspension_review_case(judge, user=None, note=""):
    summary = accreditation_summary(judge)
    if not (summary["complaint_should_review"] or summary["complaint_must_review"]):
        return None, False
    return open_accreditation_review_case(
        judge,
        AccreditationReviewCase.KIND_SUSPENSION_REVIEW,
        judge.accreditation_level,
        user=user,
        note=note or "Automaticky otvorené po sťažnostiach.",
    )


@transaction.atomic
def propose_accreditation_increase(judge, user=None, note=""):
    judge = JudgeProfile.objects.select_for_update().get(pk=judge.pk)
    target_level = judge.next_accreditation_level
    if target_level is None:
        raise ValueError(gettext("Profil je už na najvyššom stupni akreditácie."))
    proposal, created = AccreditationProposal.objects.get_or_create(
        judge_profile=judge,
        target_level=target_level,
        status=AccreditationProposal.STATUS_PENDING,
        defaults={"proposed_by": user, "proposal_note": note},
    )
    if not created and note and not proposal.proposal_note:
        proposal.proposal_note = note
        proposal.save(update_fields=["proposal_note", "updated_at"])
    if created:
        audit.record(
            user, "proposal.created", judge=judge, obj=proposal,
            summary=f"→ {target_level}", data={"note": note},
        )
    return proposal, created


@transaction.atomic
def approve_accreditation_proposal(proposal, user=None, note=""):
    ensure_not_own_profile(user, proposal.judge_profile_id)
    proposal = (
        AccreditationProposal.objects.select_for_update()
        .select_related("judge_profile")
        .get(pk=proposal.pk)
    )
    if proposal.status != AccreditationProposal.STATUS_PENDING:
        raise ValueError(gettext("Návrh už nie je v stave čakania."))
    judge = JudgeProfile.objects.select_for_update().get(pk=proposal.judge_profile_id)
    if judge.next_accreditation_level != proposal.target_level:
        raise ValueError(gettext("Cieľ návrhu už nezodpovedá aktuálnemu stupňu profilu."))
    increase_accreditation(judge, user=user, note=note or proposal.proposal_note)
    proposal.status = AccreditationProposal.STATUS_APPROVED
    proposal.decided_by = user
    proposal.decided_at = timezone.now()
    proposal.decision_note = note
    proposal.save(
        update_fields=[
            "status",
            "decided_by",
            "decided_at",
            "decision_note",
            "updated_at",
        ]
    )
    AccreditationProposal.objects.filter(
        judge_profile_id=proposal.judge_profile_id,
        target_level=proposal.target_level,
        status=AccreditationProposal.STATUS_REJECTED,
        hidden_after_approval=False,
    ).exclude(pk=proposal.pk).update(hidden_after_approval=True, updated_at=timezone.now())
    audit.record(
        user, "proposal.approved", judge=judge, obj=proposal,
        summary=f"→ {proposal.target_level}", data={"note": note},
    )
    return proposal


@transaction.atomic
def reject_accreditation_proposal(proposal, user=None, note=""):
    ensure_not_own_profile(user, proposal.judge_profile_id)
    note = (note or "").strip()
    if not note:
        raise ValueError(gettext("Odmietnutie musí mať komentár."))
    proposal = (
        AccreditationProposal.objects.select_for_update()
        .select_related("judge_profile")
        .get(pk=proposal.pk)
    )
    if proposal.status != AccreditationProposal.STATUS_PENDING:
        raise ValueError(gettext("Návrh už nie je v stave čakania."))
    proposal.status = AccreditationProposal.STATUS_REJECTED
    proposal.decided_by = user
    proposal.decided_at = timezone.now()
    proposal.decision_note = note
    proposal.save(
        update_fields=[
            "status",
            "decided_by",
            "decided_at",
            "decision_note",
            "updated_at",
        ]
    )
    open_accreditation_review_case(
        proposal.judge_profile,
        AccreditationReviewCase.KIND_REJECTED_INCREASE,
        proposal.target_level,
        user=user,
        note=note,
        source_proposal=proposal,
    )
    audit.record(
        user, "proposal.rejected", judge=proposal.judge_profile, obj=proposal,
        summary=f"→ {proposal.target_level}", data={"note": note},
    )
    return proposal
