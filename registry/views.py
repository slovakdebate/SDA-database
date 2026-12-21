import json
import uuid
from base64 import b64encode
from datetime import date, timedelta
from io import BytesIO
from statistics import median
from urllib.parse import urlencode, urlparse

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login as auth_login, update_session_auth_hash
from django.contrib.auth.decorators import login_not_required, permission_required
from django.contrib.auth.views import LoginView, PasswordResetView
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import (
    CharField,
    Count,
    F,
    Q,
    Sum,
    UUIDField,
    Value,
)
from django.db.models.functions import Coalesce
from django.db.models.deletion import ProtectedError
from django.http import Http404, JsonResponse, QueryDict
from django.urls.exceptions import Resolver404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import resolve, reverse
from django.utils import timezone, translation
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import slugify
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .activity_counts import (
    accredited_activity_count_expr,
    activity_stat_sum_subquery,
    aggregate_activity_stats,
    fsdl_activity_count_expr,
    normalize_activity_row,
    overall_activity_count_expr,
    trainee_activity_count_expr,
)
from .forms import (
    AccountPasswordChangeForm,
    AccountProfileForm,
    AccreditationActionForm,
    AccreditationProposalDecisionForm,
    AccreditationProposalForm,
    BulkAccreditationForm,
    ComplaintForm,
    EmailChangeRequestForm,
    JudgeMergeForm,
    JudgeProfileCreateForm,
    JudgeProfileForm,
    ManualFeedbackForm,
    RegistrationEmailForm,
    RegistrationPasswordForm,
    TwoFactorCodeForm,
    feedback_form_initial,
)
from .judge_email_export import (
    PROFILE_STATUSES,
    build_judge_email_export,
    filter_judge_profiles,
)
from .domain import accreditation_policy as policy
from .domain import publication
from . import audit, ratelimit
from .middleware import TWO_FACTOR_SESSION_KEY, user_requires_two_factor
from .models import (
    Person,
    accreditation_level_label,
    ActivityLeague,
    ActivityLeagueSeason,
    ActivitySeasonRegion,
    AccreditationEvent,
    AccreditationProposal,
    AccreditationReviewCase,
    AssessorAuthorization,
    Complaint,
    AccountVerificationChallenge,
    Feedback,
    FeedbackAnswer,
    ImportEvent,
    JudgeAccreditationMilestone,
    JudgeActivityImportEvent,
    PublicationSettings,
    RegistrySiteSettings,
    ResultsImportEvent,
    SeasonBreaksImportEvent,
    JudgeActivityRoundRecord,
    JudgeActivityStat,
    JudgeActivityTournament,
    JudgeProfile,
    JudgeProfileMergeIgnore,
    Season,
    Tournament,
    UserTwoFactorConfig,
)
from .judge_worklist import (
    DECIDER_VIEWS,
    EXPIRY_WINDOW,
    VIEW_KEYS,
    in_view,
    view_counts,
    with_attention,
    worklist_queryset,
)
from .seasons import normalize_season_name, season_name_for_date
from .services import (
    accreditation_summary,
    automatic_deactivation_candidates,
    approve_increase_review_case,
    approve_accreditation_proposal,
    build_assessment_metadata,
    cancel_review_case,
    deactivate_inactive_judges,
    decrease_accreditation,
    delete_leftover_merged_profile,
    feedback_counting_status,
    get_or_create_current_cycle,
    maybe_open_suspension_review_case,
    DECIDE_PERMISSION,
    MergeBlockedError,
    merge_judge_profiles,
    open_accreditation_review_case,
    payload_hash,
    duplicate_pair_key,
    duplicate_profile_suggestions,
    leftover_merged_profiles,
    find_import_duplicate_pairs,
    repair_import_duplicates,
    unauthorized_open_assessments,
    propose_accreditation_increase,
    record_feedback_activity,
    reject_increase_review_case,
    reject_accreditation_proposal,
    replace_answers,
    review_case_assessment_counts,
    relevant_review_assessments,
    set_accreditation_status,
    suspend_review_case,
)
from .self_service import (
    ChallengeUnavailableError,
    REGISTRATION_REQUEST_RECEIVED_MESSAGE,
    challenge_for_token,
    confirm_email_change,
    create_registration_account,
    registration_challenge_is_usable,
    registration_is_enabled,
    send_email_change_challenge,
    send_registration_challenge,
)
from .two_factor import (
    generate_totp_secret,
    otpauth_uri,
    verify_two_factor_attempt,
)


FEEDBACK_SOURCE_TYPE_LABELS = {
    Feedback.SOURCE_TEAM: gettext_lazy("Spätná väzba"),
    Feedback.SOURCE_ADJUDICATOR: gettext_lazy("Posudok"),
    Feedback.SOURCE_UNKNOWN: gettext_lazy("Neznámy zdroj"),
}


ACCREDITATION_STATUS_LABELS = {
    JudgeProfile.ACCREDITATION_ACTIVE: gettext_lazy("Akreditácia aktívna"),
    JudgeProfile.ACCREDITATION_SUSPENDED: gettext_lazy("Akreditácia pozastavená"),
}


def paginate(request, queryset, per_page=25, page_param="page"):
    paginator = Paginator(queryset, per_page)
    return paginator.get_page(request.GET.get(page_param))


def search_feedback_queryset(queryset, query):
    if query:
        queryset = queryset.filter(
            Q(judge_profile__name__icontains=query)
            | Q(judge_profile__primary_email__icontains=query)
            | Q(source_judge_profile__name__icontains=query)
            | Q(source_judge_profile__primary_email__icontains=query)
            | Q(source_display_name__icontains=query)
            | Q(source_feedback_id__icontains=query)
            | Q(idempotency_key__icontains=query)
            | Q(tournament__name__icontains=query)
            | Q(tournament__short_name__icontains=query)
            | Q(answers__question_text__icontains=query)
        ).distinct()
    return queryset


def filter_feedback_queryset(request, queryset, default_ignored="included"):
    query = request.GET.get("q", "").strip()
    tournament_id = request.GET.get("tournament")
    season = request.GET.get("season")
    source_type = request.GET.get("source_type")
    assessment = request.GET.get("assessment")
    ignored = request.GET.get("ignored", default_ignored)
    question = request.GET.get("question")

    queryset = search_feedback_queryset(queryset, query)
    if tournament_id:
        queryset = queryset.filter(tournament_id=tournament_id)
    if season:
        queryset = queryset.filter(tournament__season=season)
    if source_type:
        queryset = queryset.filter(source_type=source_type)
    if assessment:
        queryset = queryset.filter(adjudicator_assessment=assessment)
    if ignored == "ignored":
        queryset = queryset.filter(ignored=True)
    elif ignored == "all":
        pass
    else:
        queryset = queryset.filter(ignored=False)
    if question:
        queryset = queryset.filter(answers__question_reference=question).distinct()
    return queryset


def feedback_season_options():
    return (
        Tournament.objects.exclude(season="")
        .order_by("-season")
        .values_list("season", flat=True)
        .distinct()
    )


def feedback_tournament_options(season):
    if not season or season == "all":
        return Tournament.objects.none()
    return Tournament.objects.filter(season=season).order_by("name", "short_name")


def feedback_record_filter_state(request):
    seasons = list(feedback_season_options())
    selected_season = request.GET.get("season", "all").strip() or "all"
    selected_tournament = request.GET.get("tournament", "").strip()
    ignored = request.GET.get("ignored", "included")
    assessment = request.GET.get("assessment", "")
    valid_assessments = {value for value, _label in Feedback.ASSESSMENT_CHOICES}

    if selected_season != "all" and selected_season not in seasons:
        selected_season = "all"
    if selected_season == "all" or not selected_tournament.isdigit():
        selected_tournament = ""
    if ignored not in {"included", "ignored", "all"}:
        ignored = "included"
    if assessment not in valid_assessments:
        assessment = ""

    tournament_options = []
    selected_tournament_label = ""
    if selected_season != "all":
        tournament_options = list(feedback_tournament_options(selected_season))
        tournaments_by_id = {
            str(tournament.pk): tournament for tournament in tournament_options
        }
        selected_tournament_object = tournaments_by_id.get(selected_tournament)
        if selected_tournament_object is None:
            selected_tournament = ""
        else:
            selected_tournament_label = str(selected_tournament_object)

    return {
        "query": request.GET.get("q", "").strip(),
        "seasons": seasons,
        "selected_season": selected_season,
        "selected_season_label": (
            _("Všetky sezóny") if selected_season == "all" else selected_season
        ),
        "selected_tournament": selected_tournament,
        "selected_tournament_label": selected_tournament_label,
        "tournament_options": tournament_options,
        "current_ignored": ignored,
        "selected_assessment": assessment,
    }


def filter_feedback_record_queryset(queryset, filter_state, include_assessment=False):
    queryset = search_feedback_queryset(queryset, filter_state["query"])
    if filter_state["selected_season"] != "all":
        queryset = queryset.filter(tournament__season=filter_state["selected_season"])
        if filter_state["selected_tournament"]:
            queryset = queryset.filter(tournament_id=filter_state["selected_tournament"])
    if include_assessment and filter_state["selected_assessment"]:
        queryset = queryset.filter(
            adjudicator_assessment=filter_state["selected_assessment"]
        )
    if filter_state["current_ignored"] == "ignored":
        return queryset.filter(ignored=True)
    if filter_state["current_ignored"] == "all":
        return queryset
    return queryset.filter(ignored=False)


def filter_context():
    return {
        "tournaments": Tournament.objects.order_by("-season", "name"),
        "seasons": (
            Tournament.objects.exclude(season="")
            .order_by("-season")
            .values_list("season", flat=True)
            .distinct()
        ),
        "source_types": [
            (value, FEEDBACK_SOURCE_TYPE_LABELS.get(value, label))
            for value, label in Feedback.SOURCE_CHOICES
        ],
        "assessment_choices": Feedback.ASSESSMENT_CHOICES,
        "questions": (
            FeedbackAnswer.objects.exclude(question_reference="")
            .order_by("question_reference")
            .values_list("question_reference", flat=True)
            .distinct()
        ),
    }


ACTIVITY_ROLE_LABELS = {
    "all": gettext_lazy("Všetky"),
    "accredited": gettext_lazy("S akreditáciou"),
    "fsdl": "FSDL",
    "trainee": "Shadow",
}


def activity_season_options(queryset=None):
    if queryset is None:
        queryset = JudgeActivityTournament.objects.all()
    return (
        queryset.exclude(season="")
        .order_by("-season")
        .values_list("season", flat=True)
        .distinct()
    )


def _catalog_object(queryset, value):
    value = (value or "").strip()
    if not value:
        return None
    filters = Q(slug=value)
    if value.isdigit():
        filters |= Q(pk=int(value))
    if hasattr(queryset.model, "name"):
        filters |= Q(name=value)
    return queryset.filter(filters).first()


def activity_catalog_filter_state(request, tournament_queryset=None):
    if tournament_queryset is None:
        tournament_queryset = JudgeActivityTournament.objects.all()
    tournament_queryset = tournament_queryset.distinct()
    league_value = request.GET.get("league", "").strip()
    season_value = request.GET.get("season", "").strip()
    region_value = request.GET.get("region", "").strip()
    tournament_value = request.GET.get("tournament", "").strip()

    leagues = (
        ActivityLeague.objects.filter(seasons__tournaments__in=tournament_queryset)
        .distinct()
        .order_by("name")
    )
    selected_league = _catalog_object(ActivityLeague.objects.all(), league_value)
    if selected_league and not leagues.filter(pk=selected_league.pk).exists():
        selected_league = None

    season_options = ActivityLeagueSeason.objects.none()
    selected_activity_season = None
    legacy_season = ""
    if selected_league:
        season_options = (
            ActivityLeagueSeason.objects.filter(
                league=selected_league,
                tournaments__in=tournament_queryset,
            )
            .distinct()
            .order_by("-name")
        )
        selected_activity_season = _catalog_object(season_options, season_value)
    elif season_value and season_value != "all":
        # Without a league the season may be a global one, whose slug does not
        # match the season name stored on tournaments.
        global_season = _catalog_object(Season.objects.all(), season_value)
        legacy_season = global_season.name if global_season else season_value

    region_options = ActivitySeasonRegion.objects.none()
    selected_region = None
    if selected_activity_season:
        region_options = selected_activity_season.regions.order_by("name")
        selected_region = _catalog_object(region_options, region_value)

    tournament_options = JudgeActivityTournament.objects.none()
    if selected_activity_season:
        tournament_options = tournament_queryset.filter(
            activity_season=selected_activity_season
        )
        if selected_region:
            tournament_options = tournament_options.filter(activity_region=selected_region)
    elif legacy_season:
        tournament_options = tournament_queryset.filter(season=legacy_season)
    tournament_options = tournament_options.order_by(
        "tournament_short_name",
        "tournament_name",
        "pk",
    )
    selected_tournament = ""
    if tournament_value.isdigit() and tournament_options.filter(pk=tournament_value).exists():
        selected_tournament = tournament_value

    return {
        "leagues": leagues,
        "selected_league": selected_league,
        "selected_league_value": selected_league.slug if selected_league else "",
        "season_options": season_options,
        "selected_activity_season": selected_activity_season,
        "selected_season": (
            selected_activity_season.slug
            if selected_activity_season
            else legacy_season or "all"
        ),
        "selected_season_label": (
            selected_activity_season.name
            if selected_activity_season
            else legacy_season or _("Všetky sezóny")
        ),
        "legacy_season": legacy_season,
        "region_options": region_options,
        "selected_region": selected_region,
        "selected_region_value": selected_region.slug if selected_region else "",
        "selected_region_label": selected_region.name if selected_region else "",
        "tournament_options": tournament_options,
        "selected_tournament": selected_tournament,
    }


def activity_filter_catalog_payload(tournament_queryset=None):
    if tournament_queryset is None:
        catalog_tournaments = JudgeActivityTournament.objects.all()
    else:
        tournament_ids = tournament_queryset.order_by().values("pk")
        catalog_tournaments = JudgeActivityTournament.objects.filter(pk__in=tournament_ids)
    tournament_rows = (
        catalog_tournaments.filter(activity_season__isnull=False)
        .values(
            "pk",
            "tournament_short_name",
            "tournament_name",
            "activity_season__slug",
            "activity_season__name",
            "activity_season__league__slug",
            "activity_season__league__name",
            "activity_region_id",
            "activity_region__slug",
            "activity_region__name",
        )
        .order_by(
            "activity_season__league__name",
            "-activity_season__name",
            "activity_region__name",
            "tournament_short_name",
            "tournament_name",
            "pk",
        )
    )

    seasons = {}
    regions = {}
    tournaments = []
    for row in tournament_rows:
        league_id = row["activity_season__league__slug"]
        season_id = row["activity_season__slug"]
        seasons.setdefault(
            (league_id, season_id),
            {
                "id": season_id,
                "label": row["activity_season__name"],
                "leagueId": league_id,
            },
        )
        region_id = row["activity_region__slug"] or ""
        if row["activity_region_id"]:
            regions.setdefault(
                (league_id, season_id, region_id),
                {
                    "id": region_id,
                    "label": row["activity_region__name"],
                    "seasonId": season_id,
                    "leagueId": league_id,
                },
            )
        tournaments.append(
            {
                "id": str(row["pk"]),
                "label": (
                    row["tournament_short_name"]
                    or row["tournament_name"]
                    or str(row["pk"])
                ),
                "seasonId": season_id,
                "leagueId": league_id,
                "regionId": region_id,
            }
        )

    return {
        "seasons": list(seasons.values()),
        "regions": list(regions.values()),
        "tournaments": tournaments,
        # League-independent seasons, for filters that count accreditations
        # rather than tournament activity.
        "globalSeasons": [
            {"id": season.slug, "label": season.name}
            for season in Season.objects.all()
        ],
    }


def apply_activity_catalog_filters(queryset, state, *, prefix):
    if state["selected_league"]:
        queryset = queryset.filter(
            **{f"{prefix}activity_season__league": state["selected_league"]}
        )
    if state["selected_activity_season"]:
        queryset = queryset.filter(
            **{f"{prefix}activity_season": state["selected_activity_season"]}
        )
    elif state["legacy_season"]:
        queryset = queryset.filter(**{f"{prefix}season": state["legacy_season"]})
    if state["selected_region"]:
        queryset = queryset.filter(**{f"{prefix}activity_region": state["selected_region"]})
    if state["selected_tournament"]:
        queryset = queryset.filter(**{f"{prefix}id": state["selected_tournament"]})
    return queryset


def activity_tournament_options(season, queryset=None):
    if not season:
        return JudgeActivityTournament.objects.none()
    if queryset is None:
        queryset = JudgeActivityTournament.objects.all()
    return (
        queryset.filter(season=season)
        .order_by("tournament_short_name", "tournament_name", "pk")
        .distinct()
    )


def activity_tournament_display(tournament):
    if not tournament:
        return ""
    short_name = tournament.tournament_short_name or tournament.tournament_name
    name = tournament.tournament_name or short_name
    if " · " in short_name:
        return short_name
    if short_name and name and short_name != name and name not in short_name:
        return f"{short_name} · {name}"
    return short_name or name


def filtered_activity_stats(request, queryset, catalog_state):
    query = request.GET.get("q", "").strip()
    role = request.GET.get("role", "all")

    if query:
        queryset = queryset.filter(
            Q(activity_tournament__tournament_name__icontains=query)
            | Q(activity_tournament__tournament_short_name__icontains=query)
            | Q(activity_tournament__tournament_slug__icontains=query)
            | Q(activity_tournament__season__icontains=query)
            | Q(activity_tournament__season_name__icontains=query)
        )
    queryset = apply_activity_catalog_filters(
        queryset,
        catalog_state,
        prefix="activity_tournament__",
    )
    if role == "accredited":
        queryset = queryset.filter(activity_tournament__is_fsdl=False).filter(
            Q(total_count__gt=0) | Q(fsdl_count__gt=0)
        )
    elif role == "fsdl":
        queryset = queryset.filter(activity_tournament__is_fsdl=True).filter(
            Q(total_count__gt=0) | Q(fsdl_count__gt=0)
        )
    elif role == "trainee":
        queryset = queryset.filter(trainee_count__gt=0)
    else:
        role = "all"

    return queryset, {
        "activity_query": query,
        "activity_league": catalog_state["selected_league_value"],
        "activity_season": catalog_state["selected_season"],
        "activity_region": catalog_state["selected_region_value"],
        "activity_tournament": catalog_state["selected_tournament"],
        "activity_role": role,
    }


def display_answer_value(value):
    if value in ("", None):
        return "–"
    if isinstance(value, bool):
        return _("Áno") if value else _("Nie")
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def answer_label(answer):
    if answer.question_text:
        return answer.question_text
    labels = {
        "assessment": _("Výsledok posudku"),
        "assessment_comment": _("Odôvodnenie"),
        "comment": _("Komentár"),
    }
    return labels.get(answer.question_reference, _("Odpoveď"))


def decorate_feedback_records(rows, now):
    for feedback in rows:
        feedback.counts_now, feedback.counting_status_label = feedback_counting_status(
            feedback, now
        )
        feedback.display_answers = []
        feedback.assessment_comment_display = ""
        for answer in feedback.answers.all():
            reference = answer.question_reference
            label = answer_label(answer)
            value = display_answer_value(answer.normalized_value)

            if feedback.source_type == Feedback.SOURCE_ADJUDICATOR:
                if reference == "assessment":
                    continue
                if reference in {"assessment_comment", "comment"} or "koment" in label.casefold():
                    if not feedback.assessment_comment_display and value != "–":
                        feedback.assessment_comment_display = value
                    continue

            feedback.display_answers.append({"label": label, "value": value})


def group_assessments_by_target(rows):
    grouped = {}
    for feedback in rows:
        grouped.setdefault(feedback.assessment_target_level, []).append(feedback)
    ordered_levels = [1, 2, 3, None]
    groups = []
    for level in ordered_levels:
        items = grouped.pop(level, [])
        if items:
            label = (
                _("Na %(level)s. stupeň akreditácie") % {"level": level}
                if level is not None
                else _("Bez cieľového stupňa")
            )
            groups.append({"label": label, "rows": items})
    for level, items in sorted(grouped.items(), key=lambda item: item[0] or 99):
        groups.append({"label": _("Na %(level)s. stupeň akreditácie") % {"level": level}, "rows": items})
    return groups


