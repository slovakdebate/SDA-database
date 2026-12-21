"""Môj profil: the signed-in user's own page."""

from django.core.paginator import Paginator
from django.db.models.functions import Coalesce
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _

from .activity_counts import accredited_activity_count_expr, fsdl_activity_count_expr, overall_activity_count_expr

from .judge_profile_parts import JUDGE_POSITIVE_TARGET, accreditation_checklist, judge_since_season, mark_validity
from .models import Feedback
from .people import person_for_user
from .public_people import own_person_page
from .seasons import season_name_for_date, season_start_year
from .services import accreditation_summary
from .views import ACCREDITATION_STATUS_LABELS, decorate_feedback_records, judge_historical_statistics


def received_posudky(judge, now):
    # Judges never see comments on posudky about them: answers are not even loaded.
    rows = (
        judge.feedbacks.filter(source_type=Feedback.SOURCE_ADJUDICATOR, ignored=False)
        .select_related("tournament", "source_judge_profile", "assessment_cycle")
        # Newest first by the date the list shows.
        .order_by(Coalesce("source_created_at", "confirmed_at").desc(nulls_last=True), "-pk")
    )
    return mark_validity(list(rows), now)


def given_posudky(judge, now):
    # The judge's own posudky on others: the only comments Môj profil may show.
    rows = list(
        judge.feedbacks_given.filter(source_type=Feedback.SOURCE_ADJUDICATOR, ignored=False)
        .exclude(judge_profile=judge)
        .select_related("judge_profile", "tournament", "assessment_cycle")
        .prefetch_related("answers")
        .order_by(Coalesce("source_created_at", "confirmed_at").desc(nulls_last=True), "-pk")
    )
    decorate_feedback_records(rows, now)
    return mark_validity(rows, now)


COUNT_KEYS = ("accredited", "fsdl", "shadow", "total")


def debate_seasons(judge, today):
    """The judge's debates grouped by season, newest first; current and previous season open."""
    current = season_name_for_date(today)
    start = season_start_year(current)
    open_seasons = {current, f"{start - 1}/{start}"}
    stats = (
        judge.activity_stats.annotate(
            accredited=accredited_activity_count_expr(),
            fsdl=fsdl_activity_count_expr(),
            total=overall_activity_count_expr(),
        )
        .select_related("activity_tournament__tournament")
        .order_by("-activity_tournament__frozen_at", "pk")
    )
    groups = {}
    for stat in stats:
        tournament = stat.activity_tournament
        season = tournament.tournament.season
        group = groups.setdefault(season, {
            "season": season or _("Nezaradené"), "open": season in open_seasons,
            "accredited": 0, "fsdl": 0, "shadow": 0, "total": 0, "tournaments": [],
        })
        row = {"name": tournament.tournament_name, "accredited": stat.accredited, "fsdl": stat.fsdl,
               "shadow": stat.trainee_count, "total": stat.total}
        group["tournaments"].append(row)
        for key in COUNT_KEYS:
            group[key] += row[key]
    # Sort on the raw key, not the translated label; unparseable or empty seasons go last.
    ordered = sorted(groups, key=lambda season: season_start_year(season) or -1, reverse=True)
    return [groups[season] for season in ordered]


def judge_profile_context(request, judge):
    now = timezone.now()
    summary = accreditation_summary(judge, now)
    historical = judge_historical_statistics(judge)
    rows = received_posudky(judge, now)
    given = given_posudky(judge, now)
    seasons = debate_seasons(judge, timezone.localdate())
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
        "udelene_page": Paginator(given, 50).get_page(request.GET.get("udelene_strana")) if given else None,
        "udelene_count": len(given),
        "debate_seasons": seasons,
        "debates_total": sum(s["total"] for s in seasons),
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
    return own_person_page(request, person, {"self_profile": None})
