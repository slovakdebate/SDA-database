from django.urls import include, path
from django.views.generic import RedirectView

from . import (
    public_motions,
    public_people,
    public_tournaments,
    public_views,
    self_profile,
    tournament_admin_views,
    views,
)

# The two pages Správa → Turnaje replaced; old bookmarks keep their filters.
to_tournaments_admin = RedirectView.as_view(
    pattern_name="tournaments_admin", permanent=True, query_string=True
)

urlpatterns = [
    path("", public_views.public_home, name="public_home"),
    path("sezona/", public_views.season_overview, name="season_overview"),
    path("turnaje/", public_tournaments.tournament_list, name="tournament_list"),
    path("turnaje/<int:pk>/", public_tournaments.tournament_detail, name="tournament_detail"),
    path("tezy/", public_motions.motion_archive, name="motion_archive"),
    path("ludia/", public_people.person_list, name="person_list"),
    path("ludia/<uuid:public_id>/", public_people.person_detail, name="person_detail"),
    path(
        "sezona/<int:snapshot_id>/region/<int:region_id>/",
        public_views.season_region,
        name="season_region",
    ),
    path("sezona/<int:snapshot_id>/celkove/", public_views.season_region, name="season_global"),
    path("sprava/", views.dashboard, name="dashboard"),
    path("healthz/", views.healthcheck, name="healthcheck"),
    path("api/", include("registry.api.urls")),
    path("debates/", views.debate_activity_list, name="debate_activity_list"),
    path("statistics/", views.statistics_dashboard, name="statistics_dashboard"),
    path("accounts/register/", views.registration_request, name="registration_request"),
    path(
        "accounts/register/<str:token>/",
        views.registration_complete,
        name="registration_complete",
    ),
    path("accounts/profile/", self_profile.account_profile, name="account_profile"),
    path("accounts/settings/", views.account_settings, name="account_settings"),
    path(
        "accounts/email/change/<str:token>/",
        views.account_email_change_confirm,
        name="account_email_change_confirm",
    ),
    path("accounts/2fa/", views.two_factor_setup, name="two_factor_setup"),
    path("accounts/2fa/verify/", views.two_factor_verify, name="two_factor_verify"),
    path("accounts/2fa/disable/", views.two_factor_disable, name="two_factor_disable"),
    path(
        "accreditation/",
        views.accreditation_proposal_list,
        name="accreditation_proposal_list",
    ),
    path(
        "accreditation/assessor-ranking/",
        views.accreditation_assessor_ranking,
        name="accreditation_assessor_ranking",
    ),
    path(
        "accreditation/candidates/",
        views.accreditation_candidate_list,
        name="accreditation_candidate_list",
    ),
    path(
        "accreditation/reviews/",
        views.accreditation_review_list,
        name="accreditation_review_list",
    ),
    path(
        "accreditation/reviews/<int:review_id>/",
        views.accreditation_review_detail,
        name="accreditation_review_detail",
    ),
    path(
        "accreditation/reviews/<int:review_id>/approve-increase/",
        views.accreditation_review_approve_increase,
        name="accreditation_review_approve_increase",
    ),
    path(
        "accreditation/reviews/<int:review_id>/reject-increase/",
        views.accreditation_review_reject_increase,
        name="accreditation_review_reject_increase",
    ),
    path(
        "accreditation/reviews/<int:review_id>/suspend/",
        views.accreditation_review_suspend,
        name="accreditation_review_suspend",
    ),
    path(
        "accreditation/reviews/<int:review_id>/cancel/",
        views.accreditation_review_cancel,
        name="accreditation_review_cancel",
    ),
    path(
        "accreditation/<int:proposal_id>/",
        views.accreditation_proposal_detail,
        name="accreditation_proposal_detail",
    ),
    path(
        "accreditation/<int:proposal_id>/approve/",
        views.accreditation_proposal_approve,
        name="accreditation_proposal_approve",
    ),
    path(
        "accreditation/<int:proposal_id>/reject/",
        views.accreditation_proposal_reject,
        name="accreditation_proposal_reject",
    ),
    path("judges/", views.judge_list, name="judge_list"),
    path("judges/emails/export/", views.judge_email_export, name="judge_email_export"),
    path("judges/new/", views.judge_profile_create, name="judge_profile_create"),
    path("administration/", views.management_hub, name="management_hub"),
    path(
        "administration/tournaments/",
        tournament_admin_views.tournament_list_admin,
        name="tournaments_admin",
    ),
    path(
        "administration/leagues/",
        tournament_admin_views.league_catalog,
        name="league_catalog",
    ),
    path(
        "administration/publication/",
        views.publication_settings,
        name="publication_settings",
    ),
    path(
        "administration/publication/tournaments/",
        to_tournaments_admin,
        name="publication_tournaments",
    ),
    path(
        "administration/accreditation/bulk/",
        views.bulk_accreditation_actions,
        name="bulk_accreditation_actions",
    ),
    path(
        "judges/assessors/",
        views.assessor_authorization_list,
        name="assessor_authorization_list",
    ),
    path(
        "judges/activity/",
        views.judge_activity_management,
        name="judge_activity_management",
    ),
    path(
        "judges/activity/deactivation/",
        views.judge_activity_deactivation,
        name="judge_activity_deactivation",
    ),
    path(
        "administration/activity-tournaments/",
        to_tournaments_admin,
        name="judge_activity_tournament_management",
    ),
    path(
        "judges/duplicates/",
        views.judge_duplicate_profiles,
        name="judge_duplicate_profiles",
    ),
    path(
        "judges/duplicates/merge/",
        views.judge_duplicate_profiles_merge,
        name="judge_duplicate_profiles_merge",
    ),
    path(
        "judges/duplicates/repair-import/",
        views.judge_duplicate_profiles_repair_import,
        name="judge_duplicate_profiles_repair_import",
    ),
    path(
        "judges/duplicates/ignore/",
        views.judge_duplicate_profiles_ignore,
        name="judge_duplicate_profiles_ignore",
    ),
    path(
        "judges/duplicates/delete-leftover/",
        views.judge_duplicate_profiles_delete_leftover,
        name="judge_duplicate_profiles_delete_leftover",
    ),
    path(
        "judges/<uuid:public_id>/activity/",
        views.judge_activity_detail,
        name="judge_activity_detail",
    ),
    path("judges/<uuid:public_id>/", views.judge_detail, name="judge_detail"),
    path(
        "judges/<uuid:public_id>/edit/",
        views.judge_profile_edit,
        name="judge_profile_edit",
    ),
    path(
        "judges/<uuid:public_id>/section/<slug:section>/",
        views.judge_detail_section,
        name="judge_detail_section",
    ),
    path("judges/<uuid:public_id>/merge/", views.judge_merge, name="judge_merge"),
    path(
        "judges/<uuid:public_id>/feedback/new/<slug:source_type>/",
        views.judge_feedback_create,
        name="judge_feedback_create",
    ),
    path(
        "judges/<uuid:public_id>/accreditation/propose/",
        views.judge_propose_accreditation,
        name="judge_propose_accreditation",
    ),
    path(
        "judges/<uuid:public_id>/accreditation/decrease/",
        views.judge_decrease_accreditation,
        name="judge_decrease_accreditation",
    ),
    path(
        "judges/<uuid:public_id>/accreditation/suspend/",
        views.judge_suspend_accreditation,
        name="judge_suspend_accreditation",
    ),
    path(
        "judges/<uuid:public_id>/accreditation/restore/",
        views.judge_restore_accreditation,
        name="judge_restore_accreditation",
    ),
    path(
        "judges/<uuid:public_id>/profile-activity/toggle/",
        views.judge_toggle_profile_activity,
        name="judge_toggle_profile_activity",
    ),
    path(
        "judges/<uuid:public_id>/complaints/add/",
        views.judge_add_complaint,
        name="judge_add_complaint",
    ),
    path("feedback/", views.feedback_list, name="feedback_list"),
    path("feedback/<int:feedback_id>/edit/", views.feedback_edit, name="feedback_edit"),
    path("feedback/<int:feedback_id>/delete/", views.feedback_delete, name="feedback_delete"),
    path("imports/", views.import_log_list, name="import_log_list"),
]