def proposal_assessment_context(proposal):
    now = timezone.now()
    judge = proposal.judge_profile
    cycle = get_or_create_current_cycle(judge)
    target_level = proposal.target_level
    target_assessments = (
        judge.feedbacks.select_related(
            "tournament", "source_judge_profile", "assessment_cycle"
        )
        .prefetch_related("answers")
        .filter(
            source_type=Feedback.SOURCE_ADJUDICATOR,
            assessment_target_level=target_level,
        )
    )
    current_target_assessments = target_assessments.filter(
        assessment_cycle=cycle,
        ignored=False,
    )
    active_assessments = list(
        current_target_assessments.filter(assessment_expires_at__gt=now)
    )
    expired_assessments = list(
        current_target_assessments.filter(assessment_expires_at__lte=now)
    )
    decorate_feedback_records(active_assessments, now)
    decorate_feedback_records(expired_assessments, now)

    positive_count = sum(
        1
        for feedback in active_assessments
        if feedback.adjudicator_assessment == Feedback.ASSESSMENT_POSITIVE
    )
    negative_count = sum(
        1
        for feedback in active_assessments
        if feedback.adjudicator_assessment == Feedback.ASSESSMENT_NEGATIVE
    )
    neutral_count = sum(
        1
        for feedback in active_assessments
        if feedback.adjudicator_assessment == Feedback.ASSESSMENT_NEUTRAL
    )
    total_for_ratio = positive_count + negative_count
    positive_ratio = positive_count / total_for_ratio if total_for_ratio else 0
    assessor_count = len(
        {
            feedback.source_judge_profile_id
            for feedback in active_assessments
            if feedback.source_judge_profile_id
        }
    )
    previous_rejections = list(
        judge.accreditation_proposals.select_related("proposed_by", "decided_by")
        .filter(
            target_level=target_level,
            status=AccreditationProposal.STATUS_REJECTED,
            hidden_after_approval=False,
        )
        .exclude(pk=proposal.pk)
    )
    return {
        "cycle": cycle,
        "active_assessments": active_assessments,
        "expired_assessments": expired_assessments,
        "positive_count": positive_count,
        "negative_count": negative_count,
        "neutral_count": neutral_count,
        "assessor_count": assessor_count,
        "positive_ratio": positive_ratio,
        "previous_rejections": previous_rejections,
    }


def default_authenticated_landing(user):
    if user.has_perm("registry.view_dashboard"):
        return reverse("dashboard")
    return reverse("account_profile")


# Public Výsledky pages a signed-in user may always return to after login.
PUBLIC_URL_NAMES = frozenset({
    "public_home",
    "season_overview",
    "season_region",
    "season_global",
    "tournament_list",
    "tournament_detail",
})


def user_can_follow_next_url(user, next_url):
    path = urlparse(next_url).path or "/"
    try:
        match = resolve(path)
    except Resolver404:
        return False
    url_name = match.url_name
    account_url_names = {
        "account_profile",
        "account_settings",
        "two_factor_setup",
        "two_factor_verify",
        "two_factor_disable",
        "logout",
    }
    if url_name in account_url_names or url_name in PUBLIC_URL_NAMES:
        return True
    if url_name == "dashboard":
        return user.has_perm("registry.view_dashboard")
    if url_name in {
        "judge_list",
        "judge_detail",
        "judge_detail_section",
        "judge_activity_detail",
        "debate_activity_list",
        "statistics_dashboard",
    }:
        return user.has_perm("registry.view_judgeprofile")
    if url_name in {"feedback_list", "feedback_edit"}:
        return user.has_perm("registry.view_feedback")
    if url_name == "management_hub":
        return user_can_access_management_hub(user)
    if url_name == "import_log_list":
        return user.has_perm("registry.view_importevent")
    if url_name in {
        "bulk_accreditation_actions",
        "assessor_authorization_list",
        "judge_activity_management",
        "judge_activity_deactivation",
        "judge_activity_tournament_management",
    }:
        return user.has_perm("registry.manage_accreditation")
    if url_name == "judge_duplicate_profiles":
        return user.has_perm("registry.merge_judgeprofile")
    if url_name and url_name.startswith("admin:"):
        return user.is_staff
    return False


def safe_next_url(request):
    next_url = (
        request.POST.get("next")
        or request.GET.get("next")
        or default_authenticated_landing(request.user)
    )
    if url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ) and user_can_follow_next_url(request.user, next_url):
        return next_url
    return default_authenticated_landing(request.user)


def user_can_access_management_hub(user):
    return (
        user.is_staff
        or user.has_perm(publication.MANAGE_PERMISSION)
        or user.has_perm("registry.view_importevent")
        or user.has_perm("registry.manage_accreditation")
        or user.has_perm("registry.merge_judgeprofile")
    )


class RegistryLoginView(LoginView):
    template_name = "registration/login.html"

    def post(self, request, *args, **kwargs):
        ip = ratelimit.client_ip(request)
        username = request.POST.get("username", "").strip()
        if ratelimit.is_limited(ratelimit.LOGIN_PER_IP, ip) or ratelimit.is_limited(
            ratelimit.LOGIN_PER_USERNAME, username
        ):
            # Refuse before checking the password, so guessing stops here.
            form = self.get_form_class()(request)
            return self.render_to_response(
                self.get_context_data(form=form, rate_limited=True), status=429
            )
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        ratelimit.hit(ratelimit.LOGIN_PER_IP, ratelimit.client_ip(self.request))
        ratelimit.hit(
            ratelimit.LOGIN_PER_USERNAME, self.request.POST.get("username", "").strip()
        )
        return super().form_invalid(form)

    def form_valid(self, form):
        ratelimit.reset(
            ratelimit.LOGIN_PER_USERNAME, self.request.POST.get("username", "").strip()
        )
        return super().form_valid(form)

    def get_success_url(self):
        return safe_next_url(self.request)

    def get_default_redirect_url(self):
        return default_authenticated_landing(self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["registration_enabled"] = registration_is_enabled()
        return context


class RateLimitedPasswordResetView(PasswordResetView):
    """Password reset that quietly stops sending after a few requests.

    The page always shows the same "check your inbox" result, so the limit
    neither reveals which addresses exist nor lets anyone flood a mailbox.
    """

    def form_valid(self, form):
        ip_ok = ratelimit.hit(
            ratelimit.PASSWORD_RESET_PER_IP, ratelimit.client_ip(self.request)
        )
        email_ok = ratelimit.hit(
            ratelimit.PASSWORD_RESET_PER_EMAIL, form.cleaned_data.get("email", "")
        )
        if ip_ok and email_ok:
            return super().form_valid(form)
        return redirect(self.get_success_url())


def user_can_decide(user):
    return user.has_perm(DECIDE_PERMISSION)


def two_factor_config_for(user):
    config, _ = UserTwoFactorConfig.objects.get_or_create(
        user=user,
        defaults={"secret": generate_totp_secret()},
    )
    if not config.secret:
        config.secret = generate_totp_secret()
        config.save(update_fields=["secret", "updated_at"])
    return config


def mark_two_factor_verified(request):
    request.session[TWO_FACTOR_SESSION_KEY] = request.user.pk


def qr_code_data_uri(uri):
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return ""

    image = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage)
    buffer = BytesIO()
    image.save(buffer)
    encoded = b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


def self_activity_by_season(judge):
    return [
        normalize_activity_row(row)
        for row in JudgeActivityStat.objects.filter(judge_profile=judge)
        .values("activity_tournament__season")
        .annotate(
            accredited_count=Coalesce(Sum(accredited_activity_count_expr()), 0),
            separate_fsdl_count=Coalesce(Sum(fsdl_activity_count_expr()), 0),
            separate_trainee_count=Coalesce(Sum("trainee_count"), 0),
            overall_total_count=Coalesce(Sum(overall_activity_count_expr()), 0),
        )
        .order_by("-activity_tournament__season")
    ]


def _progress_item(value, needed):
    return {"value": value, "needed": needed, "met": value >= needed, "width": min(100, round(100 * value / needed)) if needed else 100}


# The progress bar shows positive posudky out of 4. This is only the target
# shown to people: the rules (policy.CAN_RECOMMEND) still allow a proposal
# from 3 and require one from 5.
PROGRESS_POSITIVE_TARGET = 4


def accreditation_progress(judge, summary):
    """How far a judge is from the next stupeň (the "may propose" threshold)."""
    next_level = judge.next_accreditation_level
    if next_level is None:
        return None
    threshold = policy.CAN_RECOMMEND
    ratio = _progress_item(summary["ratio"], threshold.ratio)
    ratio.update(percent=round(summary["ratio"] * 100), needed_percent=round(threshold.ratio * 100))
    return {
        "next_level": next_level,
        "positive": _progress_item(summary["positive_count"], PROGRESS_POSITIVE_TARGET),
        "assessors": _progress_item(summary["assessor_count"], threshold.assessor_count),
        "ratio": ratio,
        "met": summary["can_recommend"],
    }


def judge_status_context(judge, summary):
    """Stav akreditácie: what both the judge (Môj profil) and staff see first."""
    return {
        "self_profile": {
            "name": judge.name,
            "accreditation_level": judge.accreditation_level,
            "accreditation_status": judge.accreditation_status,
            "accreditation_status_label": ACCREDITATION_STATUS_LABELS.get(
                judge.accreditation_status, judge.get_accreditation_status_display()
            ),
        },
        "self_progress": accreditation_progress(judge, summary),
        "self_activity_totals": aggregate_activity_stats(judge.activity_stats.all()),
        "self_activity_by_season": self_activity_by_season(judge),
    }


SELF_PROFILE_SECTION_TITLES = {
    "received-current": gettext_lazy("Aktuálne posudky o profile"),
    "received-expired": gettext_lazy("Expirované posudky o profile"),
    "received-archived": gettext_lazy("Archivované posudky z minulých cyklov"),
    "received-all": gettext_lazy("Všetky posudky o profile"),
    "given": gettext_lazy("Udelené posudky"),
}


def self_profile_context(request):
    claim = getattr(request.user, "judge_profile_claim", None)
    if claim is None:
        return {
            "self_profile": None,
            "active_self_section": "received-current",
            "self_section_counts": {},
        }

    judge = claim.judge_profile
    now = timezone.now()
    summary = accreditation_summary(judge, now)
    cycle = summary["cycle"]
    historical = judge_historical_statistics(judge)

    received_assessments = judge.feedbacks.select_related(
        "tournament", "source_judge_profile", "assessment_cycle"
    ).prefetch_related("answers").filter(source_type=Feedback.SOURCE_ADJUDICATOR)
    given_assessments_queryset = judge.feedbacks_given.select_related(
        "judge_profile", "tournament", "assessment_cycle"
    ).prefetch_related("answers").filter(
        ignored=False,
        source_type=Feedback.SOURCE_ADJUDICATOR,
    )

    current_assessments = list(
        received_assessments.filter(
            assessment_cycle=cycle,
            assessment_expires_at__gt=now,
        )
    )
    expired_assessments = list(
        received_assessments.filter(
            assessment_cycle=cycle,
            assessment_expires_at__lte=now,
        )
    )
    archived_assessments = list(
        received_assessments.filter(assessment_cycle__ended_at__isnull=False)
    )
    all_assessments = list(received_assessments)
    given_assessments = list(given_assessments_queryset)
    for rows in [
        current_assessments,
        expired_assessments,
        archived_assessments,
        all_assessments,
        given_assessments,
    ]:
        decorate_feedback_records(rows, now)

    section_rows = {
        "received-current": current_assessments,
        "received-expired": expired_assessments,
        "received-archived": archived_assessments,
        "received-all": all_assessments,
        "given": given_assessments,
    }
    active_section = request.GET.get("section", "received-current")
    if active_section not in section_rows:
        active_section = "received-current"
    active_rows = section_rows[active_section]

    return {
        **judge_status_context(judge, summary),
        "self_assessment_summary": {
            "positive_count": summary["positive_count"],
            "negative_count": summary["negative_count"],
            "ratio": summary["ratio"],
        },
        "historical_milestones": historical["historical_milestones"],
        "missing_historical_levels": historical["missing_historical_levels"],
        "active_self_section": active_section,
        "self_section_title": SELF_PROFILE_SECTION_TITLES[active_section],
        "self_section_rows": active_rows,
        "self_section_groups": group_assessments_by_target(active_rows),
        "self_section_show_full_detail": active_section == "given",
        "self_section_counts": {
            "received_current": len(current_assessments),
            "received_expired": len(expired_assessments),
            "received_archived": len(archived_assessments),
            "received_all": len(all_assessments),
            "given": len(given_assessments),
        },
    }


def account_profile(request):
    """Môj profil: the person page in self mode (career, accreditation, posudky)."""
    from .people import person_for_user
    from .public_people import own_person_page

    context = self_profile_context(request)
    person = person_for_user(request.user)
    if person is None:
        return render(request, "registration/account_profile.html", context)
    return own_person_page(request, person, context, assessments=context["self_profile"] is not None)


def account_settings(request):
    config = two_factor_config_for(request.user)
    account_form = AccountProfileForm(instance=request.user)
    password_form = AccountPasswordChangeForm(request.user)
    email_change_form = EmailChangeRequestForm(user=request.user)
    two_factor_form = TwoFactorCodeForm()

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "profile":
            account_form = AccountProfileForm(request.POST, instance=request.user)
            if account_form.is_valid():
                account_form.save()
                messages.success(request, _("Profil účtu bol uložený."))
                return redirect("account_settings")
        elif action == "password":
            password_form = AccountPasswordChangeForm(request.user, request.POST)
            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(request, user)
                messages.success(request, _("Heslo bolo zmenené."))
                return redirect("account_settings")
        elif action == "email_change":
            email_change_form = EmailChangeRequestForm(
                request.POST, user=request.user
            )
            if email_change_form.is_valid():
                send_email_change_challenge(
                    request,
                    request.user,
                    email_change_form.cleaned_data["email"],
                )
                messages.success(
                    request,
                    _("Na nový email sme poslali odkaz na potvrdenie zmeny."),
                )
                return redirect("account_settings")
        elif action == "enable_2fa" or (not action and "code" in request.POST):
            two_factor_form = TwoFactorCodeForm(request.POST)
            if not config.enabled and two_factor_form.is_valid():
                # Same attempt counter and lockout as the sign-in check.
                counter, locked = verify_two_factor_attempt(
                    config, two_factor_form.cleaned_data["code"]
                )
                if locked:
                    two_factor_form.add_error(
                        "code", _("Overovanie je dočasne uzamknuté. Skús to neskôr.")
                    )
                elif counter is None:
                    two_factor_form.add_error(
                        "code", _("Kód nesedí. Skús nový kód z aplikácie.")
                    )
                else:
                    config.refresh_from_db()
                    config.enabled = True
                    config.confirmed_at = timezone.now()
                    config.save(update_fields=["enabled", "confirmed_at", "updated_at"])
                    mark_two_factor_verified(request)
                    messages.success(request, _("Dvojfaktorové overenie bolo zapnuté."))
                    return redirect("account_settings")
        else:
            messages.error(request, _("Neznáma akcia profilu."))
            return redirect("account_settings")

    uri = otpauth_uri(request.user, config.secret)
    return render(
        request,
        "registration/account_settings.html",
        {
            "account_form": account_form,
            "password_form": password_form,
            "email_change_form": email_change_form,
            "verified_email_identity": getattr(
                request.user, "verified_email_identity", None
            ),
            "two_factor_form": two_factor_form,
            "config": config,
            "two_factor_required": user_requires_two_factor(request.user),
            "otpauth_uri": uri,
            "qr_code_data_uri": qr_code_data_uri(uri),
        },
    )


@login_not_required
def registration_request(request):
    if not registration_is_enabled():
        raise Http404("Registrácia nie je dostupná.")

    form = RegistrationEmailForm(request.POST or None)
    registration_message = ""
    registration_message_level = ""
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"]
        ip_ok = ratelimit.hit(ratelimit.REGISTRATION_PER_IP, ratelimit.client_ip(request))
        email_ok = ratelimit.hit(ratelimit.REGISTRATION_PER_EMAIL, email)
        if ip_ok and email_ok:
            send_registration_challenge(request, email)
        # One answer for every outcome (sent, unknown email, email already
        # used, rate-limited), so the form cannot be used to test which
        # addresses belong to judges or accounts.
        registration_message = REGISTRATION_REQUEST_RECEIVED_MESSAGE
        registration_message_level = "success"
    return render(
        request,
        "registration/registration_request.html",
        {
            "form": form,
            "request_sent": bool(registration_message),
            "registration_message": registration_message,
            "registration_message_level": registration_message_level,
        },
    )


@login_not_required
def registration_complete(request, token):
    if not registration_is_enabled():
        raise Http404("Registrácia nie je dostupná.")

    challenge = challenge_for_token(
        AccountVerificationChallenge.PURPOSE_REGISTRATION,
        token,
    )
    if not registration_challenge_is_usable(challenge):
        raise Http404("Odkaz na registráciu neplatí.")

    form = RegistrationPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            user = create_registration_account(
                token,
                form.cleaned_data["password1"],
            )
        except ChallengeUnavailableError as exc:
            raise Http404("Odkaz na registráciu neplatí.") from exc
        auth_login(request, user)
        messages.success(request, _("Registrácia bola dokončená."))
        return redirect("account_profile")

    return render(
        request,
        "registration/registration_complete.html",
        {"form": form},
    )


@require_GET
def account_email_change_confirm(request, token):
    try:
        confirm_email_change(request.user, token)
    except ChallengeUnavailableError as exc:
        raise Http404("Odkaz na zmenu emailu neplatí.") from exc
    messages.success(request, _("Nový email účtu bol overený."))
    return redirect("account_settings")


def two_factor_setup(request):
    return account_settings(request)


def two_factor_verify(request):
    config = getattr(request.user, "two_factor_config", None)
    if not config or not config.enabled:
        mark_two_factor_verified(request)
        return redirect(safe_next_url(request))

    form = TwoFactorCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        counter, locked = verify_two_factor_attempt(config, form.cleaned_data["code"])
        if locked:
            form.add_error("code", _("Overovanie je dočasne uzamknuté. Skús to neskôr."))
        elif counter is None:
            form.add_error("code", _("Kód nesedí alebo už bol použitý."))
        else:
            mark_two_factor_verified(request)
            return redirect(safe_next_url(request))

    return render(
        request,
        "registration/two_factor_verify.html",
        {"form": form, "next": safe_next_url(request)},
    )


@require_POST
def two_factor_disable(request):
    config = get_object_or_404(UserTwoFactorConfig, user=request.user, enabled=True)
    if user_requires_two_factor(request.user):
        messages.error(
            request,
            _("Tvoja rola vyžaduje dvojfaktorové overenie, preto ho nemožno vypnúť."),
        )
        return redirect("account_settings")
    form = TwoFactorCodeForm(request.POST)
    if form.is_valid():
        counter, locked = verify_two_factor_attempt(config, form.cleaned_data["code"])
        if locked:
            messages.error(request, _("Overovanie je dočasne uzamknuté. Skús to neskôr."))
            return redirect("account_settings")
        if counter is not None:
            config.enabled = False
            config.secret = generate_totp_secret()
            config.confirmed_at = None
            config.last_verified_counter = None
            config.save(
                update_fields=[
                    "enabled",
                    "secret",
                    "confirmed_at",
                    "last_verified_counter",
                    "updated_at",
                ]
            )
            request.session.pop(TWO_FACTOR_SESSION_KEY, None)
            messages.success(request, _("Dvojfaktorové overenie bolo vypnuté."))
            return redirect("account_settings")
    messages.error(request, _("2FA sa nepodarilo vypnúť. Skontroluj aktuálny kód."))
    return redirect("account_settings")


@login_not_required
@require_GET
def healthcheck(request):
    return JsonResponse({"status": "ok"})


