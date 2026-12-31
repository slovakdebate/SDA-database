"""Môj profil: the signed-in user's own page."""

from django.core.paginator import Paginator
from django.db.models.functions import Coalesce
from django.http import QueryDict
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _

from .activity_counts import accredited_activity_count_expr, fsdl_activity_count_expr, overall_activity_count_expr

from .judge_profile_parts import JUDGE_POSITIVE_TARGET, accreditation_checklist, judge_since_season, mark_validity
from .models import Feedback
from .people import person_for_user
from .public_people import own_person_page
from .seasons import season_start_year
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


def given_posudky(judge):
    # The judge's own posudky on others: the only comments Môj profil may show.
    return (
        judge.feedbacks_given.filter(source_type=Feedback.SOURCE_ADJUDICATOR, ignored=False)
        .exclude(judge_profile=judge)
        .select_related("judge_profile", "tournament", "assessment_cycle")
        .prefetch_related("answers")
        .order_by(Coalesce("source_created_at", "confirmed_at").desc(nulls_last=True), "-pk")
    )


POSUDKY_PAGE_SIZE = 50


def posudky_context(request, judge, now, *, preload=False):
    current, archived, expired = [], [], []
    for row in received_posudky(judge, now):
        # A closed cycle takes precedence over expiry, as in feedback_counting_status.
        if row.is_archived:
            archived.append(row)
        elif row.is_expired:
            expired.append(row)
        else:
            current.append(row)

    groups = {
        "ziskane": (_("Získané"), Paginator(current, POSUDKY_PAGE_SIZE)),
        "udelene": (_("Udelené"), Paginator(given_posudky(judge), POSUDKY_PAGE_SIZE)),
        "archivovane": (_("Archivované"), Paginator(archived, POSUDKY_PAGE_SIZE)),
        "expirovane": (_("Expirované"), Paginator(expired, POSUDKY_PAGE_SIZE)),
    }
    # Keep old links to a page of given assessments working.
    active = request.GET.get("posudky", "udelene" if "udelene_strana" in request.GET else "ziskane")
    if active not in groups:
        active = "ziskane"

    categories = []
    panels = {}
    for key, (label, pager) in groups.items():
        categories.append({"key": key, "label": label, "count": pager.count})
        if key != active and not preload:
            continue
        page_param = "udelene_strana" if key == "udelene" else "posudky_strana"
        page = pager.get_page(request.GET.get(page_param) if key == active else 1)
        if key == "udelene":
            # Never fetch answers on received assessments, including hidden panels.
            decorate_feedback_records(page.object_list, now)
            mark_validity(page.object_list, now)
        panels[key] = {
            "page": page,
            "page_param": page_param,
            # Each preloaded pager must link to its own category, not the current URL.
            "query": QueryDict(f"posudky={key}") if preload else request.GET,
        }

    return {
        "posudky_categories": categories,
        "posudky_active": active,
        "posudky_page": panels[active]["page"],
        "posudky_panels": panels,
    }


COUNT_KEYS = ("accredited", "fsdl", "shadow", "total")


def debate_seasons(judge):
    """The judge's debates grouped by season, newest first."""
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
            "season": season or _("Nezaradené"),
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


def judge_profile_context(request, judge, *, preload_posudky=False):
    now = timezone.now()
    summary = accreditation_summary(judge, now)
    historical = judge_historical_statistics(judge)
    # A level without a milestone has only the one row, so None is never compared with a date.
    level_history = sorted(
        [(milestone.level, milestone.achieved_on) for milestone in historical["historical_milestones"]]
        + [(level, None) for level in historical["missing_historical_levels"]],
        reverse=True,
    )
    return {
        "judge": judge,
        "status_label": ACCREDITATION_STATUS_LABELS.get(
            judge.accreditation_status, judge.get_accreditation_status_display()
        ),
        "judge_since": judge_since_season(judge),
        "checklist": accreditation_checklist(judge, summary, positive_target=JUDGE_POSITIVE_TARGET),
        "level_history": level_history,
        **posudky_context(request, judge, now, preload=preload_posudky),
        "debate_seasons": debate_seasons(judge),
    }


def account_profile(request):
    claim = getattr(request.user, "judge_profile_claim", None)
    if claim is not None:
        return render(
            request, "registration/account_profile_judge.html", judge_profile_context(request, claim.judge_profile)
        )
    person = person_for_user(request.user)
    if person is None:
        return render(request, "registration/account_profile.html", {})
    return own_person_page(request, person, {})
