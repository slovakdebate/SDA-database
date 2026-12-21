"""Môj profil: the signed-in user's own page."""

from django.core.paginator import Paginator
from django.db.models.functions import Coalesce
from django.shortcuts import render
from django.utils import timezone

from .judge_profile_parts import JUDGE_POSITIVE_TARGET, accreditation_checklist, judge_since_season, mark_validity
from .models import Feedback
from .people import person_for_user
from .public_people import own_person_page
from .services import accreditation_summary
from .views import ACCREDITATION_STATUS_LABELS, judge_historical_statistics


def received_posudky(judge, now):
    # Judges never see comments on posudky about them: answers are not even loaded.
    rows = (
        judge.feedbacks.filter(source_type=Feedback.SOURCE_ADJUDICATOR, ignored=False)
        .select_related("tournament", "source_judge_profile", "assessment_cycle")
        # Newest first by the date the list shows.
        .order_by(Coalesce("source_created_at", "confirmed_at").desc(nulls_last=True), "-pk")
    )
    return mark_validity(list(rows), now)


def judge_profile_context(request, judge):
    now = timezone.now()
    summary = accreditation_summary(judge, now)
    historical = judge_historical_statistics(judge)
    rows = received_posudky(judge, now)
    return {
        "judge": judge,
        "status_label": ACCREDITATION_STATUS_LABELS.get(
            judge.accreditation_status, judge.get_accreditation_status_display()
        ),
        "judge_since": judge_since_season(judge),
        "checklist": accreditation_checklist(judge, summary, positive_target=JUDGE_POSITIVE_TARGET),
        "historical_milestones": historical["historical_milestones"],
        "missing_historical_levels": historical["missing_historical_levels"],
        "posudky_page": Paginator(rows, 50).get_page(request.GET.get("posudky_strana")),
        "posudky_count": len(rows),
    }


def account_profile(request):
    claim = getattr(request.user, "judge_profile_claim", None)
    if claim is not None:
        return render(
            request, "registration/account_profile_judge.html", judge_profile_context(request, claim.judge_profile)
        )
    person = person_for_user(request.user)
    if person is None:
        return render(request, "registration/account_profile.html", {"self_profile": None})
    return own_person_page(request, person, {"self_profile": None}, assessments=False)