@permission_required("registry.view_dashboard", raise_exception=True)
def dashboard(request):
    now = timezone.now()
    active_judges = JudgeProfile.objects.filter(active=True)
    active_feedback = Feedback.objects.filter(ignored=False)
    can_decide_accreditation = request.user.has_perm(
        "registry.decide_accreditationproposal"
    )
    adjudicator_feedback = active_feedback.filter(
        source_type=Feedback.SOURCE_ADJUDICATOR
    )
    current_assessments = adjudicator_feedback.filter(
        assessment_cycle__ended_at__isnull=True,
        assessment_expires_at__gt=now,
    )
    counting_assessments = current_assessments.filter(
        assessment_counts_toward_accreditation=True
    )
    team_feedback = active_feedback.filter(source_type=Feedback.SOURCE_TEAM)
    activity_by_season = [
        normalize_activity_row(row)
        for row in JudgeActivityStat.objects.values(
            "activity_tournament__season",
            "activity_tournament__activity_season__name",
            "activity_tournament__activity_season__slug",
            "activity_tournament__activity_season__league__name",
            "activity_tournament__activity_season__league__slug",
        )
        .annotate(
            tournament_count=Count("activity_tournament", distinct=True),
            judge_count=Count("judge_profile", distinct=True),
            accredited_count=Coalesce(Sum(accredited_activity_count_expr()), 0),
            separate_fsdl_count=Coalesce(Sum(fsdl_activity_count_expr()), 0),
            separate_trainee_count=Coalesce(Sum("trainee_count"), 0),
            overall_total_count=Coalesce(Sum(overall_activity_count_expr()), 0),
        )
        .order_by("-activity_tournament__season")
    ]
    context = {
        "judge_count": active_judges.count(),
        "level_one_judge_count": active_judges.filter(accreditation_level=1).count(),
        "level_two_judge_count": active_judges.filter(accreditation_level=2).count(),
        "level_three_judge_count": active_judges.filter(accreditation_level=3).count(),
        "tournament_count": Tournament.objects.count(),
        "feedback_count": Feedback.objects.count(),
        "included_feedback_count": active_feedback.count(),
        "adjudicator_feedback_count": adjudicator_feedback.count(),
        "team_feedback_count": team_feedback.count(),
        "ignored_feedback_count": Feedback.objects.filter(ignored=True).count(),
        "positive_assessment_count": counting_assessments.filter(
            adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE
        ).count(),
        "negative_assessment_count": counting_assessments.filter(
            adjudicator_assessment=Feedback.ASSESSMENT_NEGATIVE
        ).count(),
        "recent_feedback": Feedback.objects.select_related(
            "judge_profile", "source_judge_profile", "tournament"
        )[:8],
        "recent_imports": (
            list(import_log_queryset("")[:8])
            if request.user.has_perm("registry.view_importevent")
            else []
        ),
        "can_view_imports": request.user.has_perm("registry.view_importevent"),
        "failed_import_count": (
            failed_import_count() if request.user.has_perm("registry.view_importevent") else 0
        ),
        "by_season": (
            active_feedback.values("tournament__season")
            .annotate(
                adjudicator_count=Count(
                    "id",
                    filter=Q(
                        source_type=Feedback.SOURCE_ADJUDICATOR,
                    ),
                ),
                team_count=Count("id", filter=Q(source_type=Feedback.SOURCE_TEAM)),
                positive_count=Count(
                    "id",
                    filter=Q(
                        source_type=Feedback.SOURCE_ADJUDICATOR,
                        adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE,
                    ),
                ),
                negative_count=Count(
                    "id",
                    filter=Q(
                        source_type=Feedback.SOURCE_ADJUDICATOR,
                        adjudicator_assessment=Feedback.ASSESSMENT_NEGATIVE,
                    ),
                ),
            )
            .order_by("-tournament__season")
        ),
        "activity_by_season": activity_by_season,
        "can_decide_accreditation": can_decide_accreditation,
        "pending_proposal_count": (
            AccreditationProposal.objects.filter(
                status=AccreditationProposal.STATUS_PENDING
            ).count()
            if can_decide_accreditation
            else 0
        ),
        "candidate_count": (
            accreditation_candidate_count() if can_decide_accreditation else 0
        ),
        "open_review_count": (
            AccreditationReviewCase.objects.filter(
                status=AccreditationReviewCase.STATUS_OPEN
            ).count()
            if can_decide_accreditation
            else 0
        ),
    }
    return render(request, "registry/dashboard.html", context)


@permission_required("registry.view_judgeprofile", raise_exception=True)
def debate_activity_list(request):
    view_mode = request.GET.get("view", "ranking").strip() or "ranking"
    if view_mode not in {"ranking", "tournaments", "stats"}:
        view_mode = "ranking"
    sort = request.GET.get("sort", "total").strip() or "total"
    sort_defaults = {
        "name": "asc",
        "tournaments": "desc",
        "accredited": "desc",
        "fsdl": "desc",
        "shadow": "desc",
        "total": "desc",
    }
    if sort not in sort_defaults:
        sort = "total"
    # Shadow judging can be taken out of the data completely: judges left with
    # nothing but shadow rounds drop off the list, and everyone else keeps only
    # their accredited and FSDL debates.
    include_shadow = request.GET.get("no_shadow", "") != "1"
    if not include_shadow and sort == "shadow":
        sort = "total"
    sort_direction = request.GET.get("dir", sort_defaults[sort]).strip()
    if sort_direction not in {"asc", "desc"}:
        sort_direction = sort_defaults[sort]
    query = request.GET.get("q", "").strip()
    catalog_state = activity_catalog_filter_state(request)
    selected_season = catalog_state["selected_season"]
    selected_tournament = catalog_state["selected_tournament"]
    tournament_options = list(catalog_state["tournament_options"])
    selected_tournament_label = ""
    if selected_tournament:
        selected_tournament_label = next(
            (
                activity_tournament_display(tournament)
                for tournament in tournament_options
                if str(tournament.pk) == selected_tournament
            ),
            "",
        )

    activity_stats = JudgeActivityStat.objects.select_related(
        "judge_profile",
        "activity_tournament",
        "activity_tournament__activity_season__league",
        "activity_tournament__activity_region",
    )
    activity_stats = apply_activity_catalog_filters(
        activity_stats,
        catalog_state,
        prefix="activity_tournament__",
    )
    if query:
        activity_stats = activity_stats.filter(
            Q(judge_profile__name__icontains=query)
            | Q(judge_profile__primary_email__icontains=query)
            | Q(judge_profile__external_id__icontains=query)
            | Q(activity_tournament__tournament_name__icontains=query)
            | Q(activity_tournament__tournament_short_name__icontains=query)
            | Q(activity_tournament__tournament_slug__icontains=query)
            | Q(activity_tournament__season__icontains=query)
            | Q(activity_tournament__season_name__icontains=query)
        )

    activity_summary = aggregate_activity_stats(
        activity_stats, include_shadow=include_shadow
    )
    activity_summary.update(activity_stats.aggregate(
        tournament_count=Count("activity_tournament", distinct=True),
        judge_count=Count("judge_profile", distinct=True),
    ))
    season_tournament_columns = []
    if view_mode == "tournaments" and not catalog_state["selected_activity_season"]:
        rows = []
    elif view_mode == "tournaments":
        season_tournament_columns = [
            tournament
            for tournament in tournament_options
            if not tournament.is_fsdl
            and (not selected_tournament or str(tournament.pk) == selected_tournament)
        ]
        raw_rows = activity_stats.values(
            "judge_profile_id",
            "activity_tournament_id",
            judge_public_id=F("judge_profile__public_id"),
            judge_name=F("judge_profile__name"),
            judge_email=F("judge_profile__primary_email"),
        ).annotate(
            accredited_count=Coalesce(Sum(accredited_activity_count_expr()), 0),
            separate_fsdl_count=Coalesce(Sum(fsdl_activity_count_expr()), 0),
            separate_trainee_count=Coalesce(
                Sum(trainee_activity_count_expr(include_shadow=include_shadow)), 0
            ),
            overall_total_count=Coalesce(
                Sum(overall_activity_count_expr(include_shadow=include_shadow)), 0
            ),
        )
        row_map = {}
        for item in raw_rows:
            item = normalize_activity_row(item)
            row = row_map.setdefault(
                item["judge_profile_id"],
                {
                    "judge_profile_id": item["judge_profile_id"],
                    "judge_public_id": item["judge_public_id"],
                    "judge_name": item["judge_name"],
                    "judge_email": item["judge_email"],
                    "accredited_count": 0,
                    "fsdl_count": 0,
                    "trainee_count": 0,
                    "total_count": 0,
                    "tournament_count": 0,
                    "tournament_counts": {},
                    "active_tournament_ids": set(),
                },
            )
            row["accredited_count"] += item["accredited_count"]
            row["fsdl_count"] += item["fsdl_count"]
            row["trainee_count"] += item["trainee_count"]
            row["total_count"] += item["total_count"]
            if item["total_count"] or item["fsdl_count"] or item["trainee_count"]:
                row["active_tournament_ids"].add(item["activity_tournament_id"])
            row["tournament_counts"][item["activity_tournament_id"]] = item[
                "accredited_count"
            ]

        rows = [
            row
            for row in row_map.values()
            if row["total_count"] > 0 or row["fsdl_count"] > 0 or row["trainee_count"] > 0
        ]
        if not include_shadow:
            rows = [
                row
                for row in rows
                if row["accredited_count"] > 0 or row["fsdl_count"] > 0
            ]
        for row in rows:
            row["tournament_cells"] = [
                {
                    "label": tournament.tournament_short_name or tournament.tournament_name,
                    "title": activity_tournament_display(tournament),
                    "count": row["tournament_counts"].get(tournament.pk, 0),
                }
                for tournament in season_tournament_columns
            ]
            row["tournament_count"] = len(row.pop("active_tournament_ids", set()))
        rows = sort_debate_activity_rows(rows, sort, sort_direction)
    else:
        rows = (
            activity_stats.values(
                "judge_profile_id",
                judge_public_id=F("judge_profile__public_id"),
                judge_name=F("judge_profile__name"),
                judge_email=F("judge_profile__primary_email"),
            )
            .annotate(
                tournament_count=Count("activity_tournament", distinct=True),
                accredited_count=Coalesce(Sum(accredited_activity_count_expr()), 0),
                separate_fsdl_count=Coalesce(Sum(fsdl_activity_count_expr()), 0),
                separate_trainee_count=Coalesce(
                    Sum(trainee_activity_count_expr(include_shadow=include_shadow)), 0
                ),
                overall_total_count=Coalesce(
                    Sum(overall_activity_count_expr(include_shadow=include_shadow)), 0
                ),
            )
            .filter(activity_row_visibility_filter(include_shadow))
            .order_by(
                "-overall_total_count",
                "-accredited_count",
                "-separate_fsdl_count",
                "-separate_trainee_count",
                "judge_name",
            )
        )
        rows = [normalize_activity_row(row) for row in rows]
        rows = sort_debate_activity_rows(rows, sort, sort_direction)

    progress_rows = []
    milestone_rows = []
    milestone_page = None
    accreditation_season_rows = []
    accreditation_seasons = []
    selected_accreditation_season = None
    missing_milestone_profiles = []
    if view_mode == "stats":
        accreditation_seasons = list(Season.objects.all())
        selected_accreditation_season = resolve_accreditation_season(
            catalog_state, request.GET.get("season", "")
        )
        # Accreditations are counted by the day they were achieved, never
        # through the activity tournament: that link is optional (nothing granted
        # inside the app has one) and can point at another league or season.
        milestones = JudgeAccreditationMilestone.objects.select_related(
            "judge_profile",
            "season",
            "activity_tournament",
            "activity_tournament__activity_season__league",
        )
        if query:
            milestone_filter = (
                Q(judge_profile__name__icontains=query)
                | Q(judge_profile__primary_email__icontains=query)
                | Q(judge_profile__external_id__icontains=query)
                | Q(activity_tournament__tournament_name__icontains=query)
                | Q(activity_tournament__tournament_short_name__icontains=query)
                | Q(activity_tournament__tournament_slug__icontains=query)
                | Q(activity_tournament__season__icontains=query)
                | Q(activity_tournament__season_name__icontains=query)
            )
            milestones = milestones.filter(milestone_filter)
        accreditation_season_rows = accreditation_season_summary(milestones)
        if selected_accreditation_season:
            milestones = milestones.filter(season=selected_accreditation_season)
        milestone_list = list(
            milestones.order_by("-achieved_on", "level", "judge_profile__name")
        )
        progress_rows = milestone_progress_summary(milestone_list)
        milestone_page = paginate(request, milestone_list, 50, page_param="mpage")
        milestone_rows = list(milestone_page.object_list)
        missing_milestone_profiles = missing_historical_milestone_profiles(query)

    page_size = 50 if view_mode == "stats" else 30
    page_obj = paginate(request, rows, page_size)

    context = {
        "rows": rows,
        "page_obj": page_obj,
        "view_mode": view_mode,
        "selected_view_label": {
            "ranking": _("Rebríček"),
            "tournaments": _("Turnaje v sezóne"),
            "stats": _("Akreditačný progres"),
        }[view_mode],
        "sort": sort,
        "sort_direction": sort_direction,
        "default_tournament_season": "",
        "query": query,
        "activity_leagues": catalog_state["leagues"],
        "selected_activity_league": catalog_state["selected_league"],
        "selected_league": catalog_state["selected_league_value"],
        "seasons": catalog_state["season_options"],
        "selected_activity_season": catalog_state["selected_activity_season"],
        "selected_season": selected_season,
        "activity_regions": catalog_state["region_options"],
        "selected_activity_region": catalog_state["selected_region"],
        "selected_region": catalog_state["selected_region_value"],
        "selected_region_label": catalog_state["selected_region_label"],
        "selected_tournament": selected_tournament,
        "selected_tournament_label": selected_tournament_label,
        "tournament_options": tournament_options,
        "activity_filter_catalog": activity_filter_catalog_payload(),
        "season_tournament_columns": season_tournament_columns,
        "season_tournament_colspan": (
            len(season_tournament_columns) + 4 if view_mode == "tournaments" else 5
        ) - (0 if include_shadow else 1),
        "activity_summary": activity_summary,
        "summary": activity_summary,
        "include_shadow": include_shadow,
        "progress_rows": progress_rows,
        "milestone_rows": milestone_rows,
        "milestone_page": milestone_page,
        "accreditation_season_rows": accreditation_season_rows,
        "accreditation_seasons": accreditation_seasons,
        "selected_accreditation_season": selected_accreditation_season,
        "missing_milestone_profiles": missing_milestone_profiles,
        "selected_season_label": (
            selected_accreditation_season.name
            if view_mode == "stats" and selected_accreditation_season
            else catalog_state["selected_season_label"]
        ),
    }
    return render(request, "registry/debate_activity_list.html", context)


def activity_row_visibility_filter(include_shadow=True):
    """Keep rows that carry activity, shadow-only ones only when shadow counts."""
    visible = Q(accredited_count__gt=0) | Q(separate_fsdl_count__gt=0)
    if include_shadow:
        visible |= Q(overall_total_count__gt=0) | Q(separate_trainee_count__gt=0)
    return visible


def sort_debate_activity_rows(rows, sort, direction):
    field_by_sort = {
        "tournaments": "tournament_count",
        "accredited": "accredited_count",
        "fsdl": "fsdl_count",
        "shadow": "trainee_count",
        "level_one": "level_one_count",
        "level_two": "level_two_count",
        "level_three": "level_three_count",
        "total": "total_count",
    }
    if sort == "name":
        return sorted(
            rows,
            key=lambda row: (row.get("judge_name") or "").casefold(),
            reverse=direction == "desc",
        )

    field = field_by_sort.get(sort, "total_count")
    if direction == "asc":
        return sorted(
            rows,
            key=lambda row: (
                row.get(field, 0) or 0,
                (row.get("judge_name") or "").casefold(),
            ),
        )
    return sorted(
        rows,
        key=lambda row: (
            -(row.get(field, 0) or 0),
            (row.get("judge_name") or "").casefold(),
        ),
    )


def resolve_accreditation_season(catalog_state, season_value):
    """Return the global season the accreditation panels should be scoped to.

    A league season implies its global season, so picking "SDL / 2025/2026"
    still counts every accreditation achieved in 2025/2026 — including the ones
    that never touched SDL. Without a league the season value is resolved
    against the global seasons directly.
    """
    league_season = catalog_state["selected_activity_season"]
    if league_season is not None and league_season.season_id:
        return league_season.season

    value = (season_value or "").strip()
    if not value or value == "all":
        return None

    season = _catalog_object(Season.objects.all(), value)
    if season is not None:
        return season

    canonical = normalize_season_name(value)
    if canonical:
        season = Season.objects.filter(name=canonical).first()
        if season is not None:
            return season

    fallback = (
        ActivityLeagueSeason.objects.filter(slug=value, season__isnull=False)
        .select_related("season")
        .first()
    )
    return fallback.season if fallback else None


def accreditation_season_summary(milestones):
    """Count accreditations per season and level, from ``achieved_on`` alone."""
    counts = (
        milestones.order_by()
        .values("season_id", "level")
        .annotate(
            total=Count("id"),
            pending=Count(
                "id", filter=Q(debates_since_previous_level_pending=True)
            ),
            without_tournament=Count("id", filter=Q(activity_tournament__isnull=True)),
        )
    )
    seasons_by_id = Season.objects.in_bulk()
    buckets = {}
    for item in counts:
        bucket = buckets.setdefault(
            item["season_id"],
            {
                "season": seasons_by_id.get(item["season_id"]),
                "level_counts": {1: 0, 2: 0, 3: 0},
                "total": 0,
                "pending": 0,
                "without_tournament": 0,
            },
        )
        bucket["level_counts"][item["level"]] = item["total"]
        bucket["total"] += item["total"]
        bucket["pending"] += item["pending"]
        bucket["without_tournament"] += item["without_tournament"]

    rows = list(buckets.values())
    rows.sort(
        key=lambda row: (
            row["season"] is not None,
            row["season"].starts_on if row["season"] else date.min,
        ),
        reverse=True,
    )
    for row in rows:
        row["label"] = row["season"].name if row["season"] else _("Bez sezóny")
        row["level_row"] = [row["level_counts"][level] for level in (1, 2, 3)]
    return rows


def milestone_progress_summary(milestones):
    counts_by_level = {1: 0, 2: 0, 3: 0}
    values_by_level = {1: [], 2: [], 3: []}
    cumulative_by_level = {1: [], 2: [], 3: []}
    for milestone in milestones:
        counts_by_level[milestone.level] += 1
        if milestone.debates_since_previous_level_pending:
            continue
        values_by_level[milestone.level].append(milestone.debates_since_previous_level)
        cumulative_by_level[milestone.level].append(milestone.cumulative_debates)
    rows = []
    for level in [1, 2, 3]:
        values = values_by_level[level]
        cumulative = cumulative_by_level[level]
        rows.append(
            {
                "level": level,
                # Every accreditation at this level, including the ones whose
                # debate progress could not be reconstructed.
                "count": counts_by_level[level],
                "measured_count": len(values),
                "pending_count": counts_by_level[level] - len(values),
                "average": round(sum(values) / len(values), 1) if values else None,
                "median": median(values) if values else None,
                "cumulative_average": round(sum(cumulative) / len(cumulative), 1)
                if cumulative
                else None,
            }
        )
    return rows


def missing_historical_milestone_profiles(query=""):
    queryset = JudgeProfile.objects.prefetch_related("historical_accreditation_milestones")
    if query:
        queryset = queryset.filter(
            Q(name__icontains=query)
            | Q(primary_email__icontains=query)
            | Q(external_id__icontains=query)
        )
    rows = []
    for judge in queryset.order_by("name", "primary_email"):
        if judge.accreditation_level <= 0:
            continue
        imported_levels = {
            milestone.level for milestone in judge.historical_accreditation_milestones.all()
        }
        missing_levels = [
            level
            for level in range(1, judge.accreditation_level + 1)
            if level not in imported_levels
        ]
        if missing_levels:
            rows.append({"judge": judge, "missing_levels": missing_levels})
        if len(rows) >= 50:
            break
    return rows


@permission_required("registry.view_judgeprofile", raise_exception=True)
def statistics_dashboard(request):
    params = request.GET.copy()
    params["view"] = "stats"
    target = reverse("debate_activity_list")
    querystring = params.urlencode()
    if querystring:
        target = f"{target}?{querystring}"
    return redirect(target)


JUDGE_LIST_VIEW_LABELS = {
    "all": gettext_lazy("Všetci"),
    "propose": gettext_lazy("Na návrh zvýšenia"),
    "pending": gettext_lazy("Čakajú na rozhodnutie"),
    "review": gettext_lazy("Otvorené kontroly"),
    "expiring": gettext_lazy("Posudky vypršia do 60 dní"),
    "no_posudok": gettext_lazy("Bez posudku"),
    "inactive": gettext_lazy("Neaktívni"),
}
JUDGE_LIST_DUE_VIEWS = {"propose", "pending", "review", "expiring"}
# key: (label, value of a judge, default direction, right-aligned)
JUDGE_LIST_COLUMNS = {
    "name": (gettext_lazy("Meno"), None, "asc", False),
    "level": (gettext_lazy("Stupeň"), lambda j: j.accreditation_level, "desc", False),
    "attention": (gettext_lazy("Na riešenie"), lambda j: j.attention.rank, "asc", False),
    "posudky": (gettext_lazy("Posudky"), lambda j: j.valid_positive, "desc", True),
    "expiry": (gettext_lazy("Najbližšie vypršanie"), lambda j: j.nearest_expiry, "asc", False),
    "debates": (gettext_lazy("Debaty v sezóne"), lambda j: j.season_debates, "desc", True),
    "feedback": (gettext_lazy("Spätné väzby"), lambda j: j.team_feedback_count, "desc", True),
    "last": (gettext_lazy("Posledný turnaj"), lambda j: j.last_activity_at, "desc", False),
}


def failed_import_count():
    return sum(
        model.objects.filter(status=model.STATUS_FAILED).count()
        for model in (
            ImportEvent,
            JudgeActivityImportEvent,
            ResultsImportEvent,
            SeasonBreaksImportEvent,
        )
    )


def sort_judges(judges, key, direction):
    judges = sorted(judges, key=lambda j: (j.name.casefold(), j.pk))
    value = JUDGE_LIST_COLUMNS[key][1]
    if value is None:
        return judges[::-1] if direction == "desc" else judges
    # Missing values (no expiry, no activity) go last in both directions.
    present = [j for j in judges if value(j) is not None]
    missing = [j for j in judges if value(j) is None]
    return sorted(present, key=value, reverse=direction == "desc") + missing


@permission_required("registry.view_judgeprofile", raise_exception=True)
def judge_list(request):
    now = timezone.now()
    params = request.GET
    can_decide = request.user.has_perm("registry.decide_accreditationproposal")
    tournaments = JudgeActivityTournament.objects.order_by()
    seasons = sorted(
        set(tournaments.exclude(season="").values_list("season", flat=True)), reverse=True
    )
    season = params.get("season", "")
    if season not in seasons:
        current = season_name_for_date(timezone.localdate())
        season = current if current in seasons else (seasons[0] if seasons else "")
    leagues = sorted(set(
        tournaments.filter(season=season).exclude(league="").values_list("league", flat=True)
    ))
    liga = params.get("liga", "")
    if liga not in leagues:
        liga = ""
    level = params.get("level", "")
    if level not in {"0", "1", "2", "3"}:
        level = ""
    view = params.get("view", "all")
    if view not in VIEW_KEYS or (view in DECIDER_VIEWS and not can_decide):
        view = "all"
    sort = params.get("sort", "name")
    if sort not in JUDGE_LIST_COLUMNS:
        sort = "name"
    direction = params.get("dir", "")
    if direction not in {"asc", "desc"}:
        direction = JUDGE_LIST_COLUMNS[sort][2]
    query = params.get("q", "").strip()

    queryset = filter_judge_profiles(
        worklist_queryset(now=now, season=season, league=liga), query=query, active="all"
    )
    if level:
        queryset = queryset.filter(accreditation_level=int(level))
    judges = with_attention(queryset)
    counts = view_counts(judges, now, can_decide=can_decide)
    judges = sort_judges([j for j in judges if in_view(j, view, now)], sort, direction)

    def url(**updates):
        query_params = params.copy()
        query_params.pop("page", None)
        for key, value in updates.items():
            query_params[key] = value
        return f"?{query_params.urlencode()}"

    views = [
        {
            "key": key,
            "label": JUDGE_LIST_VIEW_LABELS[key],
            "count": count,
            "url": url(view=key),
            "active": key == view,
            "due": key in JUDGE_LIST_DUE_VIEWS and count > 0,
        }
        for key, count in counts.items()
    ]
    columns = []
    for key, (label, _value, default_dir, num) in JUDGE_LIST_COLUMNS.items():
        sorted_here = key == sort
        next_dir = ("desc" if direction == "asc" else "asc") if sorted_here else default_dir
        columns.append({
            "key": key,
            "label": label,
            "num": num,
            "url": url(sort=key, dir=next_dir),
            "dir": direction if sorted_here else "",
        })
    context = {
        "views": views,
        "columns": columns,
        "page_obj": paginate(request, judges, 50),
        "view": view,
        "query": query,
        "level": level,
        "season": season,
        "seasons": seasons,
        "liga": liga,
        "leagues": leagues,
        "sort": sort,
        "sort_direction": direction,
        "expiry_soon": now + EXPIRY_WINDOW,
        # The export dialog starts from the judges the list shows.
        "active": "inactive" if view == "inactive" else "active",
        "failed_import_count": (
            failed_import_count() if request.user.has_perm("registry.view_importevent") else 0
        ),
    }
    return render(request, "registry/judge_list.html", context)


@never_cache
@permission_required("registry.view_judgeprofile", raise_exception=True)
@require_GET
def judge_email_export(request):
    active = request.GET.get("active", "active")
    include_additional = request.GET.get("include_additional", "0")
    if active not in PROFILE_STATUSES or include_additional not in {"0", "1"}:
        return JsonResponse({"error": _("Neplatný výber príjemcov.")}, status=400)
    query = request.GET.get("q", "").strip()
    queryset = filter_judge_profiles(
        JudgeProfile.objects.all(), query=query, active=active
    )
    return JsonResponse(build_judge_email_export(
        queryset,
        active=active,
        query=query,
        include_additional=include_additional == "1",
    ))


@permission_required("registry.decide_accreditationproposal", raise_exception=True)
def accreditation_assessor_ranking(request):
    assessments = Feedback.objects.filter(
        source_type=Feedback.SOURCE_ADJUDICATOR, ignored=False
    )
    seasons = list(
        assessments.exclude(tournament__season="")
        .order_by("-tournament__season")
        .values_list("tournament__season", flat=True)
        .distinct()
    )
    selected_season = request.GET.get("season", "all").strip() or "all"
    if selected_season not in seasons:
        selected_season = "all"
    if selected_season != "all":
        assessments = assessments.filter(tournament__season=selected_season)

    # Historical work still counts, even after a cycle closes or a review expires.
    unlinked_count = assessments.filter(source_judge_profile__isnull=True).count()
    assessments = assessments.filter(source_judge_profile__isnull=False)
    query = request.GET.get("q", "").strip()
    if query:
        assessments = assessments.filter(
            Q(source_judge_profile__name__icontains=query)
            | Q(source_judge_profile__primary_email__icontains=query)
            | Q(source_judge_profile__external_id__icontains=query)
        )

    rows = assessments.order_by().values(
        judge_id=F("source_judge_profile_id"),
        judge_public_id=F("source_judge_profile__public_id"),
        judge_name=F("source_judge_profile__name"),
        judge_email=F("source_judge_profile__primary_email"),
    ).annotate(
        level_one_count=Count("pk", filter=Q(assessment_target_level=1)),
        level_two_count=Count("pk", filter=Q(assessment_target_level=2)),
        level_three_count=Count("pk", filter=Q(assessment_target_level=3)),
        total_count=Count("pk"),
    )
    sort = request.GET.get("sort", "total")
    if sort not in {"name", "level_one", "level_two", "level_three", "total"}:
        sort = "total"
    default_direction = "asc" if sort == "name" else "desc"
    direction = request.GET.get("dir", default_direction)
    if direction not in {"asc", "desc"}:
        direction = default_direction
    rows = sort_debate_activity_rows(list(rows), sort, direction)
    for row in rows:
        row["unspecified_count"] = row["total_count"] - sum(
            row[field] for field in ("level_one_count", "level_two_count", "level_three_count")
        )

    return render(
        request,
        "registry/accreditation_assessor_ranking.html",
        {
            "page_obj": paginate(request, rows, 50),
            "query": query,
            "seasons": seasons,
            "selected_season": selected_season,
            "selected_season_label": (
                _("Všetky sezóny") if selected_season == "all" else selected_season
            ),
            "total_count": sum(row["total_count"] for row in rows),
            "unlinked_count": unlinked_count,
            "sort": sort,
            "sort_direction": direction,
            "proposal_count": AccreditationProposal.objects.filter(
                status=AccreditationProposal.STATUS_PENDING
            ).count(),
            "open_review_count": AccreditationReviewCase.objects.filter(
                status=AccreditationReviewCase.STATUS_OPEN
            ).count(),
            "candidate_count": accreditation_candidate_count(),
        },
    )


@permission_required("registry.decide_accreditationproposal", raise_exception=True)
def accreditation_proposal_list(request):
    queryset = AccreditationProposal.objects.select_related(
        "judge_profile", "proposed_by"
    ).filter(status=AccreditationProposal.STATUS_PENDING)
    query = request.GET.get("q", "").strip()
    target_level = request.GET.get("target_level", "")

    if query:
        queryset = queryset.filter(
            Q(judge_profile__name__icontains=query)
            | Q(judge_profile__primary_email__icontains=query)
            | Q(judge_profile__external_id__icontains=query)
        )
    valid_targets = {"1", "2", "3"}
    if target_level in valid_targets:
        queryset = queryset.filter(target_level=int(target_level))

    return render(
        request,
        "registry/accreditation_proposal_list.html",
        {
            "page_obj": paginate(request, queryset, 30),
            "query": query,
            "target_level_choices": AssessorAuthorization.TARGET_LEVEL_CHOICES,
            "open_review_count": AccreditationReviewCase.objects.filter(
                status=AccreditationReviewCase.STATUS_OPEN
            ).count(),
            "candidate_count": accreditation_candidate_count(),
        },
    )


def accreditation_candidate_queryset(now=None):
    now = now or timezone.now()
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
    return (
        JudgeProfile.objects.filter(
            active=True,
            accreditation_status=JudgeProfile.ACCREDITATION_ACTIVE,
            accreditation_level__lt=3,
        )
        .annotate(
            positive_count=Count(
                "feedbacks",
                filter=counting_filter
                & Q(feedbacks__adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE),
                distinct=True,
            ),
            negative_count=Count(
                "feedbacks",
                filter=counting_filter
                & Q(feedbacks__adjudicator_assessment=Feedback.ASSESSMENT_NEGATIVE),
                distinct=True,
            ),
            neutral_count=Count(
                "feedbacks",
                filter=active_filter
                & Q(feedbacks__adjudicator_assessment=Feedback.ASSESSMENT_NEUTRAL),
                distinct=True,
            ),
            assessor_count=Count(
                "feedbacks__source_judge_profile",
                filter=counting_filter
                & Q(feedbacks__adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE)
                & Q(feedbacks__source_judge_profile__isnull=False),
                distinct=True,
            ),
        )
        .filter(positive_count__gte=3)
    )


def accreditation_candidate_rows(queryset, status_filter=""):
    rows = []
    pending_proposals = {
        (proposal.judge_profile_id, proposal.target_level): proposal
        for proposal in AccreditationProposal.objects.filter(
            status=AccreditationProposal.STATUS_PENDING
        ).select_related("judge_profile")
    }
    for judge in queryset:
        ratio = policy.positive_ratio(judge.positive_count, judge.negative_count)
        recommendation = policy.recommendation(
            judge.positive_count, judge.assessor_count, ratio
        )
        if recommendation == policy.RECOMMENDATION_NONE:
            continue
        if status_filter and recommendation != status_filter:
            continue
        target_level = judge.next_accreditation_level
        rows.append(
            {
                "judge": judge,
                "target_level": target_level,
                "recommendation": recommendation,
                "positive_count": judge.positive_count,
                "negative_count": judge.negative_count,
                "neutral_count": judge.neutral_count,
                "assessor_count": judge.assessor_count,
                "ratio": ratio,
                "pending_proposal": pending_proposals.get((judge.id, target_level)),
            }
        )
    rows.sort(
        key=lambda row: (
            0 if row["recommendation"] == "must" else 1,
            row["judge"].name.casefold(),
            row["judge"].primary_email.casefold(),
        )
    )
    return rows


def accreditation_candidate_count():
    return len(accreditation_candidate_rows(accreditation_candidate_queryset()))


@permission_required("registry.decide_accreditationproposal", raise_exception=True)
def accreditation_candidate_list(request):
    queryset = accreditation_candidate_queryset()
    query = request.GET.get("q", "").strip()
    target_level = request.GET.get("target_level", "")
    status = request.GET.get("status", "")

    if query:
        queryset = queryset.filter(
            Q(name__icontains=query)
            | Q(primary_email__icontains=query)
            | Q(external_id__icontains=query)
        )
    valid_targets = {"1", "2", "3"}
    if target_level in valid_targets:
        queryset = queryset.filter(accreditation_level=int(target_level) - 1)
    if status not in {"can", "must"}:
        status = ""

    rows = accreditation_candidate_rows(queryset.order_by("name"), status)
    page_obj = paginate(request, rows, 30)

    return render(
        request,
        "registry/accreditation_candidate_list.html",
        {
            "page_obj": page_obj,
            "query": query,
            "status": status,
            "target_level_choices": AssessorAuthorization.TARGET_LEVEL_CHOICES,
            "proposal_count": AccreditationProposal.objects.filter(
                status=AccreditationProposal.STATUS_PENDING
            ).count(),
            "open_review_count": AccreditationReviewCase.objects.filter(
                status=AccreditationReviewCase.STATUS_OPEN
            ).count(),
            "candidate_count": len(rows),
        },
    )


def accreditation_review_context(review_case):
    now = timezone.now()
    assessments = list(relevant_review_assessments(review_case))
    decorate_feedback_records(assessments, now)
    counts = review_case_assessment_counts(review_case)
    complaints = []
    if review_case.kind == AccreditationReviewCase.KIND_SUSPENSION_REVIEW:
        complaints = list(
            review_case.judge_profile.complaints.exclude(
                status=Complaint.STATUS_DISMISSED
            ).filter(
                complaint_date__gte=review_case.opened_at.date() - timedelta(days=365)
            )[:100]
        )
    return {
        "review_case": review_case,
        "judge": review_case.judge_profile,
        "assessments": assessments,
        "assessment_counts": counts,
        "has_required_assessments": counts["total"] >= policy.REVIEW_REQUIRED_ASSESSMENTS,
        "complaints": complaints,
        "decision_form": AccreditationProposalDecisionForm(),
        "status_chip": REVIEW_STATUS_CHIPS.get(review_case.status, "status-info"),
        "is_suspension": review_case.kind
        == AccreditationReviewCase.KIND_SUSPENSION_REVIEW,
        "complaint_open_count": sum(
            1 for c in complaints if c.status == Complaint.STATUS_OPEN
        ),
    }


def _review_decision_error(request, review_case, form, action, message):
    """Re-render the review detail with the submitted note intact.

    Redirecting here would drop the committee member's typed reasoning and
    reset scroll, so a rejected decision is re-shown in place with the error
    attached to the form that produced it.
    """
    messages.error(request, str(message))
    context = accreditation_review_context(review_case)
    context["decision_form"] = form
    context["decision_action"] = action
    context["decision_error"] = str(message)
    context["list_query"] = _posted_list_query(request)
    return render(
        request,
        "registry/accreditation_review_detail.html",
        context,
        status=400,
    )


REVIEW_STATUS_DECIDED = "decided"
# Suspension keeps magenta to itself; the other outcomes read as decisions, not faults.
REVIEW_STATUS_CHIPS = {
    AccreditationReviewCase.STATUS_OPEN: "status-info",
    AccreditationReviewCase.STATUS_INCREASE_APPROVED: "status-imported",
    AccreditationReviewCase.STATUS_INCREASE_REJECTED: "status-replayed",
    AccreditationReviewCase.STATUS_SUSPENDED: "status-urgent",
    AccreditationReviewCase.STATUS_CANCELLED: "status-info",
}
REVIEW_LIST_PARAMS = ("q", "kind", "status", "page")


def _review_list_query(params):
    """Encode only the known list filters, so a round trip cannot smuggle a URL."""
    return urlencode([(key, params[key]) for key in REVIEW_LIST_PARAMS if params.get(key)])


def _review_list_redirect(params):
    query = _review_list_query(params)
    url = reverse("accreditation_review_list")
    return redirect(f"{url}?{query}" if query else url)


def _posted_list_query(request):
    return _review_list_query(QueryDict(request.POST.get("list_query", "")))


@permission_required("registry.decide_accreditationproposal", raise_exception=True)
def accreditation_review_list(request):
    queryset = AccreditationReviewCase.objects.select_related(
        "judge_profile", "opened_by", "decided_by", "source_proposal"
    )
    query = request.GET.get("q", "").strip()
    kind = request.GET.get("kind", "")

    decided_choices = [
        (value, label)
        for value, label in AccreditationReviewCase.STATUS_CHOICES
        if value != AccreditationReviewCase.STATUS_OPEN
    ]
    status_choices = [
        (AccreditationReviewCase.STATUS_OPEN, _("Otvorené")),
        (REVIEW_STATUS_DECIDED, _("Rozhodnuté")),
        *decided_choices,
    ]
    valid_statuses = {value for value, _label in status_choices}
    status = request.GET.get("status", AccreditationReviewCase.STATUS_OPEN)
    if status not in valid_statuses:
        status = AccreditationReviewCase.STATUS_OPEN
    showing_open = status == AccreditationReviewCase.STATUS_OPEN

    if showing_open:
        queryset = queryset.filter(status=AccreditationReviewCase.STATUS_OPEN)
    else:
        if status == REVIEW_STATUS_DECIDED:
            queryset = queryset.exclude(status=AccreditationReviewCase.STATUS_OPEN)
        else:
            queryset = queryset.filter(status=status)
        queryset = queryset.order_by("-decided_at", "-opened_at")

    if query:
        queryset = queryset.filter(
            Q(judge_profile__name__icontains=query)
            | Q(judge_profile__primary_email__icontains=query)
            | Q(judge_profile__external_id__icontains=query)
        )
    valid_kinds = {value for value, _label in AccreditationReviewCase.KIND_CHOICES}
    if kind in valid_kinds:
        queryset = queryset.filter(kind=kind)

    page_obj = paginate(request, queryset, 30)
    rows = []
    for review_case in page_obj:
        rows.append(
            {
                "case": review_case,
                # Assessment counts only drive the open queue's evidence column.
                "counts": review_case_assessment_counts(review_case)
                if showing_open
                else None,
                "status_chip": REVIEW_STATUS_CHIPS.get(review_case.status, "status-info"),
            }
        )

    status_label = dict(status_choices)[status]
    if showing_open:
        panel_heading = _("Otvorené kontroly")
        page_intro = _(
            "Kontrolné prípady, pri ktorých sa čaká na ďalšie dva posudky "
            "alebo finálne rozhodnutie."
        )
    elif status == REVIEW_STATUS_DECIDED:
        panel_heading = _("Rozhodnuté kontroly")
        page_intro = _("Uzavreté kontrolné prípady s rozhodnutím komisie.")
    else:
        panel_heading = _("Kontroly so stavom: %(status)s") % {"status": status_label}
        page_intro = _("Uzavreté kontrolné prípady s rozhodnutím komisie.")
    return render(
        request,
        "registry/accreditation_review_list.html",
        {
            "page_obj": page_obj,
            "rows": rows,
            "query": query,
            "kind_choices": AccreditationReviewCase.KIND_CHOICES,
            "status_choices": status_choices,
            "status": status,
            "status_label": status_label,
            "panel_heading": panel_heading,
            "page_intro": page_intro,
            "showing_open": showing_open,
            "list_query": _review_list_query(request.GET),
            "open_review_count": AccreditationReviewCase.objects.filter(
                status=AccreditationReviewCase.STATUS_OPEN
            ).count(),
            "proposal_count": AccreditationProposal.objects.filter(
                status=AccreditationProposal.STATUS_PENDING
            ).count(),
            "candidate_count": accreditation_candidate_count(),
        },
    )


@permission_required("registry.decide_accreditationproposal", raise_exception=True)
def accreditation_review_detail(request, review_id):
    review_case = get_object_or_404(
        AccreditationReviewCase.objects.select_related(
            "judge_profile", "opened_by", "decided_by", "source_proposal"
        ),
        pk=review_id,
    )
    context = accreditation_review_context(review_case)
    context["list_query"] = _review_list_query(request.GET)
    return render(request, "registry/accreditation_review_detail.html", context)


@permission_required("registry.decide_accreditationproposal", raise_exception=True)
def accreditation_proposal_detail(request, proposal_id):
    proposal = get_object_or_404(
        AccreditationProposal.objects.select_related(
            "judge_profile", "proposed_by", "decided_by"
        ),
        pk=proposal_id,
    )
    assessment_context = proposal_assessment_context(proposal)
    return render(
        request,
        "registry/accreditation_proposal_detail.html",
        {
            "proposal": proposal,
            "approve_form": AccreditationProposalDecisionForm(),
            "reject_form": AccreditationProposalDecisionForm(),
            **assessment_context,
        },
    )


@permission_required("registry.decide_accreditationproposal", raise_exception=True)
@require_POST
def accreditation_proposal_approve(request, proposal_id):
    proposal = get_object_or_404(AccreditationProposal, pk=proposal_id)
    form = AccreditationProposalDecisionForm(request.POST)
    if form.is_valid():
        try:
            approve_accreditation_proposal(
                proposal, request.user, form.cleaned_data["decision_note"]
            )
            messages.success(request, _("Akreditácia bola zvýšená."))
            return redirect("accreditation_proposal_list")
        except ValueError as exc:
            messages.error(request, str(exc))
    return redirect("accreditation_proposal_detail", proposal_id=proposal.id)


@permission_required("registry.decide_accreditationproposal", raise_exception=True)
@require_POST
def accreditation_proposal_reject(request, proposal_id):
    proposal = get_object_or_404(AccreditationProposal, pk=proposal_id)
    form = AccreditationProposalDecisionForm(request.POST)
    if form.is_valid():
        try:
            reject_accreditation_proposal(
                proposal, request.user, form.cleaned_data["decision_note"]
            )
            messages.success(request, _("Návrh bol odmietnutý."))
            review_case = proposal.review_cases.filter(
                kind=AccreditationReviewCase.KIND_REJECTED_INCREASE,
                status=AccreditationReviewCase.STATUS_OPEN,
            ).first()
            if review_case:
                return redirect("accreditation_review_detail", review_id=review_case.id)
            return redirect("accreditation_proposal_list")
        except ValueError as exc:
            messages.error(request, str(exc))
    return redirect("accreditation_proposal_detail", proposal_id=proposal.id)


@permission_required("registry.decide_accreditationproposal", raise_exception=True)
@require_POST
def accreditation_review_approve_increase(request, review_id):
    review_case = get_object_or_404(AccreditationReviewCase, pk=review_id)
    form = AccreditationProposalDecisionForm(request.POST)
    if form.is_valid():
        try:
            approve_increase_review_case(
                review_case, request.user, form.cleaned_data["decision_note"]
            )
            messages.success(
                request,
                _("Akreditácia pre %(name)s bola zvýšená na %(level)s.") % {
                    "name": review_case.judge_profile.name,
                    "level": accreditation_level_label(review_case.target_level),
                },
            )
            return _review_list_redirect(QueryDict(request.POST.get("list_query", "")))
        except ValueError as exc:
            return _review_decision_error(
                request, review_case, form, "approve", exc
            )
    return _review_decision_error(
        request, review_case, form, "approve", _("Formulár rozhodnutia je neplatný.")
    )


@permission_required("registry.decide_accreditationproposal", raise_exception=True)
@require_POST
def accreditation_review_reject_increase(request, review_id):
    review_case = get_object_or_404(AccreditationReviewCase, pk=review_id)
    form = AccreditationProposalDecisionForm(request.POST)
    if form.is_valid():
        try:
            reject_increase_review_case(
                review_case, request.user, form.cleaned_data["decision_note"]
            )
            messages.success(
                request,
                _("Kontrola pre %(name)s bola uzavretá bez zvýšenia.") % {
                    "name": review_case.judge_profile.name,
                },
            )
            return _review_list_redirect(QueryDict(request.POST.get("list_query", "")))
        except ValueError as exc:
            return _review_decision_error(
                request, review_case, form, "reject", exc
            )
    return _review_decision_error(
        request, review_case, form, "reject", _("Formulár rozhodnutia je neplatný.")
    )


@permission_required("registry.decide_accreditationproposal", raise_exception=True)
@require_POST
def accreditation_review_suspend(request, review_id):
    review_case = get_object_or_404(AccreditationReviewCase, pk=review_id)
    form = AccreditationProposalDecisionForm(request.POST)
    if form.is_valid():
        try:
            suspend_review_case(
                review_case, request.user, form.cleaned_data["decision_note"]
            )
            messages.success(
                request,
                _("Akreditácia pre %(name)s bola pozastavená.") % {
                    "name": review_case.judge_profile.name,
                },
            )
            return _review_list_redirect(QueryDict(request.POST.get("list_query", "")))
        except ValueError as exc:
            return _review_decision_error(
                request, review_case, form, "suspend", exc
            )
    return _review_decision_error(
        request, review_case, form, "suspend", _("Formulár rozhodnutia je neplatný.")
    )


@permission_required("registry.decide_accreditationproposal", raise_exception=True)
@require_POST
def accreditation_review_cancel(request, review_id):
    review_case = get_object_or_404(AccreditationReviewCase, pk=review_id)
    form = AccreditationProposalDecisionForm(request.POST)
    if form.is_valid():
        try:
            cancel_review_case(
                review_case, request.user, form.cleaned_data["decision_note"]
            )
            messages.success(
                request,
                _("Návrh na pozastavenie pre %(name)s bol zrušený.") % {
                    "name": review_case.judge_profile.name,
                },
            )
            return _review_list_redirect(QueryDict(request.POST.get("list_query", "")))
        except ValueError as exc:
            return _review_decision_error(
                request, review_case, form, "cancel", exc
            )
    return _review_decision_error(
        request, review_case, form, "cancel", _("Formulár rozhodnutia je neplatný.")
    )


@permission_required("registry.manage_accreditation", raise_exception=True)
def bulk_accreditation_actions(request):
    queryset = JudgeProfile.objects.order_by("name", "primary_email")
    query = request.GET.get("q", "").strip()
    active = request.GET.get("active", "active")
    level = request.GET.get("level", "")
    status = request.GET.get("status", "")

    if query:
        queryset = queryset.filter(
            Q(name__icontains=query)
            | Q(primary_email__icontains=query)
            | Q(external_id__icontains=query)
        )
    if active == "inactive":
        queryset = queryset.filter(active=False)
    elif active == "all":
        pass
    else:
        queryset = queryset.filter(active=True)
    valid_levels = {str(value) for value, _ in JudgeProfile.ACCREDITATION_LEVEL_CHOICES}
    valid_statuses = {value for value, _ in JudgeProfile.ACCREDITATION_STATUS_CHOICES}
    if level in valid_levels:
        queryset = queryset.filter(accreditation_level=int(level))
    if status in valid_statuses:
        queryset = queryset.filter(accreditation_status=status)

    all_judges = JudgeProfile.objects.order_by("name", "primary_email")
    selected_judge_ids = set()
    if request.method == "POST":
        selected_judge_ids = set(request.POST.getlist("judges"))
        form = BulkAccreditationForm(request.POST, judge_queryset=all_judges)
        if form.is_valid():
            judges = list(form.cleaned_data["judges"].order_by("name", "primary_email"))
            action = form.cleaned_data["action"]
            note = form.cleaned_data["note"]
            action_labels = dict(BulkAccreditationForm.ACTION_CHOICES)
            changed_count = 0
            skipped = []
            # One transaction: an unexpected error undoes the whole batch;
            # expected per-profile refusals (ValueError) only skip that profile.
            with transaction.atomic():
                for judge in judges:
                    try:
                        if action == BulkAccreditationForm.ACTION_INCREASE:
                            _proposal, created = propose_accreditation_increase(
                                judge, request.user, note
                            )
                            if created:
                                changed_count += 1
                            else:
                                skipped.append(
                                    _("%(name)s: návrh už čaká na rozhodnutie")
                                    % {"name": judge.name}
                                )
                        elif action == BulkAccreditationForm.ACTION_DECREASE:
                            decrease_accreditation(judge, request.user, note)
                            changed_count += 1
                        elif action == BulkAccreditationForm.ACTION_SUSPEND:
                            event = set_accreditation_status(
                                judge,
                                JudgeProfile.ACCREDITATION_SUSPENDED,
                                request.user,
                                note,
                            )
                            if event is None:
                                skipped.append(
                                    _("%(name)s: akreditácia už pozastavená") % {"name": judge.name}
                                )
                            else:
                                changed_count += 1
                        elif action == BulkAccreditationForm.ACTION_RESTORE:
                            event = set_accreditation_status(
                                judge,
                                JudgeProfile.ACCREDITATION_ACTIVE,
                                request.user,
                                note,
                            )
                            if event is None:
                                skipped.append(
                                    _("%(name)s: akreditácia už aktívna") % {"name": judge.name}
                                )
                            else:
                                changed_count += 1
                    except ValueError as exc:
                        skipped.append(f"{judge.name}: {exc}")

            if changed_count:
                messages.success(
                    request,
                    _("%(action)s: upravené profily (%(count)s).") % {
                        "action": action_labels[action],
                        "count": changed_count,
                    },
                )
            if skipped:
                suffix = "…" if len(skipped) > 5 else ""
                messages.warning(
                    request,
                    _("Preskočené (%(count)s): %(items)s%(suffix)s") % {
                        "count": len(skipped),
                        "items": "; ".join(skipped[:5]),
                        "suffix": suffix,
                    },
                )
            return redirect("bulk_accreditation_actions")
    else:
        form = BulkAccreditationForm(judge_queryset=all_judges)

    context = {
        "form": form,
        "judges": queryset,
        "selected_judge_ids": selected_judge_ids,
        "query": query,
        "level_choices": JudgeProfile.ACCREDITATION_LEVEL_CHOICES,
        "status_choices": [
            (value, ACCREDITATION_STATUS_LABELS.get(value, label))
            for value, label in JudgeProfile.ACCREDITATION_STATUS_CHOICES
        ],
    }
    return render(request, "registry/bulk_accreditation.html", context)


def _publication_tournaments():
    """Tournaments worth deciding about: with imported results or feedback."""
    return (
        Tournament.objects.annotate(feedback_count=Count("feedbacks"))
        .filter(Q(results_imported_at__isnull=False) | Q(feedback_count__gt=0))
        .order_by("-season", "name")
    )


def _apply_tournament_publication(request, tournaments):
    """Save the per-tournament selects posted for ``tournaments``."""
    changed = []
    valid = {value for value, _label in Tournament.PUBLICATION_CHOICES}
    for tournament in tournaments:
        value = request.POST.get(f"tournament_{tournament.pk}")
        if value in valid and value != tournament.publication:
            changed.append(f"{tournament}: {tournament.publication} → {value}")
            tournament.publication = value
            tournament.save(update_fields=["publication", "updated_at"])
    return changed


def _mark_public(tournaments, settings_row):
    """Annotate who can see each tournament right now (the site switch included)."""
    for tournament in tournaments:
        audience = publication.tournament_audience(tournament, settings_row)
        if audience == publication.AUDIENCE_PUBLIC and not settings_row.site_public:
            audience = publication.AUDIENCE_SIGNED_IN
        tournament.audience = audience
        tournament.audience_label = publication.AUDIENCE_LABELS[audience]
        tournament.is_public = audience == publication.AUDIENCE_PUBLIC
    return tournaments


@permission_required(publication.MANAGE_PERMISSION, raise_exception=True)
def publication_tournaments(request):
    """All tournaments, searchable and paged, to set per-tournament publication."""
    settings_row = PublicationSettings.load()
    queryset = _publication_tournaments()
    query = request.GET.get("q", "").strip()
    season = request.GET.get("season", "").strip()
    mode = request.GET.get("publication", "").strip()
    if query:
        queryset = queryset.filter(
            Q(name__icontains=query) | Q(short_name__icontains=query) | Q(slug__icontains=query)
        )
    if season:
        queryset = queryset.filter(season=season)
    if mode in {value for value, _label in Tournament.PUBLICATION_CHOICES}:
        queryset = queryset.filter(publication=mode)
    page_obj = paginate(request, queryset, 30)

    if request.method == "POST":
        with transaction.atomic():
            changed = _apply_tournament_publication(request, list(page_obj.object_list))
            if changed:
                audit.record(
                    request.user,
                    "publication.changed",
                    summary="turnaje: " + "; ".join(changed),
                )
        if changed:
            messages.success(
                request,
                _("Zverejnenie turnajov bolo uložené (%(count)s).") % {"count": len(changed)},
            )
        else:
            messages.info(request, _("Žiadna zmena."))
        return redirect(request.get_full_path())

    seasons = (
        _publication_tournaments().exclude(season="").values_list("season", flat=True).distinct()
    )
    return render(
        request,
        "registry/publication_tournaments.html",
        {
            "page_obj": page_obj,
            "tournaments": _mark_public(list(page_obj.object_list), settings_row),
            "query": query,
            "season": season,
            "mode": mode,
            "seasons": sorted(set(seasons), reverse=True),
            "publication_choices": Tournament.PUBLICATION_CHOICES,
        },
    )


@permission_required(publication.MANAGE_PERMISSION, raise_exception=True)
def publication_settings(request):
    """Zverejňovanie: what the public part of the site may show."""
    settings_row = PublicationSettings.load()
    # Only the exceptions are listed here; the full, searchable list of
    # tournaments is on its own page (publication_tournaments).
    tournaments = list(
        Tournament.objects.exclude(publication=Tournament.PUBLICATION_INHERIT).order_by(
            "-season", "name"
        )
    )
    hidden_people = Person.objects.filter(hide_name_publicly=True, merged_into__isnull=True)
    registration_row = RegistrySiteSettings.load()

    if request.method == "POST":
        before = {
            "site_public": settings_row.site_public,
            "categories": dict(settings_row.categories),
            "retention_seasons": settings_row.retention_seasons,
            "judge_registration": registration_row.registration_enabled,
            "debater_registration": registration_row.debater_registration_enabled,
        }
        try:
            retention = max(0, min(20, int(request.POST.get("retention_seasons") or 0)))
        except ValueError:
            retention = settings_row.retention_seasons
        with transaction.atomic():
            settings_row.site_public = request.POST.get("site_public") == "1"
            settings_row.categories = {
                category.key: publication.normalize_audience(
                    request.POST.get(f"category_{category.key}")
                )
                for category in publication.CATEGORIES
            }
            settings_row.retention_seasons = retention
            settings_row.save()
            registration_row.registration_enabled = request.POST.get("judge_registration") == "1"
            registration_row.debater_registration_enabled = request.POST.get("debater_registration") == "1"
            registration_row.save()

            changed_tournaments = _apply_tournament_publication(request, tournaments)

            unhide_ids = request.POST.getlist("unhide_person")
            unhidden = list(
                hidden_people.filter(pk__in=unhide_ids).values_list("name", flat=True)
            )
            hidden_people.filter(pk__in=unhide_ids).update(hide_name_publicly=False)

            after = {
                "site_public": settings_row.site_public,
                "categories": settings_row.categories,
                "retention_seasons": settings_row.retention_seasons,
                "judge_registration": registration_row.registration_enabled,
                "debater_registration": registration_row.debater_registration_enabled,
            }
            switched = sorted(
                key for key in after["categories"]
                if publication.normalize_audience(before["categories"].get(key))
                != after["categories"][key]
            )
            if before != after or changed_tournaments or unhidden:
                audit.record(
                    request.user,
                    "publication.changed",
                    summary="; ".join(
                        part for part in [
                            f"web verejný: {before['site_public']} → {after['site_public']}"
                            if before["site_public"] != after["site_public"] else "",
                            ("kategórie: " + ", ".join(
                                f"{key}: {publication.normalize_audience(before['categories'].get(key))}"
                                f" → {after['categories'][key]}"
                                for key in switched
                            )) if switched else "",
                            f"sezóny: {before['retention_seasons']} → {after['retention_seasons']}"
                            if before["retention_seasons"] != after["retention_seasons"] else "",
                            f"registrácia rozhodcov: {before['judge_registration']} → {after['judge_registration']}"
                            if before["judge_registration"] != after["judge_registration"] else "",
                            f"registrácia debatérov: {before['debater_registration']} → {after['debater_registration']}"
                            if before["debater_registration"] != after["debater_registration"] else "",
                            ("turnaje: " + "; ".join(changed_tournaments)) if changed_tournaments else "",
                            ("odkryté osoby: " + ", ".join(unhidden)) if unhidden else "",
                        ] if part
                    ),
                    data={"before": before, "after": after},
                )
        messages.success(request, _("Nastavenia zverejnenia boli uložené."))
        return redirect("publication_settings")

    groups = []
    for group_key, group_label in publication.GROUPS:
        rows = []
        for category in publication.CATEGORIES:
            if category.group != group_key:
                continue
            chosen = publication.normalize_audience(settings_row.categories.get(category.key))
            effective = publication.category_audience(category.key, settings_row)
            rows.append(
                {
                    "category": category,
                    "audience": chosen,
                    "effective": effective,
                    # Chosen wider than a requirement allows: say what holds it back.
                    "limited_by": [
                        publication.CATEGORY_BY_KEY[required].label
                        for required in category.requires
                        if effective != chosen
                        and publication.category_audience(required, settings_row) == effective
                    ],
                    "effective_label": publication.AUDIENCE_LABELS[effective],
                    "requires": [publication.CATEGORY_BY_KEY[r].label for r in category.requires],
                }
            )
        groups.append({"key": group_key, "label": group_label, "rows": rows})
    effective_audiences = [row["effective"] for group in groups for row in group["rows"]]

    _mark_public(tournaments, settings_row)

    return render(
        request,
        "registry/publication_settings.html",
        {
            "settings_row": settings_row,
            "registration_row": registration_row,
            "groups": groups,
            "audiences": publication.AUDIENCES,
            "public_count": effective_audiences.count(publication.AUDIENCE_PUBLIC),
            "signed_in_count": effective_audiences.count(publication.AUDIENCE_SIGNED_IN),
            "tournaments": tournaments,
            "tournament_total": _publication_tournaments().count(),
            "publication_choices": Tournament.PUBLICATION_CHOICES,
            "hidden_people": hidden_people,
        },
    )


def management_hub(request):
    if not user_can_access_management_hub(request.user):
        raise PermissionDenied
    return render(request, "registry/management_hub.html")


@permission_required("registry.manage_accreditation", raise_exception=True)
def assessor_authorization_list(request):
    query = request.GET.get("q", "").strip()
    queryset = JudgeProfile.objects.filter(
        active=True,
        accreditation_status=JudgeProfile.ACCREDITATION_ACTIVE,
        accreditation_level__gte=2,
    ).annotate(
        given_positive_assessment_count=Count(
            "feedbacks_given",
            filter=Q(
                feedbacks_given__ignored=False,
                feedbacks_given__source_type=Feedback.SOURCE_ADJUDICATOR,
                feedbacks_given__adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE,
            ),
            distinct=True,
        ),
        given_negative_assessment_count=Count(
            "feedbacks_given",
            filter=Q(
                feedbacks_given__ignored=False,
                feedbacks_given__source_type=Feedback.SOURCE_ADJUDICATOR,
                feedbacks_given__adjudicator_assessment=Feedback.ASSESSMENT_NEGATIVE,
            ),
            distinct=True,
        ),
    ).order_by("name", "primary_email")
    if query:
        queryset = queryset.filter(
            Q(name__icontains=query)
            | Q(primary_email__icontains=query)
            | Q(external_id__icontains=query)
        )

    if request.method == "POST":
        target_levels = {str(value) for value, _ in AssessorAuthorization.TARGET_LEVEL_CHOICES}
        judge_ids = request.POST.getlist("judge_ids")
        changed_count = 0
        with transaction.atomic():
            judges = list(JudgeProfile.objects.select_for_update().filter(
                pk__in=judge_ids,
                active=True,
                accreditation_status=JudgeProfile.ACCREDITATION_ACTIVE,
                accreditation_level__gte=2,
            ))
            judge_ids = [judge.pk for judge in judges]
            existing_authorizations = {
                (authorization.judge_profile_id, authorization.target_level): authorization
                for authorization in AssessorAuthorization.objects.filter(
                    judge_profile_id__in=judge_ids,
                    target_level__in=[value for value, _ in AssessorAuthorization.TARGET_LEVEL_CHOICES],
                )
            }
            to_create = []
            to_update = []
            updated_at = timezone.now()
            for judge in judges:
                selected_targets = {
                    int(value)
                    for value in request.POST.getlist(f"targets_{judge.pk}")
                    if value in target_levels
                }
                for target_level, _label in AssessorAuthorization.TARGET_LEVEL_CHOICES:
                    should_be_active = target_level in selected_targets
                    authorization = existing_authorizations.get((judge.pk, target_level))
                    if should_be_active:
                        if authorization is None:
                            to_create.append(
                                AssessorAuthorization(
                                    judge_profile=judge,
                                    target_level=target_level,
                                )
                            )
                            changed_count += 1
                            audit.record(
                                request.user, "authorization.granted", judge=judge,
                                summary=f"→ {target_level}",
                            )
                        elif not authorization.active:
                            authorization.active = True
                            authorization.updated_at = updated_at
                            to_update.append(authorization)
                            changed_count += 1
                            audit.record(
                                request.user, "authorization.granted", judge=judge,
                                obj=authorization, summary=f"→ {target_level}",
                            )
                    elif authorization and authorization.active:
                        authorization.active = False
                        authorization.updated_at = updated_at
                        to_update.append(authorization)
                        changed_count += 1
                        audit.record(
                            request.user, "authorization.revoked", judge=judge,
                            obj=authorization, summary=f"→ {target_level}",
                        )
            if to_create:
                AssessorAuthorization.objects.bulk_create(to_create)
            if to_update:
                AssessorAuthorization.objects.bulk_update(
                    to_update,
                    ["active", "updated_at"],
                )

        messages.success(
            request,
            _("Oprávnenia posudzovania boli uložené. Zmenené položky: %(count)s.")
            % {"count": changed_count},
        )
        return redirect(request.get_full_path())

    judges = list(queryset)
    active_authorizations = AssessorAuthorization.objects.filter(
        judge_profile__in=judges,
        active=True,
    ).values_list("judge_profile_id", "target_level")
    active_targets_by_judge = {}
    for judge_id, target_level in active_authorizations:
        active_targets_by_judge.setdefault(judge_id, set()).add(target_level)

    rows = []
    for judge in judges:
        rows.append(
            {
                "judge": judge,
                "active_targets": active_targets_by_judge.get(judge.pk, set()),
            }
        )

    context = {
        "rows": rows,
        "query": query,
        "target_levels": AssessorAuthorization.TARGET_LEVEL_CHOICES,
    }
    return render(request, "registry/assessor_authorization_list.html", context)


@permission_required("registry.manage_accreditation", raise_exception=True)
def judge_activity_management(request):
    query = request.GET.get("q", "").strip()
    active = request.GET.get("active", "active")
    queryset = JudgeProfile.objects.order_by("name", "primary_email")

    if query:
        queryset = queryset.filter(
            Q(name__icontains=query)
            | Q(primary_email__icontains=query)
            | Q(external_id__icontains=query)
        )
    if active == "inactive":
        queryset = queryset.filter(active=False)
    elif active == "all":
        pass
    else:
        active = "active"
        queryset = queryset.filter(active=True)

    if request.method == "POST":
        activity_payload = request.POST.get("activity_payload")
        if activity_payload:
            try:
                activity_rows = json.loads(activity_payload)
                active_by_judge_id = {
                    str(row["id"]): bool(row["active"])
                    for row in activity_rows
                    if isinstance(row, dict) and row.get("id")
                }
            except (TypeError, ValueError, KeyError):
                messages.error(request, _("Aktivitu profilov sa nepodarilo spracovať."))
                return redirect(request.get_full_path())
        else:
            judge_ids = request.POST.getlist("judge_ids")
            active_judge_ids = set(request.POST.getlist("active_judges"))
            active_by_judge_id = {
                str(judge_id): str(judge_id) in active_judge_ids for judge_id in judge_ids
            }

        changed_count = 0
        now = timezone.now()
        with transaction.atomic():
            judges = JudgeProfile.objects.select_for_update().filter(
                pk__in=active_by_judge_id.keys()
            )
            for judge in judges:
                should_be_active = active_by_judge_id[str(judge.pk)]
                if judge.active != should_be_active:
                    update_fields = ["active", "updated_at"]
                    if should_be_active:
                        judge.activity_baseline_at = now
                        update_fields.append("activity_baseline_at")
                    judge.active = should_be_active
                    judge.save(update_fields=update_fields)
                    changed_count += 1

        messages.success(
            request,
            _("Aktivita profilov bola uložená. Zmenené profily: %(count)s.")
            % {"count": changed_count},
        )
        return redirect(request.get_full_path())

    context = {
        "judges": queryset,
        "query": query,
        "active": active,
    }
    return render(request, "registry/judge_activity_management.html", context)


@permission_required("registry.manage_accreditation", raise_exception=True)
def judge_activity_deactivation(request):
    if request.method == "POST":
        deactivated = deactivate_inactive_judges(commit=True, user=request.user)
        messages.success(
            request,
            _("Automatická deaktivácia dokončená. Deaktivované profily: %(count)s.")
            % {"count": len(deactivated)},
        )
        return redirect("judge_activity_deactivation")

    candidates = automatic_deactivation_candidates()
    context = {
        "candidates": candidates,
        "candidate_count": len(candidates),
    }
    return render(request, "registry/judge_activity_deactivation.html", context)


@permission_required("registry.manage_accreditation", raise_exception=True)
def judge_activity_tournament_management(request):
    active_tab = request.GET.get("tab", "catalog").strip()
    if active_tab not in {"catalog", "tournaments"}:
        active_tab = "catalog"
    query = request.GET.get("q", "").strip()
    requested_league = request.GET.get("league", "").strip()
    requested_season = request.GET.get("season", "").strip()
    requested_region = request.GET.get("region", "").strip()
    unassigned = request.GET.get("unassigned", "") == "1"
    filter_league = _catalog_object(ActivityLeague.objects.all(), requested_league)
    filter_seasons = (
        ActivityLeagueSeason.objects.filter(league=filter_league)
        if filter_league
        else ActivityLeagueSeason.objects.none()
    )
    filter_season = _catalog_object(filter_seasons, requested_season)
    filter_regions = (
        ActivitySeasonRegion.objects.filter(season=filter_season)
        if filter_season
        else ActivitySeasonRegion.objects.none()
    )
    filter_region = _catalog_object(filter_regions, requested_region)

    if request.method == "POST":
        return _handle_activity_catalog_post(request)

    queryset = JudgeActivityTournament.objects.annotate(
        judge_count=Count("stats__judge_profile", distinct=True),
        chair_count=Coalesce(Sum("stats__chair_count"), 0),
        panellist_count=Coalesce(Sum("stats__panellist_count"), 0),
        unknown_count=Coalesce(Sum("stats__unknown_count"), 0),
        fsdl_count=Coalesce(Sum("stats__fsdl_count"), 0),
        trainee_count=Coalesce(Sum("stats__trainee_count"), 0),
        total_count=Coalesce(Sum("stats__total_count"), 0),
    ).select_related(
        "activity_season__league",
        "activity_region",
    ).order_by(
        "activity_season__league__name",
        "-activity_season__name",
        "activity_region__name",
        "-frozen_at",
        "tournament_name",
    )

    if query:
        queryset = queryset.filter(
            Q(tournament_name__icontains=query)
            | Q(tournament_short_name__icontains=query)
            | Q(tournament_slug__icontains=query)
            | Q(season_name__icontains=query)
            | Q(season__icontains=query)
            | Q(league__icontains=query)
            | Q(activity_season__league__name__icontains=query)
            | Q(activity_season__name__icontains=query)
            | Q(activity_region__name__icontains=query)
        )
    if filter_league:
        queryset = queryset.filter(activity_season__league=filter_league)
    if filter_season:
        queryset = queryset.filter(activity_season=filter_season)
    if filter_region:
        queryset = queryset.filter(activity_region=filter_region)
    if unassigned:
        queryset = queryset.filter(Q(activity_season__isnull=True) | Q(activity_region__isnull=True))

    page_obj = paginate(request, queryset, 50)
    tournaments = list(page_obj)
    for tournament in tournaments:
        judged_count = tournament.total_count + tournament.fsdl_count
        tournament.display_accredited_count = 0 if tournament.is_fsdl else judged_count
        tournament.display_fsdl_count = judged_count if tournament.is_fsdl else 0
        tournament.display_shadow_count = tournament.trainee_count
        tournament.display_total_count = (
            tournament.display_accredited_count
            + tournament.display_fsdl_count
            + tournament.display_shadow_count
        )

    activity_region_choices = list(
        ActivitySeasonRegion.objects.select_related("season__league").order_by(
            "season__league__name",
            "-season__name",
            "name",
        )
    )
    context = {
        "tournaments": tournaments,
        "page_obj": page_obj,
        "query": query,
        "activity_leagues": ActivityLeague.objects.prefetch_related("seasons__regions"),
        "catalog_league": filter_league
        or ActivityLeague.objects.filter(slug="sdl").first()
        or ActivityLeague.objects.order_by("name").first(),
        "filter_league": filter_league,
        "filter_season": filter_season,
        "filter_region": filter_region,
        "unassigned": unassigned,
        "filter_seasons": filter_seasons.order_by("-name"),
        "filter_regions": filter_regions.order_by("name"),
        "activity_season_choices": ActivityLeagueSeason.objects.select_related("league").order_by(
            "league__name",
            "-name",
        ),
        "activity_region_choices": activity_region_choices,
        "active_activity_catalog_tab": active_tab,
        "activity_region_options": [
            {
                "id": str(region.pk),
                "seasonId": str(region.season_id),
                "label": region.name,
            }
            for region in activity_region_choices
        ],
    }
    return render(request, "registry/judge_activity_tournament_management.html", context)


def _handle_activity_catalog_post(request):
    action = request.POST.get("action", "")
    if action == "save_tournaments":
        return _save_activity_tournament_catalog(request)
    model_actions = {
        "add_league": _add_activity_league,
        "rename_league": _rename_activity_league,
        "delete_league": _delete_activity_league,
        "add_season": _add_activity_season,
        "rename_season": _rename_activity_season,
        "delete_season": _delete_activity_season,
        "add_region": _add_activity_region,
        "rename_region": _rename_activity_region,
        "delete_region": _delete_activity_region,
    }
    handler = model_actions.get(action)
    if handler is None:
        messages.error(request, _("Neznáma akcia správy ligových dát."))
    else:
        handler(request)
    return redirect(request.get_full_path())


def _available_catalog_slug(queryset, name, fallback):
    base = (slugify(name) or fallback)[:72]
    candidate = base
    suffix = 2
    while queryset.filter(slug=candidate).exists():
        candidate = f"{base}-{suffix}"[:80]
        suffix += 1
    return candidate


def _add_activity_league(request):
    name = request.POST.get("name", "").strip()[:80]
    if not name:
        messages.error(request, _("Liga potrebuje názov."))
        return
    try:
        league = ActivityLeague.objects.create(
            name=name,
            slug=_available_catalog_slug(ActivityLeague.objects.all(), name, "liga"),
        )
    except IntegrityError:
        messages.error(request, _("Liga s týmto názvom už existuje."))
        return
    messages.success(request, _("Liga %(name)s bola pridaná.") % {"name": league.name})


def _rename_activity_league(request):
    league = get_object_or_404(ActivityLeague, pk=request.POST.get("league_id"))
    name = request.POST.get("name", "").strip()[:80]
    if not name:
        messages.error(request, _("Liga potrebuje názov."))
        return
    league.name = name
    try:
        league.save(update_fields=["name", "updated_at"])
    except IntegrityError:
        messages.error(request, _("Liga s týmto názvom už existuje."))
        return
    messages.success(request, _("Názov ligy bol uložený."))


def _delete_activity_league(request):
    league = get_object_or_404(ActivityLeague, pk=request.POST.get("league_id"))
    label = league.name
    try:
        league.delete()
    except ProtectedError:
        messages.error(request, _("Ligu najprv vyprázdni: stále má sezóny alebo turnaje."))
        return
    messages.success(request, _("Liga %(name)s bola odstránená.") % {"name": label})


def _add_activity_season(request):
    league = get_object_or_404(ActivityLeague, pk=request.POST.get("league_id"))
    name = request.POST.get("name", "").strip()[:40]
    if not name:
        messages.error(request, _("Sezóna potrebuje názov."))
        return
    try:
        season = ActivityLeagueSeason.objects.create(
            league=league,
            name=name,
            slug=_available_catalog_slug(league.seasons.all(), name, "sezona"),
        )
    except IntegrityError:
        messages.error(request, _("Táto liga už má sezónu s rovnakým názvom."))
        return
    messages.success(
        request,
        _("Sezóna %(season)s bola pridaná do ligy %(league)s.")
        % {"season": season.name, "league": league.name},
    )


def _rename_activity_season(request):
    season = get_object_or_404(ActivityLeagueSeason, pk=request.POST.get("season_id"))
    name = request.POST.get("name", "").strip()[:40]
    if not name:
        messages.error(request, _("Sezóna potrebuje názov."))
        return
    season.name = name
    try:
        season.save(update_fields=["name", "updated_at"])
    except IntegrityError:
        messages.error(request, _("Liga už má sezónu s rovnakým názvom."))
        return
    messages.success(request, _("Názov sezóny bol uložený."))


def _delete_activity_season(request):
    season = get_object_or_404(ActivityLeagueSeason, pk=request.POST.get("season_id"))
    label = str(season)
    try:
        season.delete()
    except ProtectedError:
        messages.error(request, _("Sezónu najprv vyprázdni: stále má regióny alebo turnaje."))
        return
    messages.success(request, _("Sezóna %(name)s bola odstránená.") % {"name": label})


def _add_activity_region(request):
    season = get_object_or_404(ActivityLeagueSeason, pk=request.POST.get("season_id"))
    name = request.POST.get("name", "").strip()[:80]
    if not name:
        messages.error(request, _("Región potrebuje názov."))
        return
    try:
        region = ActivitySeasonRegion.objects.create(
            season=season,
            name=name,
            slug=_available_catalog_slug(season.regions.all(), name, "region"),
        )
    except IntegrityError:
        messages.error(request, _("Táto sezóna už má región s rovnakým názvom."))
        return
    messages.success(request, _("Región %(name)s bol pridaný.") % {"name": region.name})


def _rename_activity_region(request):
    region = get_object_or_404(ActivitySeasonRegion, pk=request.POST.get("region_id"))
    name = request.POST.get("name", "").strip()[:80]
    if not name:
        messages.error(request, _("Región potrebuje názov."))
        return
    region.name = name
    try:
        region.save(update_fields=["name", "updated_at"])
    except IntegrityError:
        messages.error(request, _("Sezóna už má región s rovnakým názvom."))
        return
    messages.success(request, _("Názov regiónu bol uložený."))


def _delete_activity_region(request):
    region = get_object_or_404(ActivitySeasonRegion, pk=request.POST.get("region_id"))
    label = str(region)
    try:
        region.delete()
    except ProtectedError:
        messages.error(request, _("Región najprv vyprázdni: stále má priradené turnaje."))
        return
    messages.success(request, _("Región %(name)s bol odstránený.") % {"name": label})


def _save_activity_tournament_catalog(request):
    tournament_ids = request.POST.getlist("tournament_ids")
    fsdl_tournament_ids = set(request.POST.getlist("fsdl_tournament_ids"))
    posted_season_ids = [
        value
        for tournament_id in tournament_ids
        if (value := request.POST.get(f"activity_season_{tournament_id}", "")).isdigit()
    ]
    posted_region_ids = [
        value
        for tournament_id in tournament_ids
        if (value := request.POST.get(f"activity_region_{tournament_id}", "")).isdigit()
    ]
    seasons = {
        str(season.pk): season
        for season in ActivityLeagueSeason.objects.filter(pk__in=posted_season_ids)
    }
    regions = {
        str(region.pk): region
        for region in ActivitySeasonRegion.objects.select_related("season").filter(
            pk__in=posted_region_ids
        )
    }
    changed_count = 0
    invalid_count = 0
    with transaction.atomic():
        tournaments = JudgeActivityTournament.objects.select_for_update().filter(
            pk__in=tournament_ids
        )
        for tournament in tournaments:
            season = seasons.get(request.POST.get(f"activity_season_{tournament.pk}", ""))
            region = regions.get(request.POST.get(f"activity_region_{tournament.pk}", ""))
            if region and (season is None or region.season_id != season.pk):
                invalid_count += 1
                continue
            update_fields = []
            next_is_fsdl = str(tournament.pk) in fsdl_tournament_ids
            for field_name, value in (
                ("activity_season", season),
                ("activity_region", region if season else None),
            ):
                if getattr(tournament, f"{field_name}_id", None) != getattr(value, "pk", None):
                    setattr(tournament, field_name, value)
                    update_fields.append(field_name)
            if tournament.is_fsdl != next_is_fsdl:
                tournament.is_fsdl = next_is_fsdl
                update_fields.append("is_fsdl")
            if update_fields:
                tournament.save(update_fields=[*update_fields, "updated_at"])
                changed_count += 1
    if invalid_count:
        messages.error(
            request,
            _("Preskočené turnaje s regiónom mimo vybranej sezóny: %(count)s.")
            % {"count": invalid_count},
        )
    messages.success(
        request,
        _("Zaradenie turnajov bolo uložené. Zmenené turnaje: %(count)s.")
        % {"count": changed_count},
    )
    return redirect(request.get_full_path())


def filter_duplicate_suggestions(request, suggestions):
    confidence = request.GET.get("confidence", "").strip()
    query = request.GET.get("q", "").strip().casefold()
    active = request.GET.get("active", "all")
    only_activity = request.GET.get("activity", "") == "1"

    if confidence:
        suggestions = [
            suggestion
            for suggestion in suggestions
            if suggestion.confidence == confidence
        ]
    if query:
        suggestions = [
            suggestion
            for suggestion in suggestions
            if query
            in " ".join(
                [
                    suggestion.source.name,
                    suggestion.source.primary_email,
                    suggestion.source.external_id or "",
                    suggestion.target.name,
                    suggestion.target.primary_email,
                    suggestion.target.external_id or "",
                ]
            ).casefold()
        ]
    if active == "active":
        suggestions = [
            suggestion
            for suggestion in suggestions
            if suggestion.source.active and suggestion.target.active
        ]
    elif active == "inactive":
        suggestions = [
            suggestion
            for suggestion in suggestions
            if not suggestion.source.active or not suggestion.target.active
        ]
    if only_activity:
        suggestions = [
            suggestion for suggestion in suggestions if suggestion.has_activity_stats
        ]
    return suggestions


def parse_duplicate_pair(value):
    try:
        source_public_id, target_public_id = value.split(":", 1)
        source_uuid = uuid.UUID(source_public_id)
        target_uuid = uuid.UUID(target_public_id)
    except (TypeError, ValueError):
        raise Http404("Neplatný merge pár.")
    source = get_object_or_404(JudgeProfile, public_id=source_uuid)
    target = get_object_or_404(JudgeProfile, public_id=target_uuid)
    if source.pk == target.pk:
        raise Http404("Neplatný merge pár.")
    return source, target


@permission_required("registry.merge_judgeprofile", raise_exception=True)
def judge_duplicate_profiles(request):
    suggestions = duplicate_profile_suggestions(
        include_ignored=request.GET.get("ignored") == "show"
    )
    suggestions = filter_duplicate_suggestions(request, suggestions)
    leftovers = leftover_merged_profiles()
    import_pairs, import_skipped = find_import_duplicate_pairs()
    context = {
        "suggestions": suggestions,
        "leftovers": leftovers,
        "import_pairs": import_pairs,
        "import_skipped": import_skipped,
        "unauthorized_assessment_count": unauthorized_open_assessments().count(),
        "confidence": request.GET.get("confidence", ""),
        "query": request.GET.get("q", ""),
        "active": request.GET.get("active", "all"),
        "activity": request.GET.get("activity", ""),
        "ignored": request.GET.get("ignored", ""),
    }
    return render(request, "registry/judge_duplicate_profiles.html", context)


@permission_required("registry.merge_judgeprofile", raise_exception=True)
@require_POST
def judge_duplicate_profiles_merge(request):
    pair_values = request.POST.getlist("merge_pairs")
    if not pair_values:
        messages.error(request, _("Vyber aspoň jeden návrh na spojenie."))
        return redirect("judge_duplicate_profiles")

    merged_count = 0
    deleted_count = 0
    leftover_count = 0
    # All selected pairs merge in one transaction: chained pairs (A→B, B→C)
    # resolve against each other's results, and an unexpected error undoes
    # the whole batch instead of leaving it half merged.
    with transaction.atomic():
        for pair_value in pair_values:
            try:
                source, target = parse_duplicate_pair(pair_value)
            except Http404:
                # One side was already merged away by an earlier pair.
                messages.warning(
                    request,
                    _("Jeden pár bol preskočený: profil už bol spojený s iným."),
                )
                continue
            try:
                result = merge_judge_profiles(source, target, request.user)
            except MergeBlockedError as exc:
                messages.error(request, str(exc))
                continue
            merged_count += 1
            if result.source_deleted:
                deleted_count += 1
            else:
                leftover_count += 1

    message = _(
        "Spojené návrhy: %(merged)s. Zmazané prázdne profily: %(deleted)s."
    ) % {"merged": merged_count, "deleted": deleted_count}
    if leftover_count:
        message += " " + _("Zvyšné profily po spojení na kontrolu: %(count)s.") % {
            "count": leftover_count
        }
        messages.warning(request, message)
    else:
        messages.success(request, message)
    return redirect("judge_duplicate_profiles")


@permission_required("registry.merge_judgeprofile", raise_exception=True)
@require_POST
@transaction.atomic
def judge_duplicate_profiles_repair_import(request):
    result = repair_import_duplicates(user=request.user)
    recalculated = result.recalculated_on_merge + len(result.recalculated_changes)
    message = _(
        "Spojené duplikáty z importu: %(merged)s. Prepočítané posudky: %(recalculated)s."
    ) % {"merged": len(result.merged), "recalculated": recalculated}
    if result.skipped:
        message += " " + _(
            "Na ručnú kontrolu: %(count)s (duplikát má ručne nastavené údaje)."
        ) % {"count": len(result.skipped)}
        messages.warning(request, message)
    else:
        messages.success(request, message)
    return redirect("judge_duplicate_profiles")


@permission_required("registry.merge_judgeprofile", raise_exception=True)
@require_POST
def judge_duplicate_profiles_ignore(request):
    source, target = parse_duplicate_pair(request.POST.get("pair", ""))
    pair_key = duplicate_pair_key(source, target)
    public_ids = sorted([str(source.public_id), str(target.public_id)])
    profile_a = source if str(source.public_id) == public_ids[0] else target
    profile_b = target if profile_a.pk == source.pk else source
    JudgeProfileMergeIgnore.objects.update_or_create(
        pair_key=pair_key,
        defaults={
            "profile_a_public_id": profile_a.public_id,
            "profile_b_public_id": profile_b.public_id,
            "profile_a_name": profile_a.name,
            "profile_b_name": profile_b.name,
            "note": request.POST.get("note", "").strip(),
            "created_by": request.user,
        },
    )
    messages.success(request, _("Návrh bol skrytý ako falošná zhoda."))
    return redirect("judge_duplicate_profiles")


@permission_required("registry.merge_judgeprofile", raise_exception=True)
@require_POST
def judge_duplicate_profiles_delete_leftover(request):
    try:
        public_id = uuid.UUID(request.POST.get("public_id", ""))
    except (TypeError, ValueError):
        raise Http404("Neplatný profil.")
    judge = get_object_or_404(JudgeProfile, public_id=public_id, active=False)
    deleted, reason = delete_leftover_merged_profile(judge, request.user)
    if deleted:
        messages.success(request, _("Zvyšný profil po spojení bol zmazaný."))
    else:
        messages.error(request, _("Profil sa nedá zmazať: %(reason)s") % {"reason": reason})
    return redirect("judge_duplicate_profiles")


@permission_required("registry.view_judgeprofile", raise_exception=True)
def judge_detail(request, public_id):
    """The staff person page: Rozhodca (status, evidence, actions) and Debatér."""
    judge = get_object_or_404(JudgeProfile, public_id=public_id)
    context = build_judge_detail_context(request, judge)
    return render(request, "registry/judge_detail.html", context)


@permission_required("registry.view_judgeprofile", raise_exception=True)
def judge_activity_detail(request, public_id):
    judge = get_object_or_404(JudgeProfile, public_id=public_id)
    all_tournaments = JudgeActivityTournament.objects.filter(stats__judge_profile=judge)
    catalog_state = activity_catalog_filter_state(request, all_tournaments)
    all_stats = judge.activity_stats.select_related(
        "activity_tournament",
        "activity_tournament__activity_season__league",
        "activity_tournament__activity_region",
    )
    activity_stats, filter_values = filtered_activity_stats(
        request,
        all_stats,
        catalog_state,
    )
    activity_stats = activity_stats.annotate(
        display_accredited_count=accredited_activity_count_expr(),
        display_fsdl_count=fsdl_activity_count_expr(),
        display_total_count=overall_activity_count_expr(),
    )
    activity_stats = activity_stats.order_by(
        "-activity_tournament__frozen_at",
        "-activity_tournament__updated_at",
        "activity_tournament__tournament_name",
    )
    page_obj = paginate(request, activity_stats, 30)
    context = {
        "judge": judge,
        "activity_stats": activity_stats,
        "page_obj": page_obj,
        "activity_totals": aggregate_activity_stats(activity_stats),
        "activity_all_totals": aggregate_activity_stats(all_stats),
        "activity_leagues": catalog_state["leagues"],
        "activity_seasons": catalog_state["season_options"],
        "activity_regions": catalog_state["region_options"],
        "activity_tournaments": catalog_state["tournament_options"],
        "activity_filter_catalog": activity_filter_catalog_payload(all_tournaments),
        "selected_activity_league": catalog_state["selected_league"],
        "selected_activity_season": catalog_state["selected_activity_season"],
        "selected_activity_region": catalog_state["selected_region"],
        "activity_roles": ACTIVITY_ROLE_LABELS.items(),
        **filter_values,
    }
    return render(request, "registry/judge_activity_detail.html", context)


@permission_required("registry.view_judgeprofile", raise_exception=True)
def judge_detail_section(request, public_id, section):
    """Old fragment URL: sections now live on the page itself (?section=)."""
    judge = get_object_or_404(JudgeProfile, public_id=public_id)
    section = LEGACY_JUDGE_SECTIONS.get(section, section)
    if section not in JUDGE_SECTION_SLUGS:
        raise Http404("Neznáma sekcia")
    params = request.GET.copy()
    params["section"] = section
    return redirect(judge_section_url(judge, section, params))


def judge_historical_statistics(judge):
    milestones = list(
        judge.historical_accreditation_milestones.select_related(
            "activity_tournament", "season"
        ).order_by("level", "achieved_on")
    )
    imported_levels = {milestone.level for milestone in milestones}
    missing_levels = [
        level
        for level in range(1, judge.accreditation_level + 1)
        if level not in imported_levels
    ]
    season_rows = {}
    tournament_rows = {}
    records = (
        JudgeActivityRoundRecord.objects.filter(judge_profile=judge)
        .select_related("activity_tournament")
        .order_by(
            "-activity_tournament__season",
            "-activity_tournament__frozen_at",
            "activity_tournament__tournament_short_name",
            "round_number",
        )
    )
    for record in records:
        tournament = record.activity_tournament
        season = tournament.season or _("Nezaradené")
        season_row = season_rows.setdefault(
            season,
            {"season": season, "shadow": 0, "level_one": 0, "level_two": 0, "level_three": 0},
        )
        tournament_row = tournament_rows.setdefault(
            tournament.pk,
            {
                "tournament": tournament,
                "label": activity_tournament_display(tournament),
                "season": season,
                "date": tournament.frozen_at,
                "shadow": 0,
                "level_one": 0,
                "level_two": 0,
                "level_three": 0,
            },
        )
        if record.observed_level == 0:
            season_row["shadow"] += 1
            tournament_row["shadow"] += 1
        elif record.observed_level == 1:
            season_row["level_one"] += 1
            tournament_row["level_one"] += 1
        elif record.observed_level == 2:
            season_row["level_two"] += 1
            tournament_row["level_two"] += 1
        elif record.observed_level == 3:
            season_row["level_three"] += 1
            tournament_row["level_three"] += 1

    for row in [*season_rows.values(), *tournament_rows.values()]:
        row["total"] = row["level_one"] + row["level_two"] + row["level_three"]
    return {
        "historical_milestones": milestones,
        "missing_historical_levels": missing_levels,
        "historical_season_rows": sorted(
            season_rows.values(), key=lambda row: row["season"], reverse=True
        ),
        "historical_tournament_rows": list(tournament_rows.values())[:100],
    }


def manual_answers_from_form(form):
    answers = form.cleaned_data["answers_json"]
    if answers:
        return answers

    comment = form.cleaned_data.get("comment") or ""
    if form.source_type == Feedback.SOURCE_ADJUDICATOR:
        assessment = form.cleaned_data["adjudicator_assessment"]
        # Stored answers stay in Slovak regardless of the UI language.
        with translation.override(settings.LANGUAGE_CODE):
            assessment_label = str(
                dict(Feedback.ASSESSMENT_CHOICES).get(assessment, assessment)
            )
        built_answers = [
            {
                "question_reference": "assessment",
                "question_text": "Aký je výsledok posudku?",
                "answer_type": "choice",
                "raw_value": assessment_label,
                "value": assessment_label,
            }
        ]
        if comment:
            built_answers.append(
                {
                    "question_reference": "assessment_comment",
                    "question_text": "Odôvodnenie posudku",
                    "answer_type": "text",
                    "raw_value": comment,
                    "value": comment,
                }
            )
        return built_answers

    return [
        {
            "question_reference": "comment",
            "question_text": "Komentár",
            "answer_type": "text",
            "raw_value": comment,
            "value": comment,
        }
    ]


@transaction.atomic
def save_manual_feedback(form, judge, instance=None):
    is_new = instance is None
    source_type = form.source_type
    source_created_at = form.cleaned_data["source_created_at"]
    if timezone.is_naive(source_created_at):
        source_created_at = timezone.make_aware(source_created_at)
    source_judge = (
        form.cleaned_data["source_judge_profile"]
        if source_type == Feedback.SOURCE_ADJUDICATOR
        else None
    )
    source_display_name = (
        source_judge.name
        if source_judge
        else form.cleaned_data.get("source_display_name", "")
    )
    ignored = form.cleaned_data["ignored"]
    assessment = (
        form.cleaned_data["adjudicator_assessment"]
        if source_type == Feedback.SOURCE_ADJUDICATOR
        else ""
    )
    answers = manual_answers_from_form(form)
    manual_payload = {
        "source_system": "manual",
        "feedback_id": str(instance.source_feedback_id if instance else uuid.uuid4()),
        "source_type": source_type,
        "judge_profile": str(judge.public_id),
        "source_judge_profile": str(source_judge.public_id) if source_judge else "",
        "source_display_name": source_display_name,
        "tournament": form.cleaned_data["tournament"].id,
        "source_created_at": source_created_at.isoformat(),
        "answers": answers,
    }
    digest = payload_hash(manual_payload)
    metadata = build_assessment_metadata(
        judge, source_judge, source_type, assessment, source_created_at, ignored
    )
    if (
        instance
        and instance.assessment_cycle_id
        and instance.assessment_cycle
        and instance.assessment_cycle.ended_at
    ):
        metadata["assessment_cycle"] = instance.assessment_cycle
        metadata["assessment_counts_toward_accreditation"] = False
        metadata["assessment_ineligibility_reason"] = "archived cycle"

    feedback = instance or Feedback(
        source_system="manual",
        source_feedback_id=f"manual:{uuid.uuid4()}",
        idempotency_key=f"manual:feedback:{uuid.uuid4()}",
    )
    feedback.judge_profile = judge
    feedback.source_judge_profile = source_judge
    feedback.tournament = form.cleaned_data["tournament"]
    feedback.round_abbreviation = form.cleaned_data.get("round_abbreviation", "")
    feedback.round_name = form.cleaned_data.get("round_name", "")
    feedback.debate_id = form.cleaned_data.get("debate_id")
    feedback.source_type = source_type
    feedback.source_local_id = str(source_judge.public_id) if source_judge else ""
    feedback.source_display_name = source_display_name
    feedback.target_judge_role = form.cleaned_data.get("target_judge_role", "")
    feedback.adjudicator_assessment = assessment
    feedback.confirmed = form.cleaned_data["confirmed"]
    feedback.ignored = ignored
    feedback.confirmed_at = source_created_at if form.cleaned_data["confirmed"] else None
    feedback.source_created_at = source_created_at
    feedback.source_updated_at = timezone.now()
    feedback.raw_payload_hash = digest
    for field, value in metadata.items():
        setattr(feedback, field, value)
    feedback.save()
    replace_answers(feedback, answers)
    if is_new:
        record_feedback_activity(feedback)
    return feedback


@permission_required("registry.add_feedback", raise_exception=True)
def judge_feedback_create(request, public_id, source_type):
    if source_type not in {Feedback.SOURCE_ADJUDICATOR, Feedback.SOURCE_TEAM}:
        raise Http404("Neznámy typ záznamu")
    judge = get_object_or_404(JudgeProfile, public_id=public_id)
    if request.method == "POST":
        form = ManualFeedbackForm(
            request.POST,
            judge=judge,
            source_type=source_type,
            simple_adjudicator=source_type == Feedback.SOURCE_ADJUDICATOR,
        )
        if form.is_valid():
            feedback = save_manual_feedback(form, judge)
            messages.success(request, _("Záznam bol uložený."))
            return redirect(judge_section_url(feedback.judge_profile, feedback_section(feedback)))
    else:
        now = timezone.localtime(timezone.now()).strftime("%Y-%m-%dT%H:%M")
        form = ManualFeedbackForm(
            judge=judge,
            source_type=source_type,
            simple_adjudicator=source_type == Feedback.SOURCE_ADJUDICATOR,
            initial={"source_created_at": now, "confirmed": True},
        )
    title = (
        _("Pridať posudok")
        if source_type == Feedback.SOURCE_ADJUDICATOR
        else _("Pridať spätnú väzbu")
    )
    return render(
        request,
        "registry/feedback_form.html",
        {
            "form": form,
            "judge": judge,
            "title": title,
            "source_type": source_type,
            "feedback": None,
            "simple_adjudicator_form": source_type == Feedback.SOURCE_ADJUDICATOR,
        },
    )


@permission_required("registry.change_feedback", raise_exception=True)
def feedback_edit(request, feedback_id):
    feedback = get_object_or_404(
        Feedback.objects.select_related(
            "judge_profile", "source_judge_profile", "tournament"
        ).prefetch_related("answers"),
        pk=feedback_id,
    )
    judge = feedback.judge_profile
    if request.method == "POST":
        form = ManualFeedbackForm(
            request.POST,
            judge=judge,
            source_type=feedback.source_type,
            current_source_judge=feedback.source_judge_profile,
        )
        if form.is_valid():
            with transaction.atomic():
                save_manual_feedback(form, judge, instance=feedback)
                audit.record(
                    request.user, "feedback.edited", judge=judge, obj=feedback,
                    summary=f"{feedback.source_type} / {feedback.adjudicator_assessment or '-'}"
                    f" / ignored={feedback.ignored}",
                )
            messages.success(request, _("Záznam bol upravený."))
            return redirect(judge_section_url(judge, feedback_section(feedback)))
    else:
        form = ManualFeedbackForm(
            judge=judge,
            source_type=feedback.source_type,
            current_source_judge=feedback.source_judge_profile,
            initial=feedback_form_initial(feedback),
        )
    return render(
        request,
        "registry/feedback_form.html",
        {
            "form": form,
            "judge": judge,
            "title": _("Upraviť záznam"),
            "source_type": feedback.source_type,
            "feedback": feedback,
            "simple_adjudicator_form": False,
        },
    )


@permission_required("registry.delete_feedback", raise_exception=True)
@require_POST
def feedback_delete(request, feedback_id):
    feedback = get_object_or_404(
        Feedback.objects.select_related("judge_profile"),
        pk=feedback_id,
    )
    judge = feedback.judge_profile
    with transaction.atomic():
        audit.record(
            request.user, "feedback.deleted", judge=judge, obj=feedback,
            summary=f"{feedback.source_type} / {feedback.adjudicator_assessment or '-'}",
            data={
                "source_system": feedback.source_system,
                "source_feedback_id": feedback.source_feedback_id,
                "tournament_id": feedback.tournament_id,
                "source_judge_profile_id": feedback.source_judge_profile_id,
            },
        )
        feedback.delete()
    if feedback.source_type == Feedback.SOURCE_ADJUDICATOR:
        messages.success(request, _("Posudok bol vymazaný."))
    else:
        messages.success(request, _("Spätná väzba bola vymazaná."))
    return redirect(judge_section_url(judge, feedback_section(feedback)))


JUDGE_SECTIONS = (
    ("profile", gettext_lazy("Údaje profilu")),
    ("received-current", gettext_lazy("Aktuálne posudky")),
    ("received-expired", gettext_lazy("Expirované posudky")),
    ("received-archived", gettext_lazy("Archivované posudky z minulých cyklov")),
    ("received-all", gettext_lazy("Všetky posudky o profile")),
    ("team", gettext_lazy("Spätné väzby od tímov")),
    ("given", gettext_lazy("Udelené posudky")),
    ("complaints", gettext_lazy("Sťažnosti")),
    ("history", gettext_lazy("História akreditácie")),
    ("statistics", gettext_lazy("Štatistiky")),
)
JUDGE_SECTION_SLUGS = {slug for slug, _label in JUDGE_SECTIONS}
# The desktop category rail: (group title, [(slug, short label)], add-record type).
JUDGE_RAIL_GROUPS = (
    (
        gettext_lazy("Posudky o profile"),
        (
            ("received-current", gettext_lazy("Aktuálne")),
            ("received-expired", gettext_lazy("Expirované")),
            ("received-archived", gettext_lazy("Archivované")),
            ("received-all", gettext_lazy("Všetky")),
        ),
        "adjudicator",
    ),
    (
        gettext_lazy("Spätné väzby"),
        (
            ("team", gettext_lazy("Spätné väzby")),
            ("given", gettext_lazy("Udelené posudky")),
        ),
        "team",
    ),
    (
        gettext_lazy("Správa"),
        (
            ("profile", gettext_lazy("Údaje profilu")),
            ("complaints", gettext_lazy("Sťažnosti")),
            ("history", gettext_lazy("História")),
            ("statistics", gettext_lazy("Štatistiky")),
        ),
        None,
    ),
)
# Sections of the old JavaScript panel that moved.
LEGACY_JUDGE_SECTIONS = {"actions": "history"}
JUDGE_ASSESSMENT_SECTIONS = {
    "received-current",
    "received-expired",
    "received-archived",
    "received-all",
    "given",
}
JUDGE_TAB_JUDGE = "rozhodca"
JUDGE_TAB_DEBATER = "debater"


def judge_section_url(judge, section=None, params=None):
    """judge_detail opened at one section, keeping the feedback filters."""
    url = reverse("judge_detail", args=[judge.public_id])
    params = params.copy() if params is not None else QueryDict(mutable=True)
    for key in ("tab", "section"):
        params.pop(key, None)
    if section in JUDGE_SECTION_SLUGS:
        params["section"] = section
    query = params.urlencode()
    if query:
        url = f"{url}?{query}"
    if section in JUDGE_SECTION_SLUGS:
        url = f"{url}#sekcia-{section}"
    return url


def feedback_section(feedback):
    """The judge page section that lists this record."""
    if feedback.source_type == Feedback.SOURCE_ADJUDICATOR:
        return "received-all"
    if feedback.source_type == Feedback.SOURCE_TEAM:
        return "team"
    return None


def judge_detail_redirect(request, judge, default=None):
    """After a POST on the judge page, go back to the section it came from."""
    section = request.POST.get("section", "")
    if section not in JUDGE_SECTION_SLUGS:
        section = default
    return redirect(judge_section_url(judge, section))


def _judge_debater_tab(request, judge):
    """The Debatér tab: the person page's career, in staff mode."""
    if judge.person_id is None:
        return None
    from .models import PublicationSettings
    from .public_people import MODE_PUBLIC, MODE_STAFF, _viewer, debater_career

    mode = MODE_STAFF if publication.is_staff_viewer(request.user) else MODE_PUBLIC
    viewer = _viewer(request.user, PublicationSettings.load(), mode)
    debater = debater_career(judge.person, viewer)
    if debater is None:
        return None
    return {
        "debater": debater,
        "staff": viewer.markers,
        "careers_marker": publication.staff_marker("debater_careers", settings=viewer.settings)
        if viewer.markers else None,
    }


def build_judge_detail_context(request, judge):
    now = timezone.now()
    summary = accreditation_summary(judge, now)
    cycle = summary["cycle"]

    debater_tab = _judge_debater_tab(request, judge)
    tabs = [{"slug": JUDGE_TAB_JUDGE, "label": _("Rozhodca")}]
    if debater_tab:
        tabs.append({"slug": JUDGE_TAB_DEBATER, "label": _("Debatér")})
    current_tab = JUDGE_TAB_JUDGE
    if request.GET.get("tab") == JUDGE_TAB_DEBATER and debater_tab:
        current_tab = JUDGE_TAB_DEBATER

    section = request.GET.get("section", "")
    section = LEGACY_JUDGE_SECTIONS.get(section, section)
    if section not in JUDGE_SECTION_SLUGS:
        section = ""

    profile_default_ignored = "all"
    received_feedbacks = filter_feedback_queryset(
        request,
        judge.feedbacks.select_related(
            "tournament", "source_judge_profile", "assessment_cycle"
        ).prefetch_related("answers"),
        default_ignored=profile_default_ignored,
    )
    given_feedbacks_queryset = filter_feedback_queryset(
        request,
        judge.feedbacks_given.select_related(
            "judge_profile", "tournament", "assessment_cycle"
        ).prefetch_related("answers"),
        default_ignored=profile_default_ignored,
    )

    all_received_assessments = received_feedbacks.filter(
        source_type=Feedback.SOURCE_ADJUDICATOR
    )
    current_assessments = list(
        all_received_assessments.filter(
            assessment_cycle=cycle,
            assessment_expires_at__gt=now,
        )
    )
    expired_assessments = list(
        all_received_assessments.filter(
            assessment_cycle=cycle,
            assessment_expires_at__lte=now,
        )
    )
    archived_assessments = list(
        all_received_assessments.filter(assessment_cycle__ended_at__isnull=False)
    )
    all_assessments = list(all_received_assessments)
    team_feedbacks = list(received_feedbacks.filter(source_type=Feedback.SOURCE_TEAM))
    given_assessments = list(
        given_feedbacks_queryset.filter(
            ignored=False, source_type=Feedback.SOURCE_ADJUDICATOR
        )
    )
    for rows in [
        current_assessments,
        expired_assessments,
        archived_assessments,
        all_assessments,
        team_feedbacks,
        given_assessments,
    ]:
        decorate_feedback_records(rows, now)

    events = list(judge.accreditation_events.select_related("created_by")[:100])
    complaints = list(judge.complaints.all()[:100])
    visible_proposals = list(
        judge.accreditation_proposals.select_related("proposed_by", "decided_by")
        .filter(hidden_after_approval=False)
        .order_by("-proposed_at", "-created_at")[:100]
    )
    pending_proposal = next(
        (
            proposal
            for proposal in visible_proposals
            if proposal.status == AccreditationProposal.STATUS_PENDING
            and proposal.target_level == judge.next_accreditation_level
        ),
        None,
    )
    historical = judge_historical_statistics(judge)

    record_rows = {
        "received-current": current_assessments,
        "received-expired": expired_assessments,
        "received-archived": archived_assessments,
        "received-all": all_assessments,
        "team": team_feedbacks,
        "given": given_assessments,
    }
    counts = {
        **{slug: len(rows) for slug, rows in record_rows.items()},
        "complaints": len(complaints),
        "history": len(events) + len(visible_proposals),
        "statistics": len(historical["historical_milestones"]),
    }
    sections = []
    for slug, label in JUDGE_SECTIONS:
        rows = record_rows.get(slug)
        sections.append({
            "slug": slug,
            "label": label,
            "count": counts.get(slug),
            "open": slug == section,
            "is_records": rows is not None,
            "is_assessment": slug in JUDGE_ASSESSMENT_SECTIONS,
            "rows": rows or [],
            "groups": group_assessments_by_target(rows)
            if rows and slug in JUDGE_ASSESSMENT_SECTIONS else [],
            "url": judge_section_url(judge, slug, request.GET),
        })

    by_slug = {item["slug"]: item for item in sections}
    rail_groups = [
        {
            "label": label,
            "links": [{**by_slug[slug], "short_label": short} for slug, short in links],
            "add_type": add_type,
        }
        for label, links, add_type in JUDGE_RAIL_GROUPS
    ]

    user = request.user
    can_manage = user.has_perm("registry.manage_accreditation")
    return {
        "judge": judge,
        "summary": summary,
        "cycle": cycle,
        "tabs": tabs if len(tabs) > 1 else [],
        "current_tab": current_tab,
        "active_section": section,
        "sections": sections,
        "rail_groups": rail_groups,
        "current_ignored": request.GET.get("ignored", profile_default_ignored),
        "ignored_default": profile_default_ignored,
        "filters_active": any(
            request.GET.get(key) for key in ("q", "tournament", "season", "source_type", "assessment", "question")
        )
        or request.GET.get("ignored", profile_default_ignored) != profile_default_ignored,
        "events": events,
        "complaints": complaints,
        "visible_proposals": visible_proposals,
        "pending_proposal": pending_proposal,
        "action_form": AccreditationActionForm(),
        "proposal_form": AccreditationProposalForm(),
        "complaint_form": ComplaintForm(),
        "can_manage": can_manage,
        "has_actions": can_manage
        or user.has_perm("registry.merge_judgeprofile")
        or user.has_perm("registry.add_feedback")
        or user.has_perm("registry.add_complaint"),
        "person_url": reverse("person_detail", args=[judge.person.public_id])
        if judge.person_id and judge.person.merged_into_id is None else None,
        **judge_status_context(judge, summary),
        **(debater_tab or {}),
        **historical,
        **filter_context(),
    }


@permission_required("registry.manage_accreditation", raise_exception=True)
@require_POST
def judge_propose_accreditation(request, public_id):
    judge = get_object_or_404(JudgeProfile, public_id=public_id)
    form = AccreditationProposalForm(request.POST)
    if form.is_valid():
        try:
            proposal, created = propose_accreditation_increase(
                judge, request.user, form.cleaned_data["proposal_note"]
            )
            if created:
                messages.success(request, _("Návrh na zvýšenie bol odoslaný."))
            else:
                messages.info(request, _("Tento návrh už čaká na rozhodnutie."))
            if request.user.has_perm("registry.decide_accreditationproposal"):
                return redirect("accreditation_proposal_detail", proposal_id=proposal.id)
        except ValueError as exc:
            messages.error(request, str(exc))
    return judge_detail_redirect(request, judge, "history")


@permission_required("registry.manage_accreditation", raise_exception=True)
@require_POST
def judge_decrease_accreditation(request, public_id):
    judge = get_object_or_404(JudgeProfile, public_id=public_id)
    form = AccreditationActionForm(request.POST)
    if form.is_valid():
        try:
            decrease_accreditation(judge, request.user, form.cleaned_data["note"])
            judge.refresh_from_db(fields=["accreditation_level"])
            messages.success(
                request,
                _("Akreditácia znížená na %(level)s.")
                % {"level": judge.get_accreditation_level_display()},
            )
        except ValueError as exc:
            messages.error(request, str(exc))
    return judge_detail_redirect(request, judge, "history")


@permission_required("registry.manage_accreditation", raise_exception=True)
@require_POST
def judge_suspend_accreditation(request, public_id):
    judge = get_object_or_404(JudgeProfile, public_id=public_id)
    form = AccreditationActionForm(request.POST)
    if form.is_valid():
        review_case, created = open_accreditation_review_case(
            judge,
            AccreditationReviewCase.KIND_SUSPENSION_REVIEW,
            judge.accreditation_level,
            user=request.user,
            note=form.cleaned_data["note"],
        )
        if created:
            messages.success(request, _("Kontrola pozastavenia bola otvorená."))
        else:
            messages.info(request, _("Tento návrh na pozastavenie už je v kontrole."))
        if request.user.has_perm("registry.decide_accreditationproposal"):
            return redirect("accreditation_review_detail", review_id=review_case.id)
    return judge_detail_redirect(request, judge, "history")


@permission_required("registry.manage_accreditation", raise_exception=True)
@require_POST
def judge_restore_accreditation(request, public_id):
    judge = get_object_or_404(JudgeProfile, public_id=public_id)
    form = AccreditationActionForm(request.POST)
    if form.is_valid():
        try:
            set_accreditation_status(
                judge,
                JudgeProfile.ACCREDITATION_ACTIVE,
                request.user,
                form.cleaned_data["note"],
            )
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, _("Akreditácia bola obnovená."))
    return judge_detail_redirect(request, judge, "history")


@permission_required("registry.manage_accreditation", raise_exception=True)
@require_POST
def judge_toggle_profile_activity(request, public_id):
    judge = get_object_or_404(JudgeProfile, public_id=public_id)
    if judge.active:
        judge.active = False
        judge.save(update_fields=["active", "updated_at"])
        AccreditationEvent.objects.create(
            judge_profile=judge,
            action=AccreditationEvent.ACTION_NOTE,
            note="Profil bol manuálne deaktivovaný.",
            created_by=request.user,
        )
        messages.success(request, _("Profil bol deaktivovaný."))
    else:
        now = timezone.now()
        judge.active = True
        judge.activity_baseline_at = now
        judge.save(update_fields=["active", "activity_baseline_at", "updated_at"])
        AccreditationEvent.objects.create(
            judge_profile=judge,
            action=AccreditationEvent.ACTION_NOTE,
            note="Profil bol manuálne aktivovaný.",
            created_by=request.user,
        )
        messages.success(request, _("Profil bol aktivovaný."))
    return judge_detail_redirect(request, judge, "profile")


@permission_required("registry.add_judgeprofile", raise_exception=True)
def judge_profile_create(request):
    if request.method == "POST":
        form = JudgeProfileCreateForm(request.POST, can_decide=user_can_decide(request.user))
        if form.is_valid():
            judge = form.save(commit=False)
            if judge.active:
                judge.activity_baseline_at = timezone.now()
            judge.save()
            AccreditationEvent.objects.create(
                judge_profile=judge,
                action=AccreditationEvent.ACTION_NOTE,
                note="Profil bol manuálne vytvorený.",
                created_by=request.user,
            )
            audit.record(
                request.user, "profile.created", judge=judge, obj=judge,
                summary=f"level={judge.accreditation_level}",
            )
            messages.success(request, _("Profil bol vytvorený."))
            return redirect("judge_detail", public_id=judge.public_id)
    else:
        form = JudgeProfileCreateForm(can_decide=user_can_decide(request.user))
    return render(
        request,
        "registry/judge_profile_form.html",
        {
            "form": form,
            "judge": None,
            "title": _("Nový profil"),
            "submit_label": _("Vytvoriť profil"),
            "cancel_url": reverse("judge_list"),
        },
    )


@permission_required("registry.manage_accreditation", raise_exception=True)
def judge_profile_edit(request, public_id):
    judge = get_object_or_404(JudgeProfile, public_id=public_id)
    was_active = judge.active
    if request.method == "POST":
        form = JudgeProfileForm(
            request.POST, instance=judge, can_decide=user_can_decide(request.user)
        )
        if form.is_valid():
            judge = form.save(commit=False)
            if not was_active and judge.active:
                judge.activity_baseline_at = timezone.now()
            judge.save()
            AccreditationEvent.objects.create(
                judge_profile=judge,
                action=AccreditationEvent.ACTION_NOTE,
                note="Profil bol manuálne upravený.",
                created_by=request.user,
            )
            audit.record(
                request.user, "profile.edited", judge=judge, obj=judge,
                summary=", ".join(form.changed_data),
            )
            messages.success(request, _("Profil bol uložený."))
            return redirect(judge_section_url(judge, "profile"))
    else:
        form = JudgeProfileForm(instance=judge, can_decide=user_can_decide(request.user))
    return render(
        request,
        "registry/judge_profile_form.html",
        {
            "form": form,
            "judge": judge,
            "title": _("Upraviť profil"),
            "submit_label": _("Uložiť profil"),
            "cancel_url": reverse("judge_detail", args=[judge.public_id]),
        },
    )


@permission_required("registry.add_complaint", raise_exception=True)
@require_POST
def judge_add_complaint(request, public_id):
    judge = get_object_or_404(JudgeProfile, public_id=public_id)
    form = ComplaintForm(request.POST)
    if form.is_valid():
        complaint = form.save(commit=False)
        complaint.judge_profile = judge
        complaint.save()
        audit.record(
            request.user, "complaint.added", judge=judge, obj=complaint,
            summary=f"{complaint.club} / {complaint.complaint_date}",
        )
        review_case, created = maybe_open_suspension_review_case(
            judge,
            user=request.user,
            note="Automaticky otvorené po sťažnostiach.",
        )
        if created:
            messages.success(
                request,
                _("Sťažnosť bola uložená a kontrola pozastavenia bola otvorená."),
            )
        else:
            messages.success(request, _("Sťažnosť bola uložená."))
    else:
        messages.error(request, _("Sťažnosť sa nepodarilo uložiť. Skontroluj formulár."))
    return judge_detail_redirect(request, judge, "complaints")


@permission_required("registry.merge_judgeprofile", raise_exception=True)
@transaction.atomic
def judge_merge(request, public_id):
    # Lock the profile only when merging; showing the form needs no lock.
    profiles = (
        JudgeProfile.objects.select_for_update()
        if request.method == "POST"
        else JudgeProfile.objects
    )
    source = get_object_or_404(profiles, public_id=public_id)
    if request.method == "POST":
        form = JudgeMergeForm(request.POST, source_judge=source)
        if form.is_valid():
            target = JudgeProfile.objects.select_for_update().get(
                pk=form.cleaned_data["target"].pk
            )
            try:
                result = merge_judge_profiles(source, target, request.user)
            except MergeBlockedError as exc:
                messages.error(request, str(exc))
                return redirect("judge_merge", public_id=source.public_id)
            messages.success(
                request,
                _(
                    "Do profilu %(name)s bolo presunutých %(received)s prijatých "
                    "a %(given)s udelených záznamov."
                )
                % {
                    "name": target.name,
                    "received": result.moved_received,
                    "given": result.moved_given,
                },
            )
            return redirect("judge_detail", public_id=target.public_id)
    else:
        form = JudgeMergeForm(source_judge=source)
    return render(request, "registry/judge_merge.html", {"judge": source, "form": form})


@permission_required("registry.view_feedback", raise_exception=True)
def feedback_list(request):
    view_mode = request.GET.get("view", "feedbacks").strip() or "feedbacks"
    if view_mode not in {"feedbacks", "assessments"}:
        view_mode = "feedbacks"
    is_assessment_view = view_mode == "assessments"
    filter_state = feedback_record_filter_state(request)
    queryset = Feedback.objects.select_related(
        "judge_profile", "source_judge_profile", "tournament"
    ).prefetch_related("answers").filter(
        source_type=(
            Feedback.SOURCE_ADJUDICATOR
            if is_assessment_view
            else Feedback.SOURCE_TEAM
        )
    )
    queryset = filter_feedback_record_queryset(
        queryset,
        filter_state,
        include_assessment=is_assessment_view,
    )
    page_obj = paginate(request, queryset, 30)
    decorate_feedback_records(list(page_obj), timezone.now())
    context = {
        "page_obj": page_obj,
        "view_mode": view_mode,
        "selected_view_label": (
            _("Posudky") if is_assessment_view else _("Spätné väzby")
        ),
        "assessment_choices": Feedback.ASSESSMENT_CHOICES,
        **filter_state,
    }
    return render(request, "registry/feedback_list.html", context)


IMPORT_LOG_KINDS = (
    ("feedback", gettext_lazy("Spätné väzby a posudky")),
    ("activity", gettext_lazy("Aktivita rozhodcov")),
    ("results", gettext_lazy("Výsledky turnajov")),
    ("season_breaks", gettext_lazy("Postupy sezóny")),
)


def import_log_queryset(kind, status="", query=""):
    """All API import events (feedback, activity, results, season breaks) as dict rows."""
    common = (
        "id",
        "kind",
        "idempotency_key",
        "source_system",
        "record_id",
        "status",
        "error_message",
        "received_payload",
        "updated_at",
        "judge_public_id",
        "judge_name",
        "tournament_name",
    )
    feedback_events = ImportEvent.objects.annotate(
        kind=Value("feedback", output_field=CharField()),
        record_id=F("source_feedback_id"),
        judge_public_id=F("feedback__judge_profile__public_id"),
        judge_name=F("feedback__judge_profile__name"),
        tournament_name=F("feedback__tournament__name"),
    )
    activity_events = JudgeActivityImportEvent.objects.annotate(
        kind=Value("activity", output_field=CharField()),
        record_id=F("source_activity_id"),
        judge_public_id=Value(None, output_field=UUIDField()),
        judge_name=Value(None, output_field=CharField()),
        tournament_name=F("activity_tournament__tournament_name"),
    )
    results_events = ResultsImportEvent.objects.annotate(
        kind=Value("results", output_field=CharField()),
        record_id=F("source_tournament_id"),
        judge_public_id=Value(None, output_field=UUIDField()),
        judge_name=Value(None, output_field=CharField()),
        tournament_name=F("tournament__name"),
    )
    season_break_events = SeasonBreaksImportEvent.objects.annotate(
        kind=Value("season_breaks", output_field=CharField()),
        record_id=F("source_season_id"),
        judge_public_id=Value(None, output_field=UUIDField()),
        judge_name=Value(None, output_field=CharField()),
        tournament_name=F("snapshot__name"),
    )
    querysets = []
    for event_kind, queryset in (
        ("feedback", feedback_events),
        ("activity", activity_events),
        ("results", results_events),
        ("season_breaks", season_break_events),
    ):
        if kind and kind != event_kind:
            continue
        if status:
            queryset = queryset.filter(status=status)
        if query:
            queryset = queryset.filter(
                Q(idempotency_key__icontains=query)
                | Q(record_id__icontains=query)
                | Q(error_message__icontains=query)
            )
        querysets.append(queryset.order_by().values(*common))
    combined = querysets[0]
    if len(querysets) > 1:
        combined = combined.union(*querysets[1:], all=True)
    return combined.order_by("-updated_at")


@permission_required("registry.view_importevent", raise_exception=True)
def import_log_list(request):
    status = request.GET.get("status", "")
    query = request.GET.get("q", "").strip()
    kind = request.GET.get("kind", "")
    if kind not in dict(IMPORT_LOG_KINDS):
        kind = ""
    status_labels = dict(ImportEvent.STATUS_CHOICES)
    page_obj = paginate(request, import_log_queryset(kind, status, query), 30)
    for row in page_obj:
        row["status_label"] = status_labels.get(row["status"], row["status"])
        row["kind_label"] = dict(IMPORT_LOG_KINDS)[row["kind"]]
    context = {
        "page_obj": page_obj,
        "query": query,
        "statuses": ImportEvent.STATUS_CHOICES,
        "kinds": IMPORT_LOG_KINDS,
    }
    return render(request, "registry/import_log_list.html", context)
