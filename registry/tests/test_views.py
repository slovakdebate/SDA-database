import json
import re
from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.core import mail
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from registry.seasons import season_name_for_date

from registry.models import (
    AccreditationCycle,
    AccreditationEvent,
    AccreditationProposal,
    AccreditationReviewCase,
    AccountVerificationChallenge,
    ActivityLeague,
    ActivityLeagueSeason,
    ActivitySeasonRegion,
    AssessorAuthorization,
    Feedback,
    FeedbackAnswer,
    ImportEvent,
    JudgeAccreditationMilestone,
    JudgeActivityRoundRecord,
    JudgeActivityStat,
    JudgeActivityTournament,
    JudgeProfile,
    JudgeProfileMergeIgnore,
    RegistrySiteSettings,
    Tournament,
    UserJudgeProfileClaim,
    UserTwoFactorConfig,
    VerifiedEmailIdentity,
)
from registry.middleware import TWO_FACTOR_SESSION_KEY
from registry.services import (
    accreditation_summary,
    automatic_deactivation_candidates,
    calculate_judge_last_activity,
    deactivate_inactive_judges,
    duplicate_profile_suggestions,
    get_or_create_current_cycle,
)
from registry.tests.test_api import sample_payload
from registry.two_factor import counter_for_time, generate_totp_secret, totp_code
from registry.views import activity_filter_catalog_payload
from registry.tests.api_helpers import TEST_API_CLIENTS


def create_activity_tournament(
    identifier,
    *,
    name,
    short_name="",
    season="2026/2027",
    league="SDL",
    is_fsdl=False,
):
    return JudgeActivityTournament.objects.create(
        source_system="tabbycat",
        source_season_id=f"season-{identifier}",
        source_break_tournament_id=f"break-{identifier}",
        source_tournament_id=1000 + int(identifier),
        season_slug=f"season-{identifier}",
        season_name=f"Import {season}",
        league=league,
        tournament_slug=f"activity-{identifier}",
        tournament_name=name,
        tournament_short_name=short_name,
        tournament_season=season,
        season=season,
        is_fsdl=is_fsdl,
        frozen_at=timezone.now() - timedelta(days=int(identifier)),
    )


def attach_activity_catalog(
    tournament,
    *,
    league_name="SDL",
    league_slug="sdl",
    season_name=None,
    season_slug=None,
    region_name="Global",
    region_slug="global",
):
    league, _ = ActivityLeague.objects.get_or_create(
        name=league_name,
        defaults={"slug": league_slug},
    )
    season_name = season_name or tournament.season
    season, _ = ActivityLeagueSeason.objects.get_or_create(
        league=league,
        name=season_name,
        defaults={"slug": season_slug or f"season-{season_name.replace('/', '-')}"},
    )
    region, _ = ActivitySeasonRegion.objects.get_or_create(
        season=season,
        name=region_name,
        defaults={"slug": region_slug},
    )
    tournament.activity_season = season
    tournament.activity_region = region
    tournament.save(update_fields=["activity_season", "activity_region", "updated_at"])
    return season, region


@override_settings(API_CLIENTS=TEST_API_CLIENTS)
class DataViewAccessTests(TestCase):
    def setUp(self):
        self.client.post(
            reverse("api_v1_feedback"),
            data=json.dumps(sample_payload()),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer secret-token",
            HTTP_IDEMPOTENCY_KEY=sample_payload()["idempotency_key"],
        )
        self.feedback = Feedback.objects.select_related("judge_profile").get()

    def grant_registry_permissions(self, user, *codenames):
        permissions = Permission.objects.filter(
            content_type__app_label="registry",
            codename__in=codenames,
        )
        user.user_permissions.add(*permissions)
        return user

    def enable_registration(self):
        RegistrySiteSettings.objects.update_or_create(
            singleton_id=1,
            defaults={"registration_enabled": True},
        )

    def email_token(self, route_segment):
        match = re.search(rf"/{route_segment}/([^/]+)/", mail.outbox[-1].body)
        self.assertIsNotNone(match, mail.outbox[-1].body)
        return match.group(1)

    def test_public_login_and_healthcheck_are_accessible(self):
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)
        self.assertEqual(self.client.get(reverse("healthcheck")).status_code, 200)

    def test_anonymous_user_cannot_see_data_pages(self):
        data_urls = [
            reverse("dashboard"),
            reverse("judge_list"),
            reverse("debate_activity_list"),
            reverse("statistics_dashboard"),
            reverse("accreditation_proposal_list"),
            reverse("accreditation_candidate_list"),
            reverse("accreditation_review_list"),
            reverse("management_hub"),
            reverse("bulk_accreditation_actions"),
            reverse("assessor_authorization_list"),
            reverse("judge_activity_management"),
            reverse("judge_activity_deactivation"),
            reverse("judge_activity_tournament_management"),
            reverse("judge_duplicate_profiles"),
            reverse("judge_detail", args=[self.feedback.judge_profile.public_id]),
            reverse("judge_activity_detail", args=[self.feedback.judge_profile.public_id]),
            reverse("judge_profile_edit", args=[self.feedback.judge_profile.public_id]),
            reverse(
                "judge_feedback_create",
                args=[self.feedback.judge_profile.public_id, "team"],
            ),
            reverse(
                "judge_detail_section",
                args=[self.feedback.judge_profile.public_id, "team"],
            ),
            reverse("account_profile"),
            reverse("account_settings"),
            reverse("judge_toggle_profile_activity", args=[self.feedback.judge_profile.public_id]),
            reverse("feedback_edit", args=[self.feedback.id]),
            reverse("feedback_delete", args=[self.feedback.id]),
            reverse("feedback_list"),
            reverse("import_log_list"),
        ]

        for url in data_urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("login"), response["Location"])

    def test_api_is_not_public_without_bearer_auth(self):
        response = self.client.post(
            reverse("api_v1_feedback"),
            data=json.dumps(sample_payload()),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="another-key",
        )

        self.assertEqual(response.status_code, 401)

    def test_authenticated_user_without_read_permissions_cannot_see_core_read_only_pages(self):
        get_user_model().objects.create_user("no-role", password="secret")
        self.client.login(username="no-role", password="secret")

        read_urls = [
            reverse("dashboard"),
            reverse("judge_list"),
            reverse("debate_activity_list"),
            reverse("statistics_dashboard"),
            reverse("judge_detail", args=[self.feedback.judge_profile.public_id]),
            reverse("judge_activity_detail", args=[self.feedback.judge_profile.public_id]),
            reverse(
                "judge_detail_section",
                args=[self.feedback.judge_profile.public_id, "team"],
            ),
            reverse("feedback_list"),
        ]
        for url in read_urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

        response = self.client.get(reverse("account_profile"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(reverse("account_settings")).status_code, 200)
        self.assertNotContains(response, 'area-switch')
        self.assertNotContains(response, reverse("dashboard"))
        self.assertNotContains(response, reverse("judge_list"))
        self.assertNotContains(response, reverse("debate_activity_list"))
        self.assertNotContains(response, reverse("feedback_list"))

    def test_viewer_permissions_can_see_core_read_only_pages(self):
        user = get_user_model().objects.create_user("viewer", password="secret")
        self.grant_registry_permissions(
            user,
            "view_dashboard",
            "view_judgeprofile",
            "view_feedback",
        )
        self.client.login(username="viewer", password="secret")

        self.assertRedirects(
            self.client.get(reverse("dashboard")), reverse("judge_list"), fetch_redirect_response=False
        )
        self.assertEqual(self.client.get(reverse("judge_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("debate_activity_list")).status_code, 200)
        response = self.client.get(reverse("statistics_dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("debate_activity_list"), response["Location"])
        self.assertIn("view=overview", response["Location"])
        self.assertEqual(
            self.client.get(reverse("statistics_dashboard"), follow=True).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                reverse("judge_detail", args=[self.feedback.judge_profile.public_id])
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                reverse("judge_activity_detail", args=[self.feedback.judge_profile.public_id])
            ).status_code,
            200,
        )
        # The old JavaScript fragment URL now opens the section on the page.
        response = self.client.get(
            reverse(
                "judge_detail_section",
                args=[self.feedback.judge_profile.public_id, "team"],
            )
        )
        self.assertRedirects(
            response,
            reverse("judge_detail", args=[self.feedback.judge_profile.public_id])
            + "?section=team#sekcia-team",
            fetch_redirect_response=False,
        )
        self.assertEqual(self.client.get(reverse("feedback_list")).status_code, 200)
        response = self.client.get(reverse("account_profile"))
        self.assertContains(response, 'class="area-switch"')
        self.assertContains(response, f'href="{reverse("judge_list")}"')
        response = self.client.get(reverse("dashboard"))
        self.assertRedirects(response, reverse("judge_list"), fetch_redirect_response=False)
        response = self.client.get(reverse("judge_list"))
        self.assertContains(response, ">Rozhodcovia</a>")
        self.assertContains(response, reverse("judge_list"))
        self.assertContains(response, reverse("debate_activity_list"))
        self.assertContains(response, reverse("feedback_list"))
        self.assertEqual(self.client.get(reverse("import_log_list")).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("accreditation_proposal_list")).status_code,
            403,
        )

    def test_import_log_requires_importevent_permission(self):
        user = get_user_model().objects.create_user("import-viewer", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="view_importevent",
        )
        user.user_permissions.add(permission)
        self.client.login(username="import-viewer", password="secret")

        self.assertEqual(self.client.get(reverse("import_log_list")).status_code, 200)

    def test_records_default_view_shows_only_team_feedback(self):
        user = get_user_model().objects.create_user("records-feedback", password="secret")
        self.grant_registry_permissions(user, "view_feedback")
        self.client.login(username="records-feedback", password="secret")
        assessor = JudgeProfile.objects.create(name="Global Assessment Source")
        Feedback.objects.create(
            source_system="tabbycat-sda",
            source_feedback_id="records-adjudicator",
            idempotency_key="records:adjudicator",
            judge_profile=self.feedback.judge_profile,
            source_judge_profile=assessor,
            tournament=Tournament.objects.get(),
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE,
            confirmed=True,
            raw_payload_hash="records-adjudicator-hash",
        )

        response = self.client.get(reverse("feedback_list") + "?source_type=adjudicator")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["view_mode"], "feedbacks")
        self.assertContains(response, "Gymnázium 1")
        self.assertNotContains(response, assessor.name)
        self.assertContains(response, "Spätné väzby")
        self.assertContains(response, "Posudky")
        self.assertNotContains(response, "<th>Typ</th>", html=True)
        self.assertContains(
            response,
            f'<a href="{reverse("feedback_list")}" aria-current="page">Záznamy</a>',
            html=True,
        )

    def test_records_assessment_view_shows_recent_assessments_from_all_sources(self):
        user = get_user_model().objects.create_user("records-assessments", password="secret")
        self.grant_registry_permissions(user, "view_feedback")
        self.client.login(username="records-assessments", password="secret")
        tournament = Tournament.objects.get()
        imported_assessor = JudgeProfile.objects.create(name="Imported Assessor")
        manual_assessor = JudgeProfile.objects.create(name="Manual Assessor")
        for source_system, source_feedback_id, source_judge in [
            ("tabbycat-sda", "records-imported-assessment", imported_assessor),
            ("manual", "records-manual-assessment", manual_assessor),
        ]:
            Feedback.objects.create(
                source_system=source_system,
                source_feedback_id=source_feedback_id,
                idempotency_key=f"records:{source_feedback_id}",
                judge_profile=self.feedback.judge_profile,
                source_judge_profile=source_judge,
                tournament=tournament,
                source_type=Feedback.SOURCE_ADJUDICATOR,
                adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE,
                confirmed=True,
                raw_payload_hash=f"{source_feedback_id}-hash",
            )

        response = self.client.get(reverse("feedback_list") + "?view=assessments")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["view_mode"], "assessments")
        self.assertContains(response, imported_assessor.name)
        self.assertContains(response, manual_assessor.name)
        self.assertNotContains(response, "Gymnázium 1")
        self.assertContains(response, "feedback-record")
        self.assertContains(response, "assessment-positive")
        self.assertContains(response, "Výsledok posudku")

    def test_records_tournament_filter_is_scoped_to_selected_season(self):
        user = get_user_model().objects.create_user("records-season", password="secret")
        self.grant_registry_permissions(user, "view_feedback")
        self.client.login(username="records-season", password="secret")
        current_tournament = Tournament.objects.get()
        current_tournament.season = "2026/2027"
        current_tournament.save(update_fields=["season", "updated_at"])
        same_season = Tournament.objects.create(
            source_system="test",
            tabbycat_id=7001,
            slug="same-season-records",
            name="Same Season Records",
            short_name="SSR",
            season="2026/2027",
        )
        old_season = Tournament.objects.create(
            source_system="test",
            tabbycat_id=7002,
            slug="old-season-records",
            name="Old Season Records",
            short_name="OSR",
            season="2025/2026",
        )
        Feedback.objects.create(
            source_system="manual",
            source_feedback_id="records-same-season-team",
            idempotency_key="records:same-season-team",
            judge_profile=self.feedback.judge_profile,
            tournament=same_season,
            source_type=Feedback.SOURCE_TEAM,
            source_display_name="Same Season Team",
            confirmed=True,
            raw_payload_hash="records-same-season-team-hash",
        )
        Feedback.objects.create(
            source_system="manual",
            source_feedback_id="records-old-season-team",
            idempotency_key="records:old-season-team",
            judge_profile=self.feedback.judge_profile,
            tournament=old_season,
            source_type=Feedback.SOURCE_TEAM,
            source_display_name="Old Season Team",
            confirmed=True,
            raw_payload_hash="records-old-season-team-hash",
        )

        response = self.client.get(
            reverse("feedback_list") + f"?tournament={old_season.pk}"
        )
        self.assertEqual(response.context["selected_tournament"], "")
        self.assertEqual(response.context["tournament_options"], [])
        self.assertContains(response, "Najprv vyber sezónu")

        response = self.client.get(reverse("feedback_list") + "?season=2026/2027")
        self.assertEqual(
            [tournament.pk for tournament in response.context["tournament_options"]],
            [same_season.pk, current_tournament.pk],
        )
        self.assertContains(response, "Same Season Team")
        self.assertNotContains(response, "Old Season Team")

        response = self.client.get(
            reverse("feedback_list")
            + f"?season=2026/2027&tournament={old_season.pk}"
        )
        self.assertEqual(response.context["selected_tournament"], "")
        self.assertContains(response, "Same Season Team")
        self.assertNotContains(response, "Old Season Team")

    def test_records_assessment_filters_result_and_ignored_state(self):
        user = get_user_model().objects.create_user("records-assessment-filter", password="secret")
        self.grant_registry_permissions(user, "view_feedback")
        self.client.login(username="records-assessment-filter", password="secret")
        tournament = Tournament.objects.get()
        positive_assessor = JudgeProfile.objects.create(name="Positive Assessment Source")
        ignored_assessor = JudgeProfile.objects.create(name="Ignored Negative Source")
        Feedback.objects.create(
            source_system="manual",
            source_feedback_id="records-positive-filter",
            idempotency_key="records:positive-filter",
            judge_profile=self.feedback.judge_profile,
            source_judge_profile=positive_assessor,
            tournament=tournament,
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE,
            confirmed=True,
            raw_payload_hash="records-positive-filter-hash",
        )
        Feedback.objects.create(
            source_system="manual",
            source_feedback_id="records-negative-filter",
            idempotency_key="records:negative-filter",
            judge_profile=self.feedback.judge_profile,
            source_judge_profile=ignored_assessor,
            tournament=tournament,
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=Feedback.ASSESSMENT_NEGATIVE,
            ignored=True,
            confirmed=True,
            raw_payload_hash="records-negative-filter-hash",
        )

        response = self.client.get(
            reverse("feedback_list")
            + "?view=assessments&assessment=negative&ignored=ignored"
        )

        self.assertContains(response, ignored_assessor.name)
        self.assertNotContains(response, positive_assessor.name)
        self.assertEqual(response.context["selected_assessment"], "negative")
        self.assertEqual(response.context["current_ignored"], "ignored")

    def test_management_hub_requires_a_management_role(self):
        get_user_model().objects.create_user("plain-user", password="secret")
        self.client.login(username="plain-user", password="secret")

        self.assertEqual(self.client.get(reverse("management_hub")).status_code, 403)

    def test_management_hub_shows_tools_for_each_management_role(self):
        cases = [
            (
                "import-hub",
                ["view_importevent"],
                ["Prevádzka", "Záznam importov"],
                ["Duplicitné profily", "Aktivita profilov", "Akreditácie"],
                False,
            ),
            (
                "accreditation-hub",
                ["manage_accreditation"],
                [
                    "Profily",
                    "Aktivita profilov",
                    "Ligy, sezóny a turnaje",
                    "Akreditácie",
                    "Hromadné akreditačné akcie",
                    "Oprávnenia posudzovania",
                ],
                ["Duplicitné profily", "Záznam importov", "Django administrácia"],
                False,
            ),
            (
                "merge-hub",
                ["merge_judgeprofile"],
                ["Profily", "Duplicitné profily"],
                ["Aktivita profilov", "Akreditácie", "Záznam importov"],
                False,
            ),
            (
                "staff-hub",
                [],
                ["Prevádzka", "Django administrácia"],
                ["Duplicitné profily", "Aktivita profilov", "Záznam importov"],
                True,
            ),
        ]

        for username, codenames, visible, hidden, is_staff in cases:
            with self.subTest(username=username):
                user = get_user_model().objects.create_user(
                    username,
                    password="secret",
                    is_staff=is_staff,
                )
                self.grant_registry_permissions(user, *codenames)
                self.client.force_login(user)

                response = self.client.get(reverse("management_hub"))

                self.assertEqual(response.status_code, 200)
                self.assertContains(
                    response,
                    f'<a href="{reverse("management_hub")}" aria-current="page">Nástroje</a>',
                    html=True,
                )
                for label in visible:
                    self.assertContains(response, label)
                for label in hidden:
                    self.assertNotContains(response, label)
                self.client.logout()

    def test_statistics_season_ratio_includes_archived_expired_assessments(self):
        user = get_user_model().objects.create_user("season-ratio", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="season-ratio", password="secret")
        judge = JudgeProfile.objects.create(name="Legacy Ratio Judge")
        assessor = JudgeProfile.objects.create(name="Legacy Assessor", accreditation_level=3)
        tournament = Tournament.objects.create(
            source_system="legacy",
            tabbycat_id=2025,
            slug="legacy-2025",
            name="Legacy posudky 2024/2025",
            short_name="Legacy",
            season="2024/2025",
        )
        cycle = get_or_create_current_cycle(judge)
        cycle.ended_at = timezone.now() - timedelta(days=30)
        cycle.save(update_fields=["ended_at", "updated_at"])
        for index, assessment in enumerate(
            [
                Feedback.ASSESSMENT_POSITIVE,
                Feedback.ASSESSMENT_POSITIVE,
                Feedback.ASSESSMENT_NEGATIVE,
            ],
            start=1,
        ):
            Feedback.objects.create(
                source_system="legacy",
                source_feedback_id=f"legacy-dashboard-{index}",
                idempotency_key=f"legacy:dashboard:{index}",
                judge_profile=judge,
                source_judge_profile=assessor,
                tournament=tournament,
                source_type=Feedback.SOURCE_ADJUDICATOR,
                adjudicator_assessment=assessment,
                assessment_cycle=cycle,
                assessment_target_level=1,
                assessment_expires_at=timezone.now() - timedelta(days=1),
                assessment_counts_toward_accreditation=False,
                confirmed=True,
                confirmed_at=timezone.now() - timedelta(days=400),
                source_created_at=timezone.now() - timedelta(days=400),
                raw_payload_hash=f"legacy-dashboard-hash-{index}",
            )

        response = self.client.get(reverse("statistics_dashboard"), follow=True)

        self.assertContains(response, "2024/2025")
        self.assertContains(response, "67 %")
        self.assertContains(response, "ratio-bar")
        summary = accreditation_summary(judge)
        self.assertEqual(summary["positive_count"], 0)
        self.assertEqual(summary["negative_count"], 0)

    def test_statistics_shows_debate_activity_by_season(self):
        user = get_user_model().objects.create_user("activity-dashboard", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="activity-dashboard", password="secret")
        judge = JudgeProfile.objects.create(name="Dashboard Activity Judge")
        other_judge = JudgeProfile.objects.create(name="Dashboard Other Judge")
        tournament = create_activity_tournament(
            1,
            name="Dashboard Open",
            short_name="Dashboard",
            season="2026/2027",
        )
        JudgeActivityStat.objects.create(
            activity_tournament=tournament,
            judge_profile=judge,
            chair_count=2,
            panellist_count=3,
            trainee_count=1,
            total_count=5,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=tournament,
            judge_profile=other_judge,
            chair_count=1,
            panellist_count=0,
            trainee_count=2,
            total_count=1,
        )

        response = self.client.get(reverse("statistics_dashboard"), follow=True)

        self.assertContains(response, "Debaty podľa sezóny")
        self.assertContains(response, "2026/2027")
        row = response.context["activity_by_season"][0]
        self.assertEqual(row["tournament_count"], 1)
        self.assertEqual(row["judge_count"], 2)
        self.assertEqual(row["accredited_count"], 6)
        self.assertEqual(row["trainee_count"], 3)
        self.assertEqual(row["total_count"], 9)

    def test_debate_activity_list_shows_overall_ranking_descending(self):
        user = get_user_model().objects.create_user("debate-overall", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="debate-overall", password="secret")
        anna = JudgeProfile.objects.create(name="Anna Overall", primary_email="anna@example.com")
        beata = JudgeProfile.objects.create(name="Beata Overall", primary_email="beata@example.com")
        cyril = JudgeProfile.objects.create(name="Cyril Trainee")
        no_stats = JudgeProfile.objects.create(name="No Stats")
        current = create_activity_tournament(
            10,
            name="Current Debate Open",
            season="2026/2027",
        )
        old = create_activity_tournament(
            11,
            name="Old Debate Open",
            season="2025/2026",
        )
        fsdl = create_activity_tournament(
            17,
            name="Final Debate Open",
            short_name="FSDL27",
            season="2026/2027",
            is_fsdl=True,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=current,
            judge_profile=anna,
            chair_count=3,
            panellist_count=2,
            trainee_count=1,
            total_count=5,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=old,
            judge_profile=anna,
            chair_count=1,
            panellist_count=3,
            trainee_count=0,
            total_count=4,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=current,
            judge_profile=beata,
            chair_count=2,
            panellist_count=0,
            trainee_count=0,
            total_count=2,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=old,
            judge_profile=beata,
            chair_count=5,
            panellist_count=0,
            trainee_count=0,
            total_count=5,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=fsdl,
            judge_profile=beata,
            unknown_count=4,
            total_count=4,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=current,
            judge_profile=cyril,
            chair_count=0,
            panellist_count=0,
            trainee_count=9,
            total_count=0,
        )

        response = self.client.get(reverse("debate_activity_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Debaty")
        self.assertContains(response, reverse("debate_activity_list"))
        self.assertContains(response, "Rebríček")
        self.assertContains(response, "Turnaje v sezóne")
        self.assertContains(response, "Akreditačný progres")
        self.assertContains(response, "S akreditáciou")
        self.assertContains(response, "FSDL")
        self.assertContains(response, "ranking-position")
        rows = response.context["rows"]
        self.assertEqual(
            [row["judge_name"] for row in rows],
            ["Beata Overall", "Anna Overall", "Cyril Trainee"],
        )
        self.assertEqual(rows[0]["accredited_count"], 7)
        self.assertEqual(rows[0]["fsdl_count"], 4)
        self.assertEqual(rows[0]["total_count"], 11)
        self.assertEqual(rows[1]["accredited_count"], 9)
        self.assertEqual(rows[1]["trainee_count"], 1)
        self.assertEqual(rows[1]["total_count"], 10)
        self.assertEqual(rows[2]["total_count"], 9)
        self.assertEqual(rows[2]["trainee_count"], 9)
        self.assertNotContains(response, no_stats.name)

        response = self.client.get(
            reverse("debate_activity_list") + "?sort=accredited&dir=desc"
        )
        rows = response.context["rows"]
        self.assertEqual(response.context["sort"], "accredited")
        self.assertEqual(
            [row["judge_name"] for row in rows],
            ["Anna Overall", "Beata Overall", "Cyril Trainee"],
        )

    def test_debate_activity_list_can_exclude_shadow_completely(self):
        user = get_user_model().objects.create_user("debate-shadow", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="debate-shadow", password="secret")
        anna = JudgeProfile.objects.create(name="Anna Mixed")
        cyril = JudgeProfile.objects.create(name="Cyril Shadow Only")
        tournament = create_activity_tournament(
            40,
            name="Shadow Toggle Open",
            short_name="ST1",
            season="2026/2027",
        )
        season, _ = attach_activity_catalog(tournament, season_slug="sdl-2026-2027")
        JudgeActivityStat.objects.create(
            activity_tournament=tournament,
            judge_profile=anna,
            chair_count=6,
            panellist_count=3,
            trainee_count=4,
            total_count=9,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=tournament,
            judge_profile=cyril,
            trainee_count=7,
            total_count=0,
        )

        response = self.client.get(reverse("debate_activity_list"))
        rows = {row["judge_name"]: row for row in response.context["rows"]}
        self.assertEqual(rows["Anna Mixed"]["total_count"], 13)
        self.assertEqual(rows["Anna Mixed"]["trainee_count"], 4)
        self.assertEqual(rows["Cyril Shadow Only"]["total_count"], 7)
        self.assertEqual(response.context["activity_summary"]["total_count"], 20)

        response = self.client.get(reverse("debate_activity_list") + "?no_shadow=1")

        self.assertFalse(response.context["include_shadow"])
        rows = {row["judge_name"]: row for row in response.context["rows"]}
        # A judge left with nothing but shadow rounds drops off the list.
        self.assertNotIn("Cyril Shadow Only", rows)
        self.assertNotContains(response, "Cyril Shadow Only")
        # Everyone else keeps only their accredited and FSDL debates.
        self.assertEqual(rows["Anna Mixed"]["total_count"], 9)
        self.assertEqual(rows["Anna Mixed"]["trainee_count"], 0)
        self.assertEqual(response.context["activity_summary"]["total_count"], 9)
        self.assertEqual(response.context["activity_summary"]["trainee_count"], 0)
        # The column and its sort link go with it.
        self.assertNotContains(response, "shadow rozhodovanie")
        self.assertContains(response, 'name="no_shadow"')

        response = self.client.get(
            reverse("debate_activity_list")
            + f"?view=tournaments&league=sdl&season={season.slug}&no_shadow=1"
        )
        self.assertEqual(
            [row["judge_name"] for row in response.context["rows"]], ["Anna Mixed"]
        )
        self.assertEqual(response.context["rows"][0]["total_count"], 9)

    def test_debate_activity_list_shadow_sort_falls_back_when_shadow_is_excluded(self):
        user = get_user_model().objects.create_user("debate-shadow-sort", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="debate-shadow-sort", password="secret")

        response = self.client.get(
            reverse("debate_activity_list") + "?sort=shadow&no_shadow=1"
        )

        self.assertEqual(response.context["sort"], "total")

    def test_debate_activity_list_filters_by_season_and_keeps_descending_order(self):
        user = get_user_model().objects.create_user("debate-season", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="debate-season", password="secret")
        anna = JudgeProfile.objects.create(name="Anna Season")
        beata = JudgeProfile.objects.create(name="Beata Season")
        current = create_activity_tournament(
            12,
            name="Current Season Open",
            season="2026/2027",
        )
        old = create_activity_tournament(
            13,
            name="Old Season Open",
            season="2025/2026",
        )
        fsdl = create_activity_tournament(
            17,
            name="Final Season Open",
            short_name="FSDL27",
            season="2026/2027",
            is_fsdl=True,
        )
        current_season, _ = attach_activity_catalog(
            current,
            season_slug="sdl-2026-2027",
            region_name="Západ",
            region_slug="zapad",
        )
        attach_activity_catalog(
            old,
            season_slug="sdl-2025-2026",
            region_name="Západ",
            region_slug="zapad",
        )
        attach_activity_catalog(
            fsdl,
            season_slug="sdl-2026-2027",
            region_name="FSDL",
            region_slug="fsdl",
        )
        JudgeActivityStat.objects.create(
            activity_tournament=current,
            judge_profile=anna,
            chair_count=1,
            panellist_count=1,
            trainee_count=0,
            total_count=2,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=current,
            judge_profile=beata,
            chair_count=4,
            panellist_count=0,
            trainee_count=2,
            total_count=4,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=old,
            judge_profile=anna,
            chair_count=10,
            panellist_count=0,
            trainee_count=0,
            total_count=10,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=fsdl,
            judge_profile=beata,
            unknown_count=6,
            total_count=6,
        )

        response = self.client.get(
            reverse("debate_activity_list")
            + f"?league=sdl&season={current_season.slug}"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["selected_season"], current_season.slug)
        self.assertEqual(response.context["view_mode"], "ranking")
        rows = response.context["rows"]
        self.assertEqual([row["judge_name"] for row in rows], ["Beata Season", "Anna Season"])
        self.assertEqual(rows[0]["accredited_count"], 4)
        self.assertEqual(rows[0]["fsdl_count"], 6)
        self.assertEqual(rows[0]["trainee_count"], 2)
        self.assertEqual(rows[0]["total_count"], 12)
        self.assertEqual(rows[1]["total_count"], 2)
        self.assertEqual(response.context["season_tournament_columns"], [])
        self.assertEqual(response.context["activity_summary"]["fsdl_count"], 6)
        self.assertNotContains(response, "<th>Chair</th>", html=True)
        self.assertContains(response, "Current Season Open")

        response = self.client.get(
            reverse("debate_activity_list")
            + f"?view=tournaments&league=sdl&season={current_season.slug}"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["view_mode"], "tournaments")
        rows = response.context["rows"]
        self.assertEqual(len(response.context["season_tournament_columns"]), 1)
        self.assertEqual(rows[0]["tournament_cells"][0]["count"], 4)
        self.assertIn("Súčet", response.content.decode().split("<th title=")[0])

    def test_debate_activity_list_filters_tournaments_only_inside_selected_season(self):
        user = get_user_model().objects.create_user("debate-tournament", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="debate-tournament", password="secret")
        anna = JudgeProfile.objects.create(name="Anna Tournament")
        beata = JudgeProfile.objects.create(name="Beata Tournament")
        current_first = create_activity_tournament(
            14,
            name="Current First",
            short_name="1Z",
            season="2026/2027",
        )
        current_second = create_activity_tournament(
            15,
            name="Current Second",
            short_name="2Z",
            season="2026/2027",
        )
        old = create_activity_tournament(
            16,
            name="Old Tournament",
            short_name="OLD",
            season="2025/2026",
        )
        current_season, _ = attach_activity_catalog(
            current_first,
            season_slug="sdl-2026-2027",
            region_name="Stred",
            region_slug="stred",
        )
        attach_activity_catalog(
            current_second,
            season_slug="sdl-2026-2027",
            region_name="Stred",
            region_slug="stred",
        )
        attach_activity_catalog(
            old,
            season_slug="sdl-2025-2026",
            region_name="Stred",
            region_slug="stred",
        )
        JudgeActivityStat.objects.create(
            activity_tournament=current_first,
            judge_profile=anna,
            panellist_count=2,
            total_count=2,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=current_second,
            judge_profile=beata,
            panellist_count=5,
            total_count=5,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=old,
            judge_profile=anna,
            panellist_count=9,
            total_count=9,
        )

        response = self.client.get(
            reverse("debate_activity_list") + f"?season=all&tournament={current_second.pk}"
        )
        self.assertEqual(response.context["selected_tournament"], "")
        self.assertEqual(response.context["activity_summary"]["total_count"], 16)

        response = self.client.get(
            reverse("debate_activity_list")
            + f"?view=tournaments&league=sdl&season={current_season.slug}"
        )
        filter_catalog = response.context["activity_filter_catalog"]
        self.assertIn(
            {"id": current_season.slug, "label": current_season.name, "leagueId": "sdl"},
            filter_catalog["seasons"],
        )
        self.assertIn(
            {
                "id": "stred",
                "label": "Stred",
                "seasonId": current_season.slug,
                "leagueId": "sdl",
            },
            filter_catalog["regions"],
        )
        self.assertIn(
            {
                "id": str(current_second.pk),
                "label": "2Z",
                "seasonId": current_season.slug,
                "leagueId": "sdl",
                "regionId": "stred",
            },
            filter_catalog["tournaments"],
        )
        self.assertEqual(
            [tournament.pk for tournament in response.context["tournament_options"]],
            [current_first.pk, current_second.pk],
        )
        self.assertEqual(
            [
                tournament.tournament_short_name
                for tournament in response.context["season_tournament_columns"]
            ],
            ["1Z", "2Z"],
        )
        rows = response.context["rows"]
        self.assertEqual([row["judge_name"] for row in rows], ["Beata Tournament", "Anna Tournament"])
        self.assertEqual(
            rows[0]["tournament_cells"],
            [
                {"label": "1Z", "title": "1Z · Current First", "count": 0},
                {"label": "2Z", "title": "2Z · Current Second", "count": 5},
            ],
        )
        self.assertEqual(
            rows[1]["tournament_cells"],
            [
                {"label": "1Z", "title": "1Z · Current First", "count": 2},
                {"label": "2Z", "title": "2Z · Current Second", "count": 0},
            ],
        )
        self.assertEqual(response.context["activity_summary"]["total_count"], 7)

        response = self.client.get(
            reverse("debate_activity_list")
            + f"?view=tournaments&league=sdl&season={current_season.slug}"
            + f"&tournament={current_second.pk}"
        )
        rows = response.context["rows"]
        self.assertEqual([row["judge_name"] for row in rows], ["Beata Tournament"])
        self.assertEqual(
            [
                tournament.tournament_short_name
                for tournament in response.context["season_tournament_columns"]
            ],
            ["2Z"],
        )
        self.assertEqual(
            rows[0]["tournament_cells"],
            [{"label": "2Z", "title": "2Z · Current Second", "count": 5}],
        )
        self.assertEqual(response.context["activity_summary"]["tournament_count"], 1)
        self.assertEqual(response.context["activity_summary"]["total_count"], 5)
        # The summary line reports the judged total for the current filters.
        self.assertContains(response, "5 rozhodovaní")

    def test_activity_filter_catalog_payload_uses_constant_queries(self):
        first = create_activity_tournament(24, name="Catalog First")
        attach_activity_catalog(
            first,
            season_slug="sdl-2026-2027",
            region_name="Západ",
            region_slug="zapad",
        )

        with self.assertNumQueries(2):
            initial_payload = activity_filter_catalog_payload()

        for identifier in range(25, 30):
            tournament = create_activity_tournament(
                identifier,
                name=f"Catalog Tournament {identifier}",
            )
            attach_activity_catalog(
                tournament,
                season_slug="sdl-2026-2027",
                region_name="Západ",
                region_slug="zapad",
            )

        with self.assertNumQueries(2):
            expanded_payload = activity_filter_catalog_payload()

        self.assertEqual(len(initial_payload["tournaments"]), 1)
        self.assertEqual(len(expanded_payload["tournaments"]), 6)
        self.assertTrue(
            all(
                tournament["leagueId"] == "sdl"
                and tournament["regionId"] == "zapad"
                for tournament in expanded_payload["tournaments"]
            )
        )

    def test_statistics_dashboard_searches_by_tournament_code(self):
        user = get_user_model().objects.create_user("stats-dashboard", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="stats-dashboard", password="secret")
        judge = JudgeProfile.objects.create(name="Stats Judge", accreditation_level=1)
        tournament = create_activity_tournament(
            18,
            name="Third West",
            short_name="SZ252 · 3. západ",
            season="2024/2025",
        )
        JudgeActivityStat.objects.create(
            activity_tournament=tournament,
            judge_profile=judge,
            unknown_count=4,
            trainee_count=1,
            attendance_count=7,
            total_count=4,
        )
        JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=1,
            achieved_on=timezone.now().date(),
            activity_tournament=tournament,
            source_code="SZ252",
            debates_since_previous_level=3,
            cumulative_debates=3,
        )

        response = self.client.get(reverse("statistics_dashboard") + "?q=SZ252")

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("debate_activity_list"), response["Location"])
        self.assertIn("q=SZ252", response["Location"])
        self.assertIn("view=overview", response["Location"])

        response = self.client.get(reverse("debate_activity_list") + "?view=stats&q=SZ252")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["view_mode"], "stats")
        self.assertContains(response, "Stats Judge")
        self.assertContains(response, "SZ252")
        # The milestone table names the tournament it was derived from, as
        # provenance for the accreditation.
        self.assertContains(response, "3. západ")
        self.assertNotContains(response, "Účasť bez rozhodovania")
        self.assertNotContains(response, "attendance")

    def test_debate_activity_list_searches_by_tournament_code(self):
        user = get_user_model().objects.create_user("debate-code", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="debate-code", password="secret")
        judge = JudgeProfile.objects.create(name="Code Search Judge")
        tournament = create_activity_tournament(
            20,
            name="3. západoslovenský turnaj",
            short_name="SZ262 · 3. západ",
            season="2025/2026",
        )
        season, _ = attach_activity_catalog(
            tournament,
            season_slug="sdl-2025-2026",
            region_name="Západ",
            region_slug="zapad",
        )
        JudgeActivityStat.objects.create(
            activity_tournament=tournament,
            judge_profile=judge,
            unknown_count=4,
            total_count=4,
        )

        response = self.client.get(
            reverse("debate_activity_list")
            + f"?view=tournaments&league=sdl&season={season.slug}&q=SZ262"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["view_mode"], "tournaments")
        self.assertContains(response, "Code Search Judge")
        self.assertContains(response, "SZ262")
        self.assertContains(response, "3. západ")

    def test_profile_statistics_section_shows_milestones_and_pending_current_data(self):
        user = get_user_model().objects.create_user("profile-stats", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="profile-stats", password="secret")
        judge = JudgeProfile.objects.create(name="Profile Stats", accreditation_level=3)
        tournament = create_activity_tournament(
            19,
            name="Third West",
            short_name="SZ252 · 3. západ",
            season="2024/2025",
        )
        JudgeActivityRoundRecord.objects.create(
            activity_tournament=tournament,
            judge_profile=judge,
            source_system="referee-officials-xlsx",
            source_name=judge.name,
            round_number=1,
            raw_value="1",
            observed_level=1,
            source_row=20,
            source_column=5,
            source_column_header="SZ252-1",
        )
        JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=1,
            achieved_on=timezone.now().date(),
            activity_tournament=tournament,
            source_code="SZ252",
            debates_since_previous_level=2,
            cumulative_debates=2,
        )
        JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=2,
            achieved_on=timezone.now().date(),
            activity_tournament=tournament,
            source_code="SZ252",
            debates_since_previous_level=5,
            cumulative_debates=7,
        )
        JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=3,
            achieved_on=timezone.now().date(),
            source_system=JudgeAccreditationMilestone.SOURCE_LIVE,
            source_code=JudgeAccreditationMilestone.SOURCE_LIVE,
            debates_since_previous_level=0,
            debates_since_previous_level_pending=True,
            cumulative_debates=7,
        )

        response = self.client.get(
            reverse("judge_detail", args=[judge.public_id]) + "?section=statistics"
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Štatistiky")
        self.assertContains(response, 'id="sekcia-statistics" data-judge-section="statistics" open')
        self.assertContains(response, "SZ252 · 3. západ")
        self.assertContains(response, "Neznáme dáta")
        self.assertContains(response, "2. stupeň")
        self.assertContains(response, "3. stupeň")
        self.assertContains(response, timezone.now().date().isoformat())

        # Without ?section= every section is closed, but rendered on the server.
        response = self.client.get(reverse("judge_detail", args=[judge.public_id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Získanie akreditácie")
        self.assertContains(response, 'id="sekcia-statistics" data-judge-section="statistics">')
        self.assertContains(response, "Trvalo 2 debát")
        self.assertContains(response, "Trvalo 5 debát")
        self.assertContains(response, "Neznáme dáta")
        self.assertContains(response, "3. stupeň")

    def test_enabled_2fa_requires_code_after_login(self):
        user = get_user_model().objects.create_user("twofactor", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        secret = generate_totp_secret()
        UserTwoFactorConfig.objects.create(user=user, secret=secret, enabled=True)
        self.client.login(username="twofactor", password="secret")

        response = self.client.get(reverse("judge_list"))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("two_factor_verify"), response["Location"])

        code = totp_code(secret, counter_for_time())
        response = self.client.post(
            reverse("two_factor_verify"),
            {"code": code, "next": reverse("judge_list")},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("judge_list"))
        self.assertEqual(self.client.get(reverse("judge_list")).status_code, 200)

    def test_2fa_verification_locks_after_repeated_wrong_codes(self):
        user = get_user_model().objects.create_user("twofactor-lockout", password="secret")
        secret = generate_totp_secret()
        config = UserTwoFactorConfig.objects.create(user=user, secret=secret, enabled=True)
        self.client.login(username="twofactor-lockout", password="secret")
        wrong_code = "000000"
        if wrong_code == totp_code(secret, counter_for_time()):
            wrong_code = "111111"

        for _attempt in range(5):
            response = self.client.post(reverse("two_factor_verify"), {"code": wrong_code})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Overovanie je dočasne uzamknuté")
        config.refresh_from_db()
        self.assertEqual(config.failed_attempt_count, 5)
        self.assertGreater(config.locked_until, timezone.now())

        response = self.client.post(
            reverse("two_factor_verify"),
            {"code": totp_code(secret, counter_for_time())},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Overovanie je dočasne uzamknuté")

        config.locked_until = timezone.now() - timedelta(seconds=1)
        config.save(update_fields=["locked_until", "updated_at"])
        response = self.client.post(
            reverse("two_factor_verify"),
            {"code": totp_code(secret, counter_for_time())},
        )
        self.assertEqual(response.status_code, 302)
        config.refresh_from_db()
        self.assertEqual(config.failed_attempt_count, 0)
        self.assertIsNone(config.locked_until)

    def test_2fa_disable_respects_lockout(self):
        user = get_user_model().objects.create_user("twofactor-disable-lockout", password="secret")
        secret = generate_totp_secret()
        config = UserTwoFactorConfig.objects.create(user=user, secret=secret, enabled=True)
        self.client.login(username="twofactor-disable-lockout", password="secret")
        session = self.client.session
        session[TWO_FACTOR_SESSION_KEY] = user.pk
        session.save()
        wrong_code = "000000"
        if wrong_code == totp_code(secret, counter_for_time()):
            wrong_code = "111111"

        for _attempt in range(5):
            self.client.post(reverse("two_factor_disable"), {"code": wrong_code})

        response = self.client.post(
            reverse("two_factor_disable"),
            {"code": totp_code(secret, counter_for_time())},
        )
        self.assertEqual(response.status_code, 302)
        config.refresh_from_db()
        self.assertTrue(config.enabled)
        self.assertGreater(config.locked_until, timezone.now())

    def test_account_profile_is_read_only_and_settings_edits_account(self):
        user = get_user_model().objects.create_user(
            "account-user",
            password="secret",
            email="old@example.com",
            first_name="Old",
            last_name="Name",
        )
        self.client.login(username="account-user", password="secret")

        response = self.client.get(reverse("account_profile"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Môj profil")
        self.assertContains(response, reverse("account_settings"))
        self.assertNotContains(response, "Zmeniť heslo")
        self.assertNotContains(response, "Overiť nový email")

        response = self.client.get(reverse("account_settings"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nastavenia účtu")
        self.assertContains(response, "Účet")
        self.assertContains(response, "Heslo")
        self.assertContains(response, "2FA")

        response = self.client.post(
            reverse("account_settings"),
            {
                "action": "profile",
                "username": "account-updated",
                "first_name": "Nové",
                "last_name": "Meno",
                "email": "new@example.com",
            },
        )

        self.assertEqual(response.status_code, 302)
        user.refresh_from_db()
        self.assertEqual(user.username, "account-updated")
        self.assertEqual(user.first_name, "Nové")
        self.assertEqual(user.last_name, "Meno")
        self.assertEqual(user.email, "old@example.com")

    def test_registration_switch_controls_login_page_and_pending_links(self):
        response = self.client.get(reverse("login"))
        self.assertNotContains(response, reverse("registration_request"))
        self.assertEqual(self.client.get(reverse("registration_request")).status_code, 404)

        self.enable_registration()
        judge = JudgeProfile.objects.create(
            name="Registration Pending",
            primary_email="registration-pending@example.com",
        )
        response = self.client.get(reverse("login"))
        self.assertContains(response, reverse("registration_request"))
        self.client.post(
            reverse("registration_request"),
            {"email": judge.primary_email},
        )
        token = self.email_token("accounts/register")

        settings_object = RegistrySiteSettings.load()
        settings_object.registration_enabled = False
        settings_object.save(update_fields=["registration_enabled", "updated_at"])

        self.assertEqual(self.client.get(reverse("registration_request")).status_code, 404)
        self.assertEqual(
            self.client.get(reverse("registration_complete", args=[token])).status_code,
            404,
        )

    def test_registration_claims_profile_after_primary_email_verification(self):
        self.enable_registration()
        judge = JudgeProfile.objects.create(
            name="Laura Hašanová",
            primary_email="registered@example.com",
        )

        response = self.client.post(
            reverse("registration_request"),
            {"email": judge.primary_email},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ak je tento email v záznamoch databázy")
        self.assertEqual(len(mail.outbox), 1)
        token = self.email_token("accounts/register")

        response = self.client.post(
            reverse("registration_complete", args=[token]),
            {
                "password1": "RegistrationPass12345",
                "password2": "RegistrationPass12345",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("account_profile"))
        identity = VerifiedEmailIdentity.objects.get(
            normalized_email="registered@example.com"
        )
        self.assertEqual(identity.user.email, judge.primary_email)
        self.assertEqual(identity.user.username, "hasanova")
        self.assertEqual(identity.user.judge_profile_claim.judge_profile, judge)
        self.assertFalse(identity.user.groups.exists())
        self.assertFalse(identity.user.user_permissions.exists())
        challenge = AccountVerificationChallenge.objects.get(
            purpose=AccountVerificationChallenge.PURPOSE_REGISTRATION
        )
        self.assertIsNotNone(challenge.used_at)
        self.assertEqual(
            self.client.get(reverse("registration_complete", args=[token])).status_code,
            404,
        )

        self.client.logout()
        response = self.client.post(
            reverse("login"),
            {"username": judge.primary_email, "password": "RegistrationPass12345"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("account_profile"))
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 403)

    def test_registration_username_uses_numeric_suffix_when_surname_exists(self):
        self.enable_registration()
        get_user_model().objects.create_user("novak", password="secret")
        judge = JudgeProfile.objects.create(
            name="Ján Novák",
            primary_email="novak-registration@example.com",
        )
        self.client.post(
            reverse("registration_request"),
            {"email": judge.primary_email},
        )
        token = self.email_token("accounts/register")

        response = self.client.post(
            reverse("registration_complete", args=[token]),
            {
                "password1": "RegistrationPass12345",
                "password2": "RegistrationPass12345",
            },
        )

        self.assertEqual(response.status_code, 302)
        identity = VerifiedEmailIdentity.objects.get(
            normalized_email="novak-registration@example.com"
        )
        self.assertEqual(identity.user.username, "novak2")

    def test_registration_username_falls_back_when_name_has_no_ascii_text(self):
        self.enable_registration()
        get_user_model().objects.create_user("user", password="secret")
        judge = JudgeProfile.objects.create(
            name="😀",
            primary_email="fallback-registration@example.com",
        )
        self.client.post(
            reverse("registration_request"),
            {"email": judge.primary_email},
        )
        token = self.email_token("accounts/register")

        response = self.client.post(
            reverse("registration_complete", args=[token]),
            {
                "password1": "RegistrationPass12345",
                "password2": "RegistrationPass12345",
            },
        )

        self.assertEqual(response.status_code, 302)
        identity = VerifiedEmailIdentity.objects.get(
            normalized_email="fallback-registration@example.com"
        )
        self.assertEqual(identity.user.username, "user2")

    def test_self_service_login_ignores_forbidden_next_urls(self):
        user = get_user_model().objects.create_user(
            "self-next",
            email="self-next@example.com",
            password="secret",
        )
        judge = JudgeProfile.objects.create(
            name="Self Next Judge",
            primary_email=user.email,
        )
        VerifiedEmailIdentity.objects.create(
            user=user,
            email=user.email,
            normalized_email=user.email,
        )
        UserJudgeProfileClaim.objects.create(
            user=user,
            judge_profile=judge,
            claimed_email=user.email,
        )

        for next_url in [reverse("dashboard"), reverse("judge_list")]:
            with self.subTest(next_url=next_url):
                self.client.logout()
                response = self.client.post(
                    f"{reverse('login')}?next={next_url}",
                    {"username": user.email, "password": "secret"},
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], reverse("account_profile"))

    def test_viewer_login_can_follow_permitted_next_url(self):
        user = get_user_model().objects.create_user("viewer-next", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")

        response = self.client.post(
            f"{reverse('login')}?next={reverse('judge_list')}",
            {"username": "viewer-next", "password": "secret"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("judge_list"))

    def test_expired_registration_link_cannot_create_account(self):
        self.enable_registration()
        judge = JudgeProfile.objects.create(
            name="Expired Registration",
            primary_email="expired-registration@example.com",
        )
        self.client.post(reverse("registration_request"), {"email": judge.primary_email})
        token = self.email_token("accounts/register")
        challenge = AccountVerificationChallenge.objects.get()
        challenge.expires_at = timezone.now() - timedelta(seconds=1)
        challenge.save(update_fields=["expires_at", "updated_at"])

        self.assertEqual(
            self.client.get(reverse("registration_complete", args=[token])).status_code,
            404,
        )
        self.assertFalse(get_user_model().objects.filter(email=judge.primary_email).exists())

    def test_registration_accepts_inactive_profile_additional_email(self):
        self.enable_registration()
        judge = JudgeProfile.objects.create(
            name="Inactive Registration",
            primary_email="old-inactive@example.com",
            additional_emails=["inactive-registration@example.com"],
            active=False,
        )

        response = self.client.post(
            reverse("registration_request"),
            {"email": judge.additional_emails[0]},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        challenge = AccountVerificationChallenge.objects.get()
        self.assertEqual(challenge.judge_profile, judge)

    def test_registration_does_not_send_email_for_unknown_or_ambiguous_claim(self):
        self.enable_registration()
        JudgeProfile.objects.create(
            name="Conflict One",
            primary_email="conflict@example.com",
        )
        JudgeProfile.objects.create(
            name="Conflict Two",
            additional_emails=["conflict@example.com"],
        )

        for email in ["unknown@example.com", "conflict@example.com"]:
            with self.subTest(email=email):
                response = self.client.post(
                    reverse("registration_request"),
                    {"email": email},
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Ak je tento email v záznamoch databázy")
                self.assertContains(response, "sezóne 2026/2027 alebo neskôr")
                self.assertContains(response, "tabbycat@sda.sk")

        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(AccountVerificationChallenge.objects.exists())

    def test_email_change_needs_confirmation_and_keeps_profile_claim(self):
        user = get_user_model().objects.create_user(
            "email-change-user",
            email="old-change@example.com",
            password="secret",
        )
        judge = JudgeProfile.objects.create(name="Email Change Judge")
        VerifiedEmailIdentity.objects.create(
            user=user,
            email=user.email,
            normalized_email=user.email,
        )
        UserJudgeProfileClaim.objects.create(
            user=user,
            judge_profile=judge,
            claimed_email=user.email,
        )
        self.client.login(username="email-change-user", password="secret")

        response = self.client.post(
            reverse("account_settings"),
            {"action": "email_change", "email": "new-change@example.com", "current_password": "secret"},
        )

        self.assertEqual(response.status_code, 302)
        user.refresh_from_db()
        self.assertEqual(user.email, "old-change@example.com")
        token = self.email_token("accounts/email/change")

        response = self.client.get(
            reverse("account_email_change_confirm", args=[token])
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("account_settings"))
        user.refresh_from_db()
        self.assertEqual(user.email, "new-change@example.com")
        self.assertEqual(
            user.verified_email_identity.normalized_email,
            "new-change@example.com",
        )
        self.assertEqual(user.judge_profile_claim.judge_profile, judge)

    def test_password_reset_only_sends_to_verified_email_identity(self):
        verified = get_user_model().objects.create_user(
            "verified-reset",
            email="verified-reset@example.com",
            password="secret",
        )
        get_user_model().objects.create_user(
            "plain-reset",
            email="plain-reset@example.com",
            password="secret",
        )
        VerifiedEmailIdentity.objects.create(
            user=verified,
            email=verified.email,
            normalized_email=verified.email,
        )

        verified_response = self.client.post(
            reverse("password_reset"),
            {"email": verified.email},
        )
        plain_response = self.client.post(
            reverse("password_reset"),
            {"email": "plain-reset@example.com"},
        )

        self.assertEqual(verified_response.status_code, 302)
        self.assertEqual(plain_response.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("accounts/reset/", mail.outbox[0].body)

    def test_self_profile_shows_safe_judge_stats_and_feedback_sections(self):
        user = get_user_model().objects.create_user(
            "self-stats",
            email="self-stats@example.com",
            password="secret",
        )
        judge = JudgeProfile.objects.create(
            name="Self Stats Judge",
            accreditation_level=1,
        )
        VerifiedEmailIdentity.objects.create(
            user=user,
            email=user.email,
            normalized_email=user.email,
        )
        UserJudgeProfileClaim.objects.create(
            user=user,
            judge_profile=judge,
            claimed_email=user.email,
        )
        cycle = get_or_create_current_cycle(judge)
        tournament = Tournament.objects.get()
        assessor = JudgeProfile.objects.create(name="Self Stats Assessor")
        expires_at = timezone.now() + timedelta(days=30)
        for index, assessment in enumerate(
            [Feedback.ASSESSMENT_POSITIVE, Feedback.ASSESSMENT_NEGATIVE],
            start=1,
        ):
            feedback = Feedback.objects.create(
                source_system="manual",
                source_feedback_id=f"self-stat-{index}",
                idempotency_key=f"manual:self-stat:{index}",
                judge_profile=judge,
                source_judge_profile=assessor,
                tournament=tournament,
                source_type=Feedback.SOURCE_ADJUDICATOR,
                adjudicator_assessment=assessment,
                assessment_cycle=cycle,
                assessment_expires_at=expires_at,
                assessment_counts_toward_accreditation=True,
                ignored=False,
                raw_payload_hash=f"self-stat-hash-{index}",
            )
            FeedbackAnswer.objects.create(
                feedback=feedback,
                question_reference=f"assessment_comment_{index}",
                question_text="Komentár",
                answer_type="text",
                raw_value="Tajný prijatý komentár",
                normalized_value="Tajný prijatý komentár",
            )
        given_target = JudgeProfile.objects.create(name="Given Target Judge")
        given_feedback = Feedback.objects.create(
            source_system="manual",
            source_feedback_id="self-stat-given",
            idempotency_key="manual:self-stat:given",
            judge_profile=given_target,
            source_judge_profile=judge,
            tournament=tournament,
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE,
            assessment_cycle=get_or_create_current_cycle(given_target),
            assessment_expires_at=expires_at,
            assessment_counts_toward_accreditation=True,
            ignored=False,
            raw_payload_hash="self-stat-given-hash",
        )
        FeedbackAnswer.objects.create(
            feedback=given_feedback,
            question_reference="assessment_comment_given",
            question_text="Komentár",
            answer_type="text",
            raw_value="Udelený komentár",
            normalized_value="Udelený komentár",
        )
        Feedback.objects.create(
            source_system="manual",
            source_feedback_id="self-stat-team",
            idempotency_key="manual:self-stat:team",
            judge_profile=judge,
            source_display_name="Team Feedback Source",
            tournament=tournament,
            source_type=Feedback.SOURCE_TEAM,
            raw_payload_hash="self-stat-team-hash",
        )
        activity_tournament = create_activity_tournament(
            98,
            name="Self Activity",
            short_name="SELF · turnaj",
            season="2025/2026",
        )
        JudgeActivityStat.objects.create(
            activity_tournament=activity_tournament,
            judge_profile=judge,
            unknown_count=3,
            trainee_count=1,
            total_count=3,
        )
        JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=1,
            achieved_on=timezone.localdate(),
            debates_since_previous_level=1,
            cumulative_debates=1,
        )
        self.client.login(username="self-stats", password="secret")

        response = self.client.get(reverse("account_profile"))

        # Môj profil is the person page in self mode: the Rozhodca tab opens
        # with the accreditation status, posudky have their own tab.
        self.assertContains(response, "Self Stats Judge")
        self.assertContains(response, "Stav akreditácie")
        self.assertContains(response, "Postup k ")
        self.assertContains(response, 'href="?tab=posudky"')
        self.assertContains(response, "S akreditáciou")
        self.assertContains(response, "2025/2026")
        self.assertContains(response, "Získanie akreditácie")
        self.assertContains(response, "1. stupeň")
        self.assertNotContains(response, "Tajný prijatý komentár")
        self.assertNotContains(response, "Udelený komentár")
        self.assertNotContains(response, "Team Feedback Source")
        self.assertNotContains(response, "Zdroje posudkov")
        self.assertNotContains(response, "Možno navrhnúť zvýšenie")
        self.assertNotContains(response, "Treba navrhnúť zvýšenie")
        self.assertNotContains(response, "Pridať posudok")
        self.assertNotContains(response, "Vymazať")

        response = self.client.get(f"{reverse('account_profile')}?tab=posudky")
        self.assertContains(response, "Pozitívne")
        self.assertContains(response, "Negatívne")
        self.assertContains(response, "50 %")
        self.assertContains(response, "Aktuálne posudky o profile")
        self.assertContains(response, "Expirované")
        self.assertContains(response, "Archivované")
        self.assertContains(response, "Self Stats Assessor")
        self.assertContains(response, "Ráta sa")
        self.assertNotContains(response, "Tajný prijatý komentár")
        self.assertNotContains(response, "Team Feedback Source")

        response = self.client.get(f"{reverse('account_profile')}?section=given")

        self.assertContains(response, "Udelené posudky")
        self.assertContains(response, "Given Target Judge")
        self.assertContains(response, "Udelený komentár")
        self.assertNotContains(response, "Tajný prijatý komentár")

    def test_user_can_change_own_password_from_account_settings(self):
        user = get_user_model().objects.create_user("password-user", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="password-user", password="secret")

        response = self.client.post(
            reverse("account_settings"),
            {
                "action": "password",
                "old_password": "secret",
                "new_password1": "NewStrongPass12345",
                "new_password2": "NewStrongPass12345",
            },
        )

        self.assertEqual(response.status_code, 302)
        user.refresh_from_db()
        self.assertTrue(user.check_password("NewStrongPass12345"))
        self.assertEqual(self.client.get(reverse("judge_list")).status_code, 200)

    def test_user_can_enable_2fa_from_account_settings(self):
        user = get_user_model().objects.create_user("setup-2fa", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="setup-2fa", password="secret")

        response = self.client.get(reverse("account_settings"))
        self.assertEqual(response.status_code, 200)
        config = UserTwoFactorConfig.objects.get(user=user)
        code = totp_code(config.secret, counter_for_time())

        response = self.client.post(
            reverse("account_settings"),
            {"action": "enable_2fa", "code": code},
        )

        self.assertEqual(response.status_code, 302)
        config.refresh_from_db()
        self.assertTrue(config.enabled)
        self.assertEqual(self.client.get(reverse("judge_list")).status_code, 200)

    def test_two_factor_verify_ignores_forbidden_next_for_self_service_user(self):
        user = get_user_model().objects.create_user(
            "self-2fa-next",
            email="self-2fa-next@example.com",
            password="secret",
        )
        judge = JudgeProfile.objects.create(
            name="Self 2FA Next Judge",
            primary_email=user.email,
        )
        VerifiedEmailIdentity.objects.create(
            user=user,
            email=user.email,
            normalized_email=user.email,
        )
        UserJudgeProfileClaim.objects.create(
            user=user,
            judge_profile=judge,
            claimed_email=user.email,
        )
        secret = generate_totp_secret()
        UserTwoFactorConfig.objects.create(user=user, secret=secret, enabled=True)
        self.client.login(username="self-2fa-next", password="secret")

        response = self.client.post(
            f"{reverse('two_factor_verify')}?next={reverse('judge_list')}",
            {"code": totp_code(secret, counter_for_time())},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("account_profile"))

    def test_legacy_2fa_setup_url_uses_account_settings(self):
        user = get_user_model().objects.create_user("legacy-2fa", password="secret")
        self.client.login(username="legacy-2fa", password="secret")

        response = self.client.get(reverse("two_factor_setup"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nastavenia účtu")

    def test_bulk_accreditation_requires_manage_permission(self):
        user = get_user_model().objects.create_user("profile-viewer", password="secret")
        permissions = Permission.objects.filter(
            content_type__app_label="registry",
            codename="view_judgeprofile",
        )
        user.user_permissions.set(permissions)
        self.client.login(username="profile-viewer", password="secret")

        self.assertEqual(
            self.client.get(reverse("bulk_accreditation_actions")).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("assessor_authorization_list")).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("judge_activity_management")).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("judge_activity_deactivation")).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("judge_activity_tournament_management")).status_code,
            403,
        )

    def test_duplicate_profile_tool_requires_merge_permission(self):
        user = get_user_model().objects.create_user("duplicate-viewer", password="secret")
        self.client.login(username="duplicate-viewer", password="secret")

        self.assertEqual(self.client.get(reverse("judge_duplicate_profiles")).status_code, 403)

    def test_duplicate_profile_suggestions_include_diacritics_and_same_surname_only(self):
        canonical = JudgeProfile.objects.create(name="Jakub Andrej Filčák")
        duplicate = JudgeProfile.objects.create(name="Jakub Andrej Filčak")
        same_surname = JudgeProfile.objects.create(name="Adela Marková")
        other_same_surname = JudgeProfile.objects.create(name="Ali Marková")
        same_first = JudgeProfile.objects.create(name="Alexandra Horkavá")
        different_surname = JudgeProfile.objects.create(name="Alexandra Chomová")

        suggestions = duplicate_profile_suggestions()

        pairs = {
            frozenset([suggestion.source.pk, suggestion.target.pk]): suggestion
            for suggestion in suggestions
        }
        normalized = pairs[frozenset([canonical.pk, duplicate.pk])]
        surname_match = pairs[frozenset([same_surname.pk, other_same_surname.pk])]
        self.assertEqual(normalized.confidence, "medium")
        self.assertTrue(normalized.default_selected)
        self.assertEqual(surname_match.confidence, "low")
        self.assertFalse(surname_match.default_selected)
        self.assertNotIn(frozenset([same_first.pk, different_surname.pk]), pairs)

    def test_ignored_duplicate_pair_is_hidden_from_default_suggestions(self):
        first = JudgeProfile.objects.create(name="Anna Duplicitná")
        second = JudgeProfile.objects.create(name="Anna Duplicitna")
        pair_key = ":".join(sorted([str(first.public_id), str(second.public_id)]))
        JudgeProfileMergeIgnore.objects.create(
            pair_key=pair_key,
            profile_a_public_id=first.public_id,
            profile_b_public_id=second.public_id,
            profile_a_name=first.name,
            profile_b_name=second.name,
        )

        visible_pair_keys = {
            suggestion.pair_key for suggestion in duplicate_profile_suggestions()
        }
        all_pair_keys = {
            suggestion.pair_key
            for suggestion in duplicate_profile_suggestions(include_ignored=True)
        }
        self.assertNotIn(pair_key, visible_pair_keys)
        self.assertIn(pair_key, all_pair_keys)

    def test_duplicate_profile_page_bulk_merges_selected_pair(self):
        user = get_user_model().objects.create_user("duplicate-admin", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="merge_judgeprofile",
        )
        user.user_permissions.add(permission)
        self.client.login(username="duplicate-admin", password="secret")
        source = JudgeProfile.objects.create(name="Merge Source", primary_email="same@example.com")
        target = JudgeProfile.objects.create(name="Merge Target")
        pair_value = f"{source.public_id}:{target.public_id}"

        response = self.client.post(
            reverse("judge_duplicate_profiles_merge"),
            {"merge_pairs": [pair_value]},
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(JudgeProfile.objects.filter(pk=source.pk).exists())
        target.refresh_from_db()
        self.assertEqual(target.primary_email, "same@example.com")

    def test_bulk_accreditation_increase_creates_proposals(self):
        user = get_user_model().objects.create_user("bulk-admin", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="bulk-admin", password="secret")
        anna = JudgeProfile.objects.create(name="Anna", accreditation_level=0)
        beata = JudgeProfile.objects.create(name="Beata", accreditation_level=1)

        response = self.client.post(
            reverse("bulk_accreditation_actions"),
            {
                "judges": [anna.pk, beata.pk],
                "action": "increase",
                "note": "Hromadné rozhodnutie",
            },
        )

        self.assertEqual(response.status_code, 302)
        anna.refresh_from_db()
        beata.refresh_from_db()
        # Levels only change when the committee approves the proposals.
        self.assertEqual(anna.accreditation_level, 0)
        self.assertEqual(beata.accreditation_level, 1)
        pending = AccreditationProposal.objects.filter(
            status=AccreditationProposal.STATUS_PENDING,
            proposal_note="Hromadné rozhodnutie",
        )
        self.assertEqual(
            sorted(pending.values_list("judge_profile__name", "target_level")),
            [("Anna", 1), ("Beata", 2)],
        )
        self.assertFalse(
            AccreditationEvent.objects.filter(
                action=AccreditationEvent.ACTION_LEVEL_INCREASED,
            ).exists()
        )

    def test_bulk_accreditation_decreases_multiple_judges(self):
        user = get_user_model().objects.create_user("bulk-lower-admin", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="bulk-lower-admin", password="secret")
        anna = JudgeProfile.objects.create(name="Anna", accreditation_level=3)
        beata = JudgeProfile.objects.create(name="Beata", accreditation_level=2)

        response = self.client.post(
            reverse("bulk_accreditation_actions"),
            {
                "judges": [anna.pk, beata.pk],
                "action": "decrease",
                "note": "Hromadné zníženie",
            },
        )

        self.assertEqual(response.status_code, 302)
        anna.refresh_from_db()
        beata.refresh_from_db()
        self.assertEqual(anna.accreditation_level, 2)
        self.assertEqual(beata.accreditation_level, 1)
        self.assertEqual(
            AccreditationEvent.objects.filter(
                action=AccreditationEvent.ACTION_LEVEL_DECREASED,
                note="Hromadné zníženie",
            ).count(),
            2,
        )

    def test_bulk_accreditation_can_suspend_and_restore_multiple_judges(self):
        user = get_user_model().objects.create_user("bulk-status-admin", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="bulk-status-admin", password="secret")
        anna = JudgeProfile.objects.create(name="Anna")
        beata = JudgeProfile.objects.create(name="Beata")

        response = self.client.post(
            reverse("bulk_accreditation_actions"),
            {"judges": [anna.pk, beata.pk], "action": "suspend", "note": "Kontrola"},
        )

        self.assertEqual(response.status_code, 302)
        anna.refresh_from_db()
        beata.refresh_from_db()
        self.assertEqual(anna.accreditation_status, JudgeProfile.ACCREDITATION_SUSPENDED)
        self.assertEqual(beata.accreditation_status, JudgeProfile.ACCREDITATION_SUSPENDED)

        response = self.client.post(
            reverse("bulk_accreditation_actions"),
            {"judges": [anna.pk, beata.pk], "action": "restore", "note": "Obnovené"},
        )

        self.assertEqual(response.status_code, 302)
        anna.refresh_from_db()
        beata.refresh_from_db()
        self.assertEqual(anna.accreditation_status, JudgeProfile.ACCREDITATION_ACTIVE)
        self.assertEqual(beata.accreditation_status, JudgeProfile.ACCREDITATION_ACTIVE)

    def test_judge_activity_management_page_is_available_to_accreditation_admin(self):
        user = get_user_model().objects.create_user("activity-admin", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="activity-admin", password="secret")
        JudgeProfile.objects.create(name="Activity Visible", active=True)

        response = self.client.get(reverse("judge_activity_management"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Aktivita profilov")
        self.assertContains(response, reverse("judge_activity_management"))
        self.assertContains(response, reverse("judge_activity_deactivation"))
        self.assertNotContains(response, reverse("judge_activity_tournament_management"))
        self.assertContains(
            response,
            f'<a href="{reverse("management_hub")}" aria-current="page">Nástroje</a>',
            html=True,
        )
        self.assertContains(response, "Activity Visible")
        self.assertContains(response, 'name="activity_payload"')
        self.assertNotContains(response, 'name="judge_ids"')
        self.assertNotContains(response, 'name="active_judges"')

    def test_judge_activity_management_updates_visible_profiles_only(self):
        user = get_user_model().objects.create_user("activity-editor", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="activity-editor", password="secret")
        stays_active = JudgeProfile.objects.create(name="Stays Active", active=True)
        becomes_inactive = JudgeProfile.objects.create(name="Becomes Inactive", active=True)
        becomes_active = JudgeProfile.objects.create(name="Becomes Active", active=False)
        untouched = JudgeProfile.objects.create(name="Untouched Inactive", active=False)

        response = self.client.post(
            reverse("judge_activity_management") + "?active=all",
            {
                "activity_payload": json.dumps(
                    [
                        {"id": stays_active.pk, "active": True},
                        {"id": becomes_inactive.pk, "active": False},
                        {"id": becomes_active.pk, "active": True},
                    ]
                )
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("judge_activity_management") + "?active=all")
        stays_active.refresh_from_db()
        becomes_inactive.refresh_from_db()
        becomes_active.refresh_from_db()
        untouched.refresh_from_db()
        self.assertTrue(stays_active.active)
        self.assertFalse(becomes_inactive.active)
        self.assertTrue(becomes_active.active)
        self.assertFalse(untouched.active)
        self.assertIsNone(stays_active.activity_baseline_at)
        self.assertIsNotNone(becomes_active.activity_baseline_at)
        self.assertEqual(AccreditationEvent.objects.count(), 0)

    @override_settings(DATA_UPLOAD_MAX_NUMBER_FIELDS=20)
    def test_judge_activity_management_uses_compact_payload_for_large_lists(self):
        user = get_user_model().objects.create_user("activity-compact", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="activity-compact", password="secret")
        judges = [
            JudgeProfile.objects.create(name=f"Compact {index}", active=True)
            for index in range(30)
        ]
        payload = [
            {"id": judge.pk, "active": index < 5} for index, judge in enumerate(judges)
        ]

        response = self.client.post(
            reverse("judge_activity_management") + "?active=all",
            {"activity_payload": json.dumps(payload)},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(JudgeProfile.objects.filter(name__startswith="Compact", active=True).count(), 5)
        self.assertEqual(
            JudgeProfile.objects.filter(name__startswith="Compact", active=False).count(),
            25,
        )

    def test_judge_activity_management_filters_profiles(self):
        user = get_user_model().objects.create_user("activity-filter", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="activity-filter", password="secret")
        active_judge = JudgeProfile.objects.create(
            name="Filter Active",
            primary_email="active-filter@example.com",
            active=True,
        )
        inactive_judge = JudgeProfile.objects.create(
            name="Filter Inactive",
            primary_email="inactive-filter@example.com",
            active=False,
        )

        response = self.client.get(reverse("judge_activity_management"))
        self.assertContains(response, active_judge.name)
        self.assertNotContains(response, inactive_judge.name)

        response = self.client.get(reverse("judge_activity_management") + "?active=inactive")
        self.assertNotContains(response, active_judge.name)
        self.assertContains(response, inactive_judge.name)

        response = self.client.get(reverse("judge_activity_management") + "?active=all")
        self.assertContains(response, active_judge.name)
        self.assertContains(response, inactive_judge.name)

        response = self.client.get(
            reverse("judge_activity_management") + "?active=all&q=inactive-filter"
        )
        self.assertNotContains(response, active_judge.name)
        self.assertContains(response, inactive_judge.name)

    def test_judge_activity_tournament_management_page_is_available_to_accreditation_admin(self):
        user = get_user_model().objects.create_user("activity-tournament-admin", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="activity-tournament-admin", password="secret")
        create_activity_tournament(1, name="Season Managed Open", short_name="SMO")

        response = self.client.get(reverse("judge_activity_tournament_management"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ligy, sezóny a turnaje")
        self.assertContains(response, "Ligy a sezóny")
        self.assertContains(response, "Turnaje")
        self.assertNotContains(response, "Season Managed Open")
        self.assertContains(response, "JDL 1. kat")
        self.assertContains(response, "JDL 2. kat")
        self.assertContains(response, "SDL")

        response = self.client.get(reverse("judge_activity_tournament_management") + "?tab=tournaments")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Season Managed Open")

    def test_judge_activity_tournament_management_updates_visible_tournaments_only(self):
        user = get_user_model().objects.create_user("activity-season-editor", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="activity-season-editor", password="secret")
        first = create_activity_tournament(1, name="First Season Open", season="2025/2026")
        second = create_activity_tournament(2, name="Second Season Open", season="2025/2026")
        untouched = create_activity_tournament(3, name="Untouched Season Open", season="2024/2025")
        old_season, old_region = attach_activity_catalog(
            first,
            season_slug="sdl-2025-2026",
            region_name="Stred",
            region_slug="stred",
        )
        attach_activity_catalog(
            second,
            season_slug="sdl-2025-2026",
            region_name="Stred",
            region_slug="stred",
        )
        new_season, new_region = attach_activity_catalog(
            untouched,
            season_slug="sdl-2026-2027",
            season_name="2026/2027",
            region_name="Západ",
            region_slug="zapad",
        )

        response = self.client.post(
            reverse("judge_activity_tournament_management")
            + f"?league=sdl&season={old_season.slug}",
            {
                "action": "save_tournaments",
                "tournament_ids": [first.pk, second.pk],
                "fsdl_tournament_ids": [second.pk],
                f"activity_season_{first.pk}": new_season.pk,
                f"activity_region_{first.pk}": new_region.pk,
                f"activity_season_{second.pk}": old_season.pk,
                f"activity_region_{second.pk}": old_region.pk,
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response["Location"],
            reverse("judge_activity_tournament_management")
            + f"?league=sdl&season={old_season.slug}",
        )
        first.refresh_from_db()
        second.refresh_from_db()
        untouched.refresh_from_db()
        self.assertEqual(first.activity_season, new_season)
        self.assertEqual(first.activity_region, new_region)
        self.assertEqual(second.activity_season, old_season)
        self.assertEqual(second.activity_region, old_region)
        self.assertFalse(first.is_fsdl)
        self.assertTrue(second.is_fsdl)
        self.assertEqual(untouched.activity_season, new_season)
        self.assertFalse(untouched.is_fsdl)

    def test_judge_activity_tournament_management_filters_tournaments(self):
        user = get_user_model().objects.create_user("activity-season-filter", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="activity-season-filter", password="secret")
        current = create_activity_tournament(
            1,
            name="Current League Open",
            short_name="CLO",
            season="2026/2027",
            league="SDL",
        )
        old = create_activity_tournament(
            2,
            name="Old League Open",
            short_name="OLO",
            season="2025/2026",
            league="KSD",
        )

        current_season, current_region = attach_activity_catalog(
            current,
            season_slug="sdl-2026-2027",
            region_name="Stred",
            region_slug="stred",
        )
        old_season, _ = attach_activity_catalog(
            old,
            league_name="JDL 1. kat",
            league_slug="jdl-1-kat",
            season_slug="jdl-2025-2026",
            region_name="Global",
            region_slug="global",
        )

        response = self.client.get(
            reverse("judge_activity_tournament_management")
            + f"?tab=tournaments&league=sdl&season={current_season.slug}&region={current_region.slug}"
        )
        self.assertContains(response, current.tournament_name)
        self.assertNotContains(response, "Old League Open")

        response = self.client.get(
            reverse("judge_activity_tournament_management")
            + f"?tab=tournaments&league=jdl-1-kat&season={old_season.slug}"
        )
        self.assertNotContains(response, "Current League Open")
        self.assertContains(response, old.tournament_name)

        response = self.client.get(reverse("judge_activity_tournament_management") + "?tab=tournaments&q=CLO")
        self.assertContains(response, "Current League Open")
        self.assertNotContains(response, "Old League Open")

    def test_automatic_deactivation_candidates_respect_thresholds_and_baseline(self):
        now = timezone.now()
        level_zero_due = JudgeProfile.objects.create(
            name="Level Zero Due",
            accreditation_level=0,
            last_activity_at=now - timedelta(days=366),
        )
        level_one_due = JudgeProfile.objects.create(
            name="Level One Due",
            accreditation_level=1,
            last_activity_at=now - timedelta(days=731),
        )
        protected_by_baseline = JudgeProfile.objects.create(
            name="Protected Baseline",
            accreditation_level=2,
            last_activity_at=now - timedelta(days=900),
            activity_baseline_at=now - timedelta(days=5),
        )
        recent = JudgeProfile.objects.create(
            name="Recent Activity",
            accreditation_level=0,
            last_activity_at=now - timedelta(days=30),
        )

        candidates = automatic_deactivation_candidates(at=now)
        candidate_judges = {candidate.judge for candidate in candidates}

        self.assertIn(level_zero_due, candidate_judges)
        self.assertIn(level_one_due, candidate_judges)
        self.assertNotIn(protected_by_baseline, candidate_judges)
        self.assertNotIn(recent, candidate_judges)

    def test_ignored_assessments_count_as_judge_activity(self):
        created_at = timezone.now() - timedelta(days=30)
        target = JudgeProfile.objects.create(name="Ignored Activity Target")
        assessor = JudgeProfile.objects.create(name="Ignored Activity Assessor")
        Feedback.objects.create(
            source_system="manual",
            source_feedback_id="ignored-activity-assessment",
            idempotency_key="manual:ignored-activity-assessment",
            judge_profile=target,
            source_judge_profile=assessor,
            tournament=Tournament.objects.get(),
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=Feedback.ASSESSMENT_NEGATIVE,
            ignored=True,
            confirmed=True,
            confirmed_at=created_at,
            source_created_at=created_at,
            raw_payload_hash="ignored-activity-hash",
        )

        self.assertEqual(calculate_judge_last_activity(target), created_at)
        self.assertEqual(calculate_judge_last_activity(assessor), created_at)

    def test_deactivate_inactive_judges_dry_run_and_commit(self):
        now = timezone.now()
        due = JudgeProfile.objects.create(
            name="Commit Due",
            accreditation_level=3,
            last_activity_at=now - timedelta(days=731),
        )
        recent = JudgeProfile.objects.create(
            name="Commit Recent",
            accreditation_level=3,
            last_activity_at=now - timedelta(days=30),
        )

        dry_run = deactivate_inactive_judges(commit=False, at=now)
        due.refresh_from_db()
        self.assertIn(due, {candidate.judge for candidate in dry_run})
        self.assertTrue(due.active)

        deactivated = deactivate_inactive_judges(commit=True, at=now)
        due.refresh_from_db()
        recent.refresh_from_db()
        self.assertIn(due, {candidate.judge for candidate in deactivated})
        self.assertFalse(due.active)
        self.assertTrue(recent.active)
        self.assertTrue(
            AccreditationEvent.objects.filter(
                judge_profile=due,
                action=AccreditationEvent.ACTION_NOTE,
                note__icontains="Automatická deaktivácia",
            ).exists()
        )

    def test_deactivate_inactive_judges_command_defaults_to_dry_run(self):
        now = timezone.now()
        judge = JudgeProfile.objects.create(
            name="Command Due",
            accreditation_level=0,
            last_activity_at=now - timedelta(days=366),
        )
        output = StringIO()

        call_command("deactivate_inactive_judges", stdout=output)
        judge.refresh_from_db()

        self.assertTrue(judge.active)
        self.assertIn("DRY-RUN", output.getvalue())

        call_command("deactivate_inactive_judges", "--commit", stdout=StringIO())
        judge.refresh_from_db()
        self.assertFalse(judge.active)

    def test_judge_activity_deactivation_page_previews_and_deactivates_candidates(self):
        user = get_user_model().objects.create_user("activity-deactivate", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="activity-deactivate", password="secret")
        judge = JudgeProfile.objects.create(
            name="UI Deactivation Due",
            accreditation_level=0,
            last_activity_at=timezone.now() - timedelta(days=366),
        )

        response = self.client.get(reverse("judge_activity_deactivation"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Automatická deaktivácia")
        self.assertContains(response, "UI Deactivation Due")
        judge.refresh_from_db()
        self.assertTrue(judge.active)

        response = self.client.post(reverse("judge_activity_deactivation"))
        self.assertEqual(response.status_code, 302)
        judge.refresh_from_db()
        self.assertFalse(judge.active)

    def test_assessor_authorization_page_updates_targets(self):
        user = get_user_model().objects.create_user("assessor-admin", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="assessor-admin", password="secret")
        level_zero = JudgeProfile.objects.create(name="Level Zero", accreditation_level=0)
        level_one = JudgeProfile.objects.create(name="Level One", accreditation_level=1)
        level_two = JudgeProfile.objects.create(name="Level Two", accreditation_level=2)
        level_three = JudgeProfile.objects.create(name="Level Three", accreditation_level=3)

        response = self.client.get(reverse("assessor_authorization_list"))

        self.assertNotContains(response, "Level Zero")
        self.assertNotContains(response, "Level One")
        self.assertContains(response, "Level Two")
        self.assertContains(response, "Level Three")

        response = self.client.post(
            reverse("assessor_authorization_list"),
            {
                "judge_ids": [level_zero.pk, level_two.pk, level_three.pk],
                f"targets_{level_zero.pk}": ["3"],
                f"targets_{level_two.pk}": ["1", "2"],
                f"targets_{level_three.pk}": ["1", "2", "3"],
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            set(
                AssessorAuthorization.objects.filter(
                    judge_profile=level_zero,
                    active=True,
                ).values_list("target_level", flat=True)
            ),
            set(),
        )
        self.assertEqual(
            set(
                AssessorAuthorization.objects.filter(
                    judge_profile=level_two,
                    active=True,
                ).values_list("target_level", flat=True)
            ),
            {1, 2},
        )
        self.assertEqual(
            set(
                AssessorAuthorization.objects.filter(
                    judge_profile=level_three,
                    active=True,
                ).values_list("target_level", flat=True)
            ),
            {1, 2, 3},
        )

    def test_assessor_authorization_page_shows_given_assessment_stats(self):
        user = get_user_model().objects.create_user("assessor-stats", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="assessor-stats", password="secret")
        assessor = JudgeProfile.objects.create(
            name="Assessor Stats",
            accreditation_level=3,
        )
        target = JudgeProfile.objects.create(name="Target Judge")
        tournament = Tournament.objects.get()
        for index, assessment in enumerate(
            [Feedback.ASSESSMENT_POSITIVE, Feedback.ASSESSMENT_NEGATIVE],
            start=1,
        ):
            Feedback.objects.create(
                source_system="manual",
                source_feedback_id=f"assessor-stats-{index}",
                idempotency_key=f"manual:assessor-stats:{index}",
                judge_profile=target,
                source_judge_profile=assessor,
                tournament=tournament,
                source_type=Feedback.SOURCE_ADJUDICATOR,
                adjudicator_assessment=assessment,
                confirmed=True,
                confirmed_at=timezone.now(),
                raw_payload_hash=f"assessor-stats-hash-{index}",
            )

        response = self.client.get(reverse("assessor_authorization_list"))

        self.assertContains(response, "Udelené posudky")
        self.assertContains(response, "+1")
        self.assertContains(response, "-1")

    def test_judge_profile_uses_negative_assessments_and_percent_ratio(self):
        user = get_user_model().objects.create_user("profile-summary", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="profile-summary", password="secret")
        judge = JudgeProfile.objects.create(name="Ratio Judge", accreditation_level=0)
        assessor = JudgeProfile.objects.create(name="Ratio Assessor", accreditation_level=3)
        cycle = get_or_create_current_cycle(judge)
        tournament = Tournament.objects.get()
        expires_at = timezone.now() + timedelta(days=30)
        for index, assessment in enumerate(
            [Feedback.ASSESSMENT_POSITIVE, Feedback.ASSESSMENT_NEGATIVE],
            start=1,
        ):
            Feedback.objects.create(
                source_system="manual",
                source_feedback_id=f"profile-ratio-{index}",
                idempotency_key=f"manual:profile-ratio:{index}",
                judge_profile=judge,
                source_judge_profile=assessor,
                tournament=tournament,
                source_type=Feedback.SOURCE_ADJUDICATOR,
                adjudicator_assessment=assessment,
                assessment_cycle=cycle,
                assessment_target_level=1,
                assessment_expires_at=expires_at,
                assessment_counts_toward_accreditation=True,
                confirmed=True,
                confirmed_at=timezone.now(),
                raw_payload_hash=f"profile-ratio-hash-{index}",
            )

        response = self.client.get(reverse("judge_detail", args=[judge.public_id]))

        self.assertContains(response, "Negatívne posudky")
        self.assertContains(response, "50 %")
        self.assertNotContains(response, "Sťažnosti za rok")

    def test_level_three_judge_profile_hides_current_cycle(self):
        user = get_user_model().objects.create_user("level-three-profile", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="level-three-profile", password="secret")
        judge = JudgeProfile.objects.create(name="Third Level", accreditation_level=3)

        response = self.client.get(reverse("judge_detail", args=[judge.public_id]))

        self.assertNotContains(response, "Aktuálny cyklus")

    def test_judge_profile_mobile_shows_debate_activity_stats(self):
        user = get_user_model().objects.create_user("mobile-activity", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="mobile-activity", password="secret")
        judge = JudgeProfile.objects.create(name="Mobile Activity")
        activity_tournament = create_activity_tournament(
            1,
            name="SDA Open 2026",
            short_name="SDA Open",
        )
        JudgeActivityStat.objects.create(
            activity_tournament=activity_tournament,
            judge_profile=judge,
            chair_count=3,
            panellist_count=4,
            trainee_count=2,
            total_count=7,
        )

        response = self.client.get(reverse("judge_detail", args=[judge.public_id]))

        self.assertContains(response, "Odrozhodované debaty")
        self.assertContains(response, reverse("judge_activity_detail", args=[judge.public_id]))
        self.assertContains(response, "Odrozhodované turnaje")
        self.assertNotContains(response, "SDA Open")
        self.assertNotContains(response, "C 3")

    def test_judge_activity_detail_filters_and_counts_visible_tournaments(self):
        user = get_user_model().objects.create_user("activity-detail", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="activity-detail", password="secret")
        judge = JudgeProfile.objects.create(name="Activity Detail")
        sda_open = create_activity_tournament(
            1,
            name="SDA Open 2027",
            short_name="SZ252 · 3. západ",
            season="2026/2027",
        )
        old_open = create_activity_tournament(
            2,
            name="Old Open",
            short_name="Old",
            season="2025/2026",
        )
        trainee_open = create_activity_tournament(
            3,
            name="Trainee Open",
            short_name="Trainee",
            season="2026/2027",
        )
        current_season, west_region = attach_activity_catalog(
            sda_open,
            season_slug="sdl-2026-2027",
            region_name="Západ",
            region_slug="zapad",
        )
        attach_activity_catalog(
            old_open,
            season_slug="sdl-2025-2026",
            region_name="Stred",
            region_slug="stred",
        )
        attach_activity_catalog(
            trainee_open,
            season_slug="sdl-2026-2027",
            region_name="FSDL",
            region_slug="fsdl",
        )
        JudgeActivityStat.objects.create(
            activity_tournament=sda_open,
            judge_profile=judge,
            chair_count=3,
            panellist_count=4,
            trainee_count=2,
            total_count=7,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=old_open,
            judge_profile=judge,
            chair_count=0,
            panellist_count=2,
            trainee_count=0,
            total_count=2,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=trainee_open,
            judge_profile=judge,
            chair_count=0,
            panellist_count=0,
            trainee_count=5,
            total_count=0,
        )

        response = self.client.get(reverse("judge_activity_detail", args=[judge.public_id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "SDA Open")
        self.assertContains(response, "Old Open")
        self.assertContains(response, "Trainee Open")
        self.assertEqual(response.context["activity_totals"]["accredited_count"], 9)
        self.assertEqual(response.context["activity_totals"]["total_count"], 16)
        self.assertEqual(response.context["activity_totals"]["trainee_count"], 7)

        response = self.client.get(
            reverse("judge_activity_detail", args=[judge.public_id]) + "?q=SDA"
        )
        self.assertContains(response, "SDA Open")
        self.assertNotContains(response, "Old Open")
        self.assertEqual(response.context["activity_totals"]["accredited_count"], 7)
        self.assertEqual(response.context["activity_totals"]["total_count"], 9)

        response = self.client.get(
            reverse("judge_activity_detail", args=[judge.public_id]) + "?q=SZ252"
        )
        self.assertContains(response, "SZ252")
        self.assertContains(response, "SDA Open")
        self.assertNotContains(response, "Old Open")
        self.assertEqual(response.context["activity_totals"]["total_count"], 9)

        response = self.client.get(
            reverse("judge_activity_detail", args=[judge.public_id])
            + f"?league=sdl&season={current_season.slug}"
        )
        filter_catalog = response.context["activity_filter_catalog"]
        self.assertIn(
            {"id": current_season.slug, "label": current_season.name, "leagueId": "sdl"},
            filter_catalog["seasons"],
        )
        self.assertIn(
            {
                "id": west_region.slug,
                "label": west_region.name,
                "seasonId": current_season.slug,
                "leagueId": "sdl",
            },
            filter_catalog["regions"],
        )
        self.assertIn(
            {
                "id": str(sda_open.pk),
                "label": sda_open.tournament_short_name,
                "seasonId": current_season.slug,
                "leagueId": "sdl",
                "regionId": west_region.slug,
            },
            filter_catalog["tournaments"],
        )
        self.assertContains(response, "SDA Open")
        self.assertContains(response, "Trainee Open")
        self.assertNotContains(response, "Old Open")
        self.assertEqual(response.context["activity_totals"]["accredited_count"], 7)
        self.assertEqual(response.context["activity_totals"]["total_count"], 14)
        self.assertEqual(response.context["activity_totals"]["trainee_count"], 7)
        self.assertEqual(
            [tournament.pk for tournament in response.context["activity_tournaments"]],
            [sda_open.pk, trainee_open.pk],
        )

        response = self.client.get(
            reverse("judge_activity_detail", args=[judge.public_id])
            + f"?league=sdl&season={current_season.slug}&region={west_region.slug}"
        )
        self.assertContains(response, "SDA Open")
        self.assertNotContains(response, "Trainee Open")
        self.assertEqual(response.context["activity_totals"]["total_count"], 9)

        response = self.client.get(
            reverse("judge_activity_detail", args=[judge.public_id])
            + f"?league=sdl&season={current_season.slug}&tournament={sda_open.pk}"
        )
        self.assertContains(response, "SDA Open")
        self.assertNotContains(response, "Trainee Open")
        self.assertNotContains(response, "Old Open")
        self.assertEqual(response.context["activity_totals"]["total_count"], 9)
        self.assertEqual(response.context["activity_totals"]["trainee_count"], 2)

        response = self.client.get(
            reverse("judge_activity_detail", args=[judge.public_id])
            + f"?tournament={old_open.pk}"
        )
        self.assertEqual(response.context["activity_tournament"], "")
        self.assertEqual(response.context["activity_totals"]["total_count"], 16)

        response = self.client.get(
            reverse("judge_activity_detail", args=[judge.public_id]) + "?role=trainee"
        )
        self.assertContains(response, "SDA Open")
        self.assertContains(response, "Trainee Open")
        self.assertNotContains(response, "Old Open")
        self.assertEqual(response.context["activity_totals"]["total_count"], 14)

    def login_judge_list_viewer(self, *extra):
        user = get_user_model().objects.create_user("list-viewer", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile", *extra)
        self.client.login(username="list-viewer", password="secret")
        return user

    def test_judge_list_shows_views_columns_and_paging(self):
        self.login_judge_list_viewer("decide_accreditationproposal")
        response = self.client.get(reverse("judge_list"))
        self.assertContains(response, '<body class="ui"')
        for text in ["Všetci", "Na návrh zvýšenia", "Posudky vypršia do 60 dní",
                     "Neaktívni", "Na riešenie", "Najbližšie vypršanie", "Debaty v sezóne",
                     "Posledný turnaj", "Pozitívne", "Negatívne", "Podiel pozitívnych"]:
            self.assertContains(response, text)
        self.assertNotContains(response, "Bez posudku")
        self.assertNotContains(response, "Spätné väzby")
        self.assertEqual(response.context["page_obj"].paginator.per_page, 50)

    def test_judge_list_state_is_coloured_text_without_dot(self):
        self.login_judge_list_viewer("decide_accreditationproposal")
        self.make_pending("Čakajúca Rozhodkyňa")
        response = self.client.get(reverse("judge_list"))
        self.assertContains(response, '<span class="state state--wait">Čaká na rozhodnutie</span>', html=True)
        self.assertNotContains(response, 'class="dot')

    def test_judge_list_suspended_and_inactive_states(self):
        self.login_judge_list_viewer()
        JudgeProfile.objects.create(
            name="Pozastavená Rozhodkyňa",
            accreditation_status=JudgeProfile.ACCREDITATION_SUSPENDED,
        )
        JudgeProfile.objects.create(name="Neaktívny Rozhodca", active=False)
        response = self.client.get(reverse("judge_list"))
        self.assertContains(response, '<span class="state state--bad">Pozastavená</span>', html=True)
        response = self.client.get(reverse("judge_list"), {"view": "inactive"})
        self.assertContains(response, "Neaktívny Rozhodca")
        self.assertNotContains(response, '<span class="state state--muted">Neaktívny</span>', html=True)

    def test_judge_list_leaves_missing_posudky_blank(self):
        self.login_judge_list_viewer()
        JudgeProfile.objects.create(name="Nový Rozhodca", accreditation_level=1)
        response = self.client.get(reverse("judge_list"))
        self.assertContains(response, "Nový Rozhodca")
        self.assertNotContains(response, "Chýbajú")
        self.assertNotContains(response, "Chýba ")

    def test_junk_parameters_fall_back(self):
        self.login_judge_list_viewer()
        response = self.client.get(reverse("judge_list"), {
            "view": "xyz", "sort": "bad", "dir": "up", "page": "999",
            "season": "1900/1901", "liga": "nope", "level": "9",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["view"], "all")
        self.assertEqual(response.context["sort"], "name")
        self.assertEqual(response.context["level"], "")

    def test_decider_views_hidden_without_permission(self):
        self.login_judge_list_viewer()
        response = self.client.get(reverse("judge_list"), {"view": "pending"})
        self.assertEqual(response.context["view"], "all")
        self.assertNotContains(response, "Čakajú na rozhodnutie")
        self.assertNotContains(response, "Otvorené kontroly")
        self.assertNotContains(response, "Na návrh zvýšenia")

    def make_pending(self, name, proposer=None):
        judge = JudgeProfile.objects.create(name=name)
        return AccreditationProposal.objects.create(
            judge_profile=judge, target_level=1, proposed_by=proposer
        )

    def make_open_review(self, name):
        judge = JudgeProfile.objects.create(name=name)
        return AccreditationReviewCase.objects.create(
            judge_profile=judge,
            kind=AccreditationReviewCase.KIND_REJECTED_INCREASE,
            target_level=1,
        )

    def test_old_accreditation_lists_redirect_into_judge_list(self):
        self.login_judge_list_viewer("decide_accreditationproposal")
        for name, view in [("accreditation_proposal_list", "pending"),
                           ("accreditation_candidate_list", "propose")]:
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertRedirects(
                    response, reverse("judge_list") + f"?view={view}",
                    fetch_redirect_response=False,
                )

    def test_old_accreditation_redirects_still_need_permission(self):
        self.login_judge_list_viewer()
        for name in ["accreditation_proposal_list", "accreditation_candidate_list"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403)

    def test_pending_view_links_to_proposal_and_adds_columns(self):
        proposer = get_user_model().objects.create_user("proposer", first_name="Pavol")
        proposal = self.make_pending("Pending Pat", proposer)
        self.make_pending("Pending Nobody")
        self.login_judge_list_viewer("decide_accreditationproposal")
        response = self.client.get(reverse("judge_list"), {"view": "pending"})
        self.assertContains(response, f'href="{reverse("accreditation_proposal_detail", args=[proposal.id])}"')
        self.assertContains(response, "Návrh od")
        self.assertContains(response, "Dátum návrhu")
        self.assertContains(response, "Pavol")
        self.assertNotContains(response, "Otvorená")
        other = self.client.get(reverse("judge_list"), {"view": "all"})
        self.assertNotContains(other, "Návrh od")
        self.assertNotContains(other, "Dátum návrhu")

    def test_review_view_links_to_review_and_adds_column(self):
        review = self.make_open_review("Review Rita")
        self.login_judge_list_viewer("decide_accreditationproposal")
        response = self.client.get(reverse("judge_list"), {"view": "review"})
        self.assertContains(response, f'href="{reverse("accreditation_review_detail", args=[review.id])}"')
        self.assertContains(response, "Otvorená")
        self.assertContains(response, f'{reverse("accreditation_review_list")}?status=decided')
        self.assertContains(response, "Všetky kontroly")
        self.assertNotContains(response, "Návrh od")
        other = self.client.get(reverse("judge_list"), {"view": "all"})
        self.assertNotContains(other, "Všetky kontroly")

    def test_decider_views_query_count_does_not_grow_with_judges(self):
        self.login_judge_list_viewer("decide_accreditationproposal")

        def count(view):
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(reverse("judge_list"), {"view": view})
            return len(ctx)

        self.make_pending("P0")
        self.make_open_review("R0")
        count("pending")  # warm the first-request session and permission queries
        before = {view: count(view) for view in ("pending", "review")}
        for i in range(1, 6):
            self.make_pending(f"P{i}")
            self.make_open_review(f"R{i}")
        self.assertEqual({view: count(view) for view in ("pending", "review")}, before)

    def test_detail_back_links_go_to_judge_list(self):
        proposal = self.make_pending("Back Bob")
        review = self.make_open_review("Back Beth")
        self.login_judge_list_viewer("decide_accreditationproposal")
        response = self.client.get(reverse("accreditation_proposal_detail", args=[proposal.id]))
        self.assertContains(response, f'href="{reverse("judge_list")}?view=pending"')
        self.assertContains(response, "Späť na rozhodcov")
        response = self.client.get(reverse("accreditation_review_detail", args=[review.id]))
        self.assertContains(response, f'href="{reverse("judge_list")}?view=review"')
        self.assertContains(response, "Späť na rozhodcov")

    def test_ranking_tab_in_aktivita_only_for_deciders(self):
        user = self.login_judge_list_viewer()
        ranking = reverse("accreditation_assessor_ranking")
        self.assertNotContains(self.client.get(reverse("debate_activity_list")), ranking)
        self.grant_registry_permissions(user, "decide_accreditationproposal")
        response = self.client.get(reverse("debate_activity_list"))
        self.assertContains(response, f'href="{ranking}"')
        page = self.client.get(ranking)
        self.assertContains(page, "Rebríček")
        self.assertContains(page, f'href="{ranking}" aria-current="page"')
        self.assertContains(page, f'href="{reverse("debate_activity_list")}?view=tournaments"')

    def test_accreditation_is_not_in_the_menu(self):
        self.login_judge_list_viewer("decide_accreditationproposal")
        response = self.client.get(reverse("judge_list"))
        self.assertNotContains(response, 'href="/accreditation/"')

    def test_failed_imports_notice_for_import_viewers(self):
        ImportEvent.objects.create(
            idempotency_key="failed-one", status=ImportEvent.STATUS_FAILED, payload_hash="x"
        )
        user = self.login_judge_list_viewer()
        self.assertNotContains(self.client.get(reverse("judge_list")), "Neúspešné importy")
        self.grant_registry_permissions(user, "view_importevent")
        response = self.client.get(reverse("judge_list"))
        self.assertContains(response, "Neúspešné importy")
        self.assertContains(response, f'{reverse("import_log_list")}?status=failed')

    def test_judge_list_views_filter_and_sort(self):
        self.login_judge_list_viewer()
        beata = JudgeProfile.objects.create(name="Beata", accreditation_level=3)
        JudgeProfile.objects.create(name="Cyril", accreditation_level=2)
        JudgeProfile.objects.create(name="Zuzana", accreditation_level=1, active=False)

        def names(**params):
            response = self.client.get(reverse("judge_list"), params)
            return [judge.name for judge in response.context["page_obj"]]

        self.assertNotIn("Zuzana", names())
        self.assertEqual(names(view="inactive"), ["Zuzana"])
        self.assertEqual(names(sort="name", dir="desc")[:2], ["Cyril", "Beata"])
        self.assertEqual(names(sort="level")[:2], ["Beata", "Cyril"])
        response = self.client.get(reverse("judge_list"), {"sort": "level", "view": "all"})
        self.assertEqual(response.context["columns"][1]["url"], "?sort=level&view=all&dir=asc")
        self.assertEqual(names(level="2"), ["Cyril"])
        self.assertEqual(names(q="Beat"), ["Beata"])
        expiry = timezone.now() + timedelta(days=30)
        Feedback.objects.create(
            source_system="manual", source_feedback_id="exp-1", idempotency_key="manual:exp:1",
            judge_profile=beata, tournament=Tournament.objects.get(),
            source_type=Feedback.SOURCE_ADJUDICATOR, adjudicator_assessment="positive",
            assessment_expires_at=expiry, assessment_cycle=get_or_create_current_cycle(beata),
            assessment_counts_toward_accreditation=True, raw_payload_hash="exp-1",
        )
        for direction in ["asc", "desc"]:
            # Judges without an expiry sort last in both directions.
            self.assertEqual(names(sort="expiry", dir=direction)[0], "Beata")
        self.assertEqual(names(view="expiring"), ["Beata"])

    def test_ratio_cell_and_sort(self):
        self.login_judge_list_viewer()
        assessor = JudgeProfile.objects.create(name="Posudzovateľ", accreditation_level=3)
        tournament = Tournament.objects.first() or Tournament.objects.create(
            source_system="tabbycat", tabbycat_id=77, slug="rt", name="RT"
        )

        def judge(name, pos, neg):
            j = JudgeProfile.objects.create(name=name, accreditation_level=1)
            for i in range(pos + neg):
                Feedback.objects.create(
                    source_system="manual", source_feedback_id=f"r-{name}-{i}",
                    idempotency_key=f"manual:r:{name}:{i}", judge_profile=j,
                    source_judge_profile=assessor, tournament=tournament,
                    source_type=Feedback.SOURCE_ADJUDICATOR,
                    adjudicator_assessment="positive" if i < pos else "negative",
                    assessment_expires_at=timezone.now() + timedelta(days=100),
                    assessment_cycle=get_or_create_current_cycle(j),
                    assessment_counts_toward_accreditation=True,
                    raw_payload_hash=f"r-{name}-{i}",
                )

        judge("Zzz tri", 3, 1)
        judge("Aaa nízky", 1, 2)
        judge("Mmm nič", 0, 0)
        response = self.client.get(reverse("judge_list"), {"sort": "ratio", "dir": "asc"})
        names = [j.name for j in response.context["page_obj"] if j.name.startswith(("Zzz", "Aaa", "Mmm"))]
        self.assertEqual(names, ["Aaa nízky", "Zzz tri", "Mmm nič"])
        response = self.client.get(reverse("judge_list"), {"sort": "ratio", "dir": "desc"})
        names = [j.name for j in response.context["page_obj"] if j.name.startswith(("Zzz", "Aaa", "Mmm"))]
        self.assertEqual(names, ["Zzz tri", "Aaa nízky", "Mmm nič"])
        self.assertContains(response, "75 %")
        self.assertContains(response, "33 %")
        self.assertContains(response, 'class="num count-neg">33 %')
        self.assertContains(response, "Neutrálne: 0")

    def test_no_posudok_view_falls_back_to_all(self):
        self.login_judge_list_viewer()
        response = self.client.get(reverse("judge_list"), {"view": "no_posudok"})
        self.assertEqual(response.context["view"], "all")

    def test_season_and_liga_params_are_ignored_and_not_offered(self):
        self.login_judge_list_viewer()
        judge = JudgeProfile.objects.create(name="Activity Join Judge")
        idle = JudgeProfile.objects.create(name="Idle Judge")
        this_season = season_name_for_date(timezone.localdate())
        start = int(this_season.split("/")[0])
        last_season = f"{start - 1}/{start}"
        current = create_activity_tournament(21, name="Current Open", season=this_season)
        old = create_activity_tournament(22, name="Old Open", season=last_season, league="ZDL")
        JudgeActivityStat.objects.create(activity_tournament=current, judge_profile=judge, total_count=5)
        JudgeActivityStat.objects.create(activity_tournament=old, judge_profile=judge, total_count=3)

        response = self.client.get(reverse("judge_list"), {"season": last_season, "liga": "ZDL"})
        rows = {j.name: j for j in response.context["page_obj"]}
        self.assertEqual(rows["Activity Join Judge"].season_debates, 5)
        self.assertIn(idle.name, rows)
        self.assertContains(response, "Spolu: 3")  # with the setUp judge
        self.assertNotContains(response, 'name="season"')
        self.assertNotContains(response, 'name="liga"')

    def test_judge_landing_page_does_not_render_feedback_records(self):
        user = get_user_model().objects.create_user("landing-viewer", password="secret")
        permissions = Permission.objects.filter(
            content_type__app_label="registry",
            codename="view_judgeprofile",
        )
        user.user_permissions.set(permissions)
        self.client.login(username="landing-viewer", password="secret")

        response = self.client.get(
            reverse("judge_detail", args=[self.feedback.judge_profile.public_id])
        )

        content = response.content.decode()
        self.assertContains(response, "Stav akreditácie")
        self.assertLess(content.index("Stav akreditácie"), content.index('id="sekcia-'))
        self.assertNotIn(" open>", content[content.index('id="sekcia-'):].split("</summary>")[0])
        self.assertNotContains(response, "data-section-url")

    def test_judge_profile_sections_show_ignored_imported_feedback_by_default(self):
        user = get_user_model().objects.create_user("ignored-viewer", password="secret")
        permissions = Permission.objects.filter(
            content_type__app_label="registry",
            codename="view_judgeprofile",
        )
        user.user_permissions.set(permissions)
        self.client.login(username="ignored-viewer", password="secret")
        Feedback.objects.create(
            source_system="tabbycat-sda",
            source_feedback_id="ignored-team",
            idempotency_key="tabbycat-sda:feedback:ignored-team:v1",
            judge_profile=self.feedback.judge_profile,
            tournament=Tournament.objects.get(),
            source_type=Feedback.SOURCE_TEAM,
            source_display_name="Ignorovaný tím",
            ignored=True,
            confirmed=True,
            confirmed_at=timezone.now(),
            raw_payload_hash="ignored-hash",
        )

        response = self.client.get(
            reverse("judge_detail", args=[self.feedback.judge_profile.public_id])
            + "?section=team"
        )

        self.assertContains(response, "Ignorovaný tím")
        self.assertContains(response, "Ignorované")

    def test_judge_assessment_section_groups_by_target_and_hides_internal_answer_keys(self):
        user = get_user_model().objects.create_user("assessment-viewer", password="secret")
        permissions = Permission.objects.filter(
            content_type__app_label="registry",
            codename="view_judgeprofile",
        )
        user.user_permissions.set(permissions)
        self.client.login(username="assessment-viewer", password="secret")
        judge = self.feedback.judge_profile
        assessor = JudgeProfile.objects.create(name="Peter Kováč", accreditation_level=2)
        feedback = Feedback.objects.create(
            source_system="manual",
            source_feedback_id="manual-assessment-ui",
            idempotency_key="manual:assessment-ui",
            judge_profile=judge,
            source_judge_profile=assessor,
            tournament=Tournament.objects.get(),
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE,
            assessment_cycle=judge.accreditation_cycles.filter(ended_at__isnull=True).first(),
            assessment_target_level=1,
            assessment_expires_at=timezone.now() + timedelta(days=365),
            assessment_counts_toward_accreditation=True,
            confirmed=True,
            confirmed_at=timezone.now(),
            raw_payload_hash="assessment-ui-hash",
        )
        FeedbackAnswer.objects.create(
            feedback=feedback,
            question_reference="assessment",
            question_text="Aký je výsledok posudku?",
            answer_type="choice",
            normalized_value="Pozitívny",
        )
        FeedbackAnswer.objects.create(
            feedback=feedback,
            question_reference="assessment_comment",
            question_text="Odôvodnenie posudku",
            answer_type="text",
            normalized_value="Jasné a vecné rozhodnutie.",
        )

        response = self.client.get(
            reverse("judge_detail", args=[judge.public_id]) + "?section=received-current"
        )

        self.assertContains(response, "Na 1. stupeň akreditácie")
        self.assertContains(response, "Odôvodnenie")
        self.assertContains(response, "Jasné a vecné rozhodnutie.")
        self.assertNotContains(response, "assessment_comment")
        self.assertNotContains(response, "Profil pre posudzovanie pri importe")

    def test_profile_management_sections_require_viewer_permissions(self):
        user = get_user_model().objects.create_user("profile-viewer", password="secret")
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="profile-viewer", password="secret")

        sections = ["complaints", "history", "statistics"]
        for section in sections:
            with self.subTest(section=section):
                response = self.client.get(
                    reverse("judge_detail", args=[self.feedback.judge_profile.public_id])
                    + f"?section={section}"
                )
                self.assertEqual(response.status_code, 200)

        response = self.client.get(
            reverse("judge_detail", args=[self.feedback.judge_profile.public_id])
        )
        self.assertNotContains(response, "Navrhnúť zvýšenie")
        self.assertNotContains(response, "Pozastaviť akreditáciu")
        self.assertNotContains(response, "Pridať sťažnosť")
        self.assertNotContains(response, "Upraviť profil")
        self.assertNotContains(response, "Deaktivovať profil")

    def test_manage_user_can_activate_and_deactivate_profile_from_profile_menu(self):
        user = get_user_model().objects.create_user("profile-activity-admin", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="profile-activity-admin", password="secret")
        judge = self.feedback.judge_profile

        response = self.client.get(reverse("judge_detail", args=[judge.public_id]))
        self.assertContains(response, "Upraviť profil")
        self.assertContains(response, "Deaktivovať profil")

        response = self.client.post(reverse("judge_toggle_profile_activity", args=[judge.public_id]))
        self.assertEqual(response.status_code, 302)
        judge.refresh_from_db()
        self.assertFalse(judge.active)
        self.assertTrue(
            AccreditationEvent.objects.filter(
                judge_profile=judge,
                action=AccreditationEvent.ACTION_NOTE,
                note="Profil bol manuálne deaktivovaný.",
                created_by=user,
            ).exists()
        )

        response = self.client.get(reverse("judge_detail", args=[judge.public_id]))
        self.assertContains(response, "Aktivovať profil")

        response = self.client.post(reverse("judge_toggle_profile_activity", args=[judge.public_id]))
        self.assertEqual(response.status_code, 302)
        judge.refresh_from_db()
        self.assertTrue(judge.active)
        self.assertIsNotNone(judge.activity_baseline_at)
        self.assertTrue(
            AccreditationEvent.objects.filter(
                judge_profile=judge,
                action=AccreditationEvent.ACTION_NOTE,
                note="Profil bol manuálne aktivovaný.",
                created_by=user,
            ).exists()
        )

    def test_manage_user_can_edit_judge_profile(self):
        user = get_user_model().objects.create_user("profile-edit-admin", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="manage_accreditation",
        )
        user.user_permissions.add(permission)
        self.client.login(username="profile-edit-admin", password="secret")
        judge = self.feedback.judge_profile
        judge.active = False
        judge.save(update_fields=["active", "updated_at"])

        response = self.client.get(reverse("judge_profile_edit", args=[judge.public_id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Upraviť profil")

        response = self.client.post(
            reverse("judge_profile_edit", args=[judge.public_id]),
            {
                "name": "Anna Nová",
                "primary_email": "anna.new@example.com",
                "additional_emails_text": "anna.alt@example.com\nanna.other@example.com",
                "external_id": judge.external_id or "",
                "active": "on",
                "accreditation_status": JudgeProfile.ACCREDITATION_SUSPENDED,
                "notes": "Interná poznámka.",
            },
        )

        self.assertEqual(response.status_code, 302)
        judge.refresh_from_db()
        self.assertEqual(judge.name, "Anna Nová")
        self.assertEqual(judge.primary_email, "anna.new@example.com")
        self.assertEqual(
            judge.additional_emails,
            ["anna.alt@example.com", "anna.other@example.com"],
        )
        self.assertTrue(judge.active)
        self.assertIsNotNone(judge.activity_baseline_at)
        # Without the decide permission the status field is not offered and
        # a posted value is ignored (suspension goes through a review case).
        self.assertEqual(judge.accreditation_status, JudgeProfile.ACCREDITATION_ACTIVE)
        self.assertEqual(judge.notes, "Interná poznámka.")
        self.assertTrue(
            AccreditationEvent.objects.filter(
                judge_profile=judge,
                action=AccreditationEvent.ACTION_NOTE,
                note="Profil bol manuálne upravený.",
                created_by=user,
            ).exists()
        )

    def test_profile_edit_requires_manage_permission(self):
        get_user_model().objects.create_user("profile-edit-viewer", password="secret")
        self.client.login(username="profile-edit-viewer", password="secret")

        response = self.client.get(
            reverse("judge_profile_edit", args=[self.feedback.judge_profile.public_id])
        )

        self.assertEqual(response.status_code, 403)

    def login_profile_creator(self):
        user = get_user_model().objects.create_user("profile-creator", password="secret")
        self.grant_registry_permissions(user, "add_judgeprofile", "view_judgeprofile")
        self.client.login(username="profile-creator", password="secret")
        return user

    def test_add_user_can_create_judge_profile(self):
        user = self.login_profile_creator()

        response = self.client.get(reverse("judge_profile_create"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nový profil")
        # The starting level is a committee decision; creators without the
        # decide permission do not get the field and a posted value is ignored.
        self.assertNotContains(response, "Stupeň akreditácie")

        response = self.client.post(
            reverse("judge_profile_create"),
            {
                "name": "Jozef Nový",
                "primary_email": "jozef.novy@example.com",
                "additional_emails_text": "jozef.alt@example.com",
                "external_id": "",
                "active": "on",
                "accreditation_level": 2,
                "accreditation_status": JudgeProfile.ACCREDITATION_ACTIVE,
                "notes": "Pridaný ručne.",
            },
        )

        self.assertEqual(response.status_code, 302)
        judge = JudgeProfile.objects.get(primary_email="jozef.novy@example.com")
        self.assertRedirects(
            response, reverse("judge_detail", args=[judge.public_id])
        )
        self.assertEqual(judge.name, "Jozef Nový")
        self.assertEqual(judge.additional_emails, ["jozef.alt@example.com"])
        self.assertEqual(judge.accreditation_level, 0)
        self.assertIsNone(judge.external_id)
        self.assertTrue(judge.active)
        self.assertIsNotNone(judge.activity_baseline_at)
        self.assertTrue(
            AccreditationEvent.objects.filter(
                judge_profile=judge,
                action=AccreditationEvent.ACTION_NOTE,
                note="Profil bol manuálne vytvorený.",
                created_by=user,
            ).exists()
        )
        cycle = AccreditationCycle.objects.get(
            judge_profile=judge, ended_at__isnull=True
        )
        self.assertEqual(cycle.start_level, 0)
        self.assertEqual(cycle.target_level, 1)

    def test_profile_create_rejects_duplicate_primary_email(self):
        self.login_profile_creator()
        existing = self.feedback.judge_profile
        existing.primary_email = "duplicate@example.com"
        existing.save(update_fields=["primary_email", "updated_at"])
        profile_count = JudgeProfile.objects.count()

        response = self.client.post(
            reverse("judge_profile_create"),
            {
                "name": "Iné Meno",
                "primary_email": "Duplicate@Example.com",
                "additional_emails_text": "",
                "external_id": "",
                "active": "on",
                "accreditation_level": 0,
                "accreditation_status": JudgeProfile.ACCREDITATION_ACTIVE,
                "notes": "",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(JudgeProfile.objects.count(), profile_count)
        self.assertContains(response, "už existuje")
        self.assertContains(
            response, reverse("judge_detail", args=[existing.public_id])
        )

    def test_profile_create_rejects_email_matching_additional_email(self):
        self.login_profile_creator()
        existing = self.feedback.judge_profile
        existing.additional_emails = ["alias@example.com"]
        existing.save(update_fields=["additional_emails", "updated_at"])
        profile_count = JudgeProfile.objects.count()

        response = self.client.post(
            reverse("judge_profile_create"),
            {
                "name": "Iné Meno",
                "primary_email": "brand.new@example.com",
                "additional_emails_text": "alias@example.com",
                "external_id": "",
                "active": "on",
                "accreditation_level": 0,
                "accreditation_status": JudgeProfile.ACCREDITATION_ACTIVE,
                "notes": "",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(JudgeProfile.objects.count(), profile_count)
        self.assertContains(response, "už existuje")

    def test_profile_create_requires_add_permission(self):
        user = get_user_model().objects.create_user(
            "profile-create-viewer", password="secret"
        )
        self.grant_registry_permissions(user, "view_judgeprofile")
        self.client.login(username="profile-create-viewer", password="secret")

        response = self.client.get(reverse("judge_profile_create"))
        self.assertEqual(response.status_code, 403)

        response = self.client.get(reverse("judge_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse("judge_profile_create"))

    def test_judge_list_shows_create_action_for_permitted_user(self):
        self.login_profile_creator()

        response = self.client.get(reverse("judge_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("judge_profile_create"))
        self.assertContains(response, "Nový profil")

    def test_authenticated_user_without_manage_permission_cannot_create_accreditation_proposal(self):
        user = get_user_model().objects.create_user("proposer", password="secret")
        self.client.login(username="proposer", password="secret")
        judge = self.feedback.judge_profile

        response = self.client.post(
            reverse("judge_propose_accreditation", args=[judge.public_id]),
            {"proposal_note": "Spĺňa podmienky na návrh."},
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(AccreditationProposal.objects.filter(judge_profile=judge).exists())

    def test_manage_user_can_create_accreditation_proposal(self):
        user = get_user_model().objects.create_user("proposal-manager", password="secret")
        self.grant_registry_permissions(user, "manage_accreditation")
        self.client.login(username="proposal-manager", password="secret")
        judge = self.feedback.judge_profile

        response = self.client.post(
            reverse("judge_propose_accreditation", args=[judge.public_id]),
            {"proposal_note": "Spĺňa podmienky na návrh."},
        )

        self.assertEqual(response.status_code, 302)
        proposal = AccreditationProposal.objects.get(judge_profile=judge)
        self.assertEqual(proposal.target_level, 1)
        self.assertEqual(proposal.status, AccreditationProposal.STATUS_PENDING)
        self.assertEqual(proposal.proposed_by, user)
        self.assertEqual(proposal.proposal_note, "Spĺňa podmienky na návrh.")

    def test_duplicate_pending_accreditation_proposal_is_not_created(self):
        user = get_user_model().objects.create_user("duplicate-proposer", password="secret")
        self.grant_registry_permissions(user, "manage_accreditation")
        self.client.login(username="duplicate-proposer", password="secret")
        judge = self.feedback.judge_profile
        url = reverse("judge_propose_accreditation", args=[judge.public_id])

        self.client.post(url, {"proposal_note": "Prvý návrh."})
        self.client.post(url, {"proposal_note": "Druhý návrh."})

        self.assertEqual(
            AccreditationProposal.objects.filter(
                judge_profile=judge,
                target_level=1,
                status=AccreditationProposal.STATUS_PENDING,
            ).count(),
            1,
        )

    def test_accreditation_decider_can_view_proposal_inbox_and_detail(self):
        proposer = get_user_model().objects.create_user("proposer-detail", password="secret")
        decider = get_user_model().objects.create_user("decider", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="decide_accreditationproposal",
        )
        decider.user_permissions.add(permission)
        proposal = AccreditationProposal.objects.create(
            judge_profile=self.feedback.judge_profile,
            target_level=1,
            proposed_by=proposer,
            proposal_note="Na rozhodnutie.",
        )
        self.client.login(username="decider", password="secret")

        response = self.client.get(
            reverse("accreditation_proposal_detail", args=[proposal.id])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Posudky na cieľový stupeň")
        self.assertContains(response, "Minimum na návrh")
        self.assertContains(response, "Odmietnuť návrh")

    def test_authenticated_user_without_decider_permission_cannot_see_review(self):
        get_user_model().objects.create_user("review-viewer", password="secret")
        self.client.login(username="review-viewer", password="secret")

        response = self.client.get(reverse("accreditation_review_list"))

        self.assertEqual(response.status_code, 403)

    def test_authenticated_user_without_decider_permission_cannot_see_candidates(self):
        get_user_model().objects.create_user("candidate-viewer", password="secret")
        self.client.login(username="candidate-viewer", password="secret")

        response = self.client.get(reverse("accreditation_candidate_list"))

        self.assertEqual(response.status_code, 403)

    def create_counting_assessment(self, judge, assessor, index, assessment="positive"):
        cycle = get_or_create_current_cycle(judge)
        created_at = timezone.now() - timedelta(days=1)
        return Feedback.objects.create(
            source_system="manual",
            source_feedback_id=f"candidate-{judge.id}-{index}",
            idempotency_key=f"manual:candidate:{judge.id}:{index}",
            judge_profile=judge,
            source_judge_profile=assessor,
            tournament=Tournament.objects.first(),
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=assessment,
            assessment_expires_at=timezone.now() + timedelta(days=364),
            assessment_cycle=cycle,
            assessment_target_level=judge.next_accreditation_level,
            assessor_accreditation_level=assessor.accreditation_level,
            assessment_counts_toward_accreditation=assessment != Feedback.ASSESSMENT_NEUTRAL,
            confirmed=True,
            confirmed_at=created_at,
            source_created_at=created_at,
            raw_payload_hash=f"candidate-hash-{judge.id}-{index}",
        )

    def test_rejecting_proposal_requires_comment_and_shows_rejection_on_profile(self):
        decider = get_user_model().objects.create_user("reject-decider", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="decide_accreditationproposal",
        )
        decider.user_permissions.add(permission)
        self.grant_registry_permissions(decider, "view_judgeprofile")
        proposal = AccreditationProposal.objects.create(
            judge_profile=self.feedback.judge_profile,
            target_level=1,
        )
        self.client.login(username="reject-decider", password="secret")

        response = self.client.post(
            reverse("accreditation_proposal_reject", args=[proposal.id]),
            {"decision_note": ""},
        )

        self.assertEqual(response.status_code, 302)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, AccreditationProposal.STATUS_PENDING)

        response = self.client.post(
            reverse("accreditation_proposal_reject", args=[proposal.id]),
            {"decision_note": "Chýba tretí pozitívny posudok."},
        )

        self.assertEqual(response.status_code, 302)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, AccreditationProposal.STATUS_REJECTED)
        self.assertEqual(proposal.decided_by, decider)
        self.assertEqual(proposal.decision_note, "Chýba tretí pozitívny posudok.")
        review_case = AccreditationReviewCase.objects.get(source_proposal=proposal)
        self.assertEqual(review_case.kind, AccreditationReviewCase.KIND_REJECTED_INCREASE)
        self.assertEqual(review_case.status, AccreditationReviewCase.STATUS_OPEN)
        self.assertEqual(review_case.target_level, proposal.target_level)

        response = self.client.get(
            reverse("judge_detail", args=[self.feedback.judge_profile.public_id])
            + "?section=history"
        )
        self.assertContains(response, "Chýba tretí pozitívny posudok.")

    def test_profile_suspend_opens_review_case_without_suspending_judge(self):
        user = get_user_model().objects.create_user("suspend-review", password="secret")
        permissions = Permission.objects.filter(
            content_type__app_label="registry",
            codename__in=["manage_accreditation", "decide_accreditationproposal"],
        )
        user.user_permissions.set(permissions)
        self.client.login(username="suspend-review", password="secret")
        judge = self.feedback.judge_profile

        response = self.client.post(
            reverse("judge_suspend_accreditation", args=[judge.public_id]),
            {"note": "Treba posúdiť po sťažnostiach."},
        )

        self.assertEqual(response.status_code, 302)
        judge.refresh_from_db()
        self.assertEqual(judge.accreditation_status, JudgeProfile.ACCREDITATION_ACTIVE)
        review_case = AccreditationReviewCase.objects.get(judge_profile=judge)
        self.assertEqual(review_case.kind, AccreditationReviewCase.KIND_SUSPENSION_REVIEW)
        self.assertEqual(review_case.status, AccreditationReviewCase.STATUS_OPEN)
        self.assertEqual(response["Location"], reverse("accreditation_review_detail", args=[review_case.id]))

    def test_complaint_threshold_opens_single_suspension_review_case(self):
        user = get_user_model().objects.create_user("complaint-review", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="add_complaint",
        )
        user.user_permissions.add(permission)
        self.client.login(username="complaint-review", password="secret")
        judge = self.feedback.judge_profile
        url = reverse("judge_add_complaint", args=[judge.public_id])
        today = timezone.now().date()

        self.client.post(
            url,
            {
                "club": "Klub A",
                "complaint_date": today.isoformat(),
                "description": "Prvá sťažnosť",
                "status": "open",
            },
        )
        self.client.post(
            url,
            {
                "club": "Klub B",
                "complaint_date": today.isoformat(),
                "description": "Druhá sťažnosť",
                "status": "open",
            },
        )
        self.client.post(
            url,
            {
                "club": "Klub C",
                "complaint_date": today.isoformat(),
                "description": "Tretia sťažnosť",
                "status": "open",
            },
        )

        self.assertEqual(
            AccreditationReviewCase.objects.filter(
                judge_profile=judge,
                kind=AccreditationReviewCase.KIND_SUSPENSION_REVIEW,
                status=AccreditationReviewCase.STATUS_OPEN,
            ).count(),
            1,
        )

    def test_review_detail_counts_only_new_non_ignored_assessments(self):
        decider = get_user_model().objects.create_user("review-counts", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="decide_accreditationproposal",
        )
        decider.user_permissions.add(permission)
        self.client.login(username="review-counts", password="secret")
        judge = self.feedback.judge_profile
        assessor = JudgeProfile.objects.create(name="Review Assessor")
        tournament = Tournament.objects.get()
        opened_at = timezone.now()
        review_case = AccreditationReviewCase.objects.create(
            judge_profile=judge,
            kind=AccreditationReviewCase.KIND_REJECTED_INCREASE,
            target_level=1,
            opened_at=opened_at,
        )
        for index, (created_at, ignored) in enumerate(
            [
                (opened_at - timedelta(days=1), False),
                (opened_at + timedelta(minutes=1), False),
                (opened_at + timedelta(minutes=2), True),
            ],
            start=1,
        ):
            Feedback.objects.create(
                source_system="manual",
                source_feedback_id=f"review-count-{index}",
                idempotency_key=f"manual:review-count:{index}",
                judge_profile=judge,
                source_judge_profile=assessor,
                tournament=tournament,
                source_type=Feedback.SOURCE_ADJUDICATOR,
                adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE,
                assessment_target_level=1,
                source_created_at=created_at,
                ignored=ignored,
                confirmed=True,
                confirmed_at=created_at,
                raw_payload_hash=f"review-count-hash-{index}",
            )

        response = self.client.get(reverse("accreditation_review_detail", args=[review_case.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Dva nové posudky")
        self.assertContains(response, "Komisia môže rozhodnúť aj skôr")
        self.assertContains(response, "Ignorované")

    def test_review_reject_requires_comment(self):
        decider = get_user_model().objects.create_user("review-reject", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="decide_accreditationproposal",
        )
        decider.user_permissions.add(permission)
        self.client.login(username="review-reject", password="secret")
        review_case = AccreditationReviewCase.objects.create(
            judge_profile=self.feedback.judge_profile,
            kind=AccreditationReviewCase.KIND_REJECTED_INCREASE,
            target_level=1,
        )

        self.client.post(
            reverse("accreditation_review_reject_increase", args=[review_case.id]),
            {"decision_note": ""},
        )
        review_case.refresh_from_db()
        self.assertEqual(review_case.status, AccreditationReviewCase.STATUS_OPEN)

        self.client.post(
            reverse("accreditation_review_reject_increase", args=[review_case.id]),
            {"decision_note": "Stále chýbajú nové posudky."},
        )

        review_case.refresh_from_db()
        self.assertEqual(review_case.status, AccreditationReviewCase.STATUS_INCREASE_REJECTED)
        self.assertEqual(review_case.decision_note, "Stále chýbajú nové posudky.")

    def test_review_approve_increase_and_suspend_actions_close_case(self):
        decider = get_user_model().objects.create_user("review-actions", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="decide_accreditationproposal",
        )
        decider.user_permissions.add(permission)
        self.client.login(username="review-actions", password="secret")
        increase_case = AccreditationReviewCase.objects.create(
            judge_profile=self.feedback.judge_profile,
            kind=AccreditationReviewCase.KIND_REJECTED_INCREASE,
            target_level=1,
        )

        self.client.post(
            reverse("accreditation_review_approve_increase", args=[increase_case.id]),
            {"decision_note": "Schválené po review."},
        )
        increase_case.refresh_from_db()
        self.feedback.judge_profile.refresh_from_db()
        self.assertEqual(increase_case.status, AccreditationReviewCase.STATUS_INCREASE_APPROVED)
        self.assertEqual(self.feedback.judge_profile.accreditation_level, 1)
        self.assertTrue(
            self.feedback.judge_profile.historical_accreditation_milestones.filter(
                level=1,
                source_system=JudgeAccreditationMilestone.SOURCE_LIVE,
            ).exists()
        )

        suspend_case = AccreditationReviewCase.objects.create(
            judge_profile=self.feedback.judge_profile,
            kind=AccreditationReviewCase.KIND_SUSPENSION_REVIEW,
            target_level=1,
        )
        self.client.post(
            reverse("accreditation_review_suspend", args=[suspend_case.id]),
            {"decision_note": "Pozastavené po review."},
        )

        suspend_case.refresh_from_db()
        self.feedback.judge_profile.refresh_from_db()
        self.assertEqual(suspend_case.status, AccreditationReviewCase.STATUS_SUSPENDED)
        self.assertEqual(
            self.feedback.judge_profile.accreditation_status,
            JudgeProfile.ACCREDITATION_SUSPENDED,
        )

    def test_review_cancel_closes_suspension_case_without_status_change(self):
        decider = get_user_model().objects.create_user("review-cancel", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="decide_accreditationproposal",
        )
        decider.user_permissions.add(permission)
        self.client.login(username="review-cancel", password="secret")
        judge = self.feedback.judge_profile
        review_case = AccreditationReviewCase.objects.create(
            judge_profile=judge,
            kind=AccreditationReviewCase.KIND_SUSPENSION_REVIEW,
            target_level=judge.accreditation_level,
        )

        self.client.post(
            reverse("accreditation_review_cancel", args=[review_case.id]),
            {"decision_note": "Nie je dôvod pokračovať."},
        )

        review_case.refresh_from_db()
        judge.refresh_from_db()
        self.assertEqual(review_case.status, AccreditationReviewCase.STATUS_CANCELLED)
        self.assertEqual(judge.accreditation_status, JudgeProfile.ACCREDITATION_ACTIVE)

    def _review_decider(self, username):
        user = get_user_model().objects.create_user(username, password="secret")
        user.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="registry",
                codename="decide_accreditationproposal",
            )
        )
        self.client.login(username=username, password="secret")
        return user

    def test_review_list_status_filter_separates_open_and_decided(self):
        decider = self._review_decider("review-status-filter")
        judge = self.feedback.judge_profile
        open_case = AccreditationReviewCase.objects.create(
            judge_profile=judge,
            kind=AccreditationReviewCase.KIND_REJECTED_INCREASE,
            target_level=1,
        )
        decided_case = AccreditationReviewCase.objects.create(
            judge_profile=judge,
            kind=AccreditationReviewCase.KIND_SUSPENSION_REVIEW,
            target_level=judge.accreditation_level,
            status=AccreditationReviewCase.STATUS_CANCELLED,
            decided_by=decider,
            decided_at=timezone.now(),
            decision_note="Sťažnosť bola neopodstatnená.",
        )

        default_ids = [
            row["case"].id
            for row in self.client.get(reverse("accreditation_review_list")).context["rows"]
        ]
        self.assertEqual(default_ids, [open_case.id])

        decided = self.client.get(reverse("accreditation_review_list"), {"status": "decided"})
        self.assertEqual([row["case"].id for row in decided.context["rows"]], [decided_case.id])
        self.assertFalse(decided.context["showing_open"])
        # The list shows outcomes, not the committee's written reasoning.
        self.assertNotContains(decided, "Sťažnosť bola neopodstatnená.")

        exact = self.client.get(
            reverse("accreditation_review_list"),
            {"status": AccreditationReviewCase.STATUS_CANCELLED},
        )
        self.assertEqual([row["case"].id for row in exact.context["rows"]], [decided_case.id])

    def test_decided_review_detail_renders_the_decision_record(self):
        decider = self._review_decider("review-decided-detail")
        judge = self.feedback.judge_profile
        review_case = AccreditationReviewCase.objects.create(
            judge_profile=judge,
            kind=AccreditationReviewCase.KIND_SUSPENSION_REVIEW,
            target_level=judge.accreditation_level,
            status=AccreditationReviewCase.STATUS_CANCELLED,
            decided_by=decider,
            decided_at=timezone.now(),
            decision_note="Sťažnosť bola neopodstatnená.",
            opening_note="Tri sťažnosti za sezónu.",
        )

        response = self.client.get(
            reverse("accreditation_review_detail", args=[review_case.id])
        )

        self.assertEqual(response.status_code, 200)
        # The closed case is a record, not a dead page.
        self.assertContains(response, "Sťažnosť bola neopodstatnená.")
        self.assertContains(response, "review-decided-detail")
        # and it offers no way to decide it again.
        self.assertNotContains(response, "Pozastaviť akreditáciu</button>")
        # The reason it was opened is still on the page.
        self.assertContains(response, "Tri sťažnosti za sezónu.")

    def test_slovak_count_uses_the_three_plural_forms(self):
        from registry.templatetags.registry_extras import slovak_count

        forms = ("prípad", "prípady", "prípadov")
        self.assertEqual(slovak_count(0, *forms), "0 prípadov")
        self.assertEqual(slovak_count(1, *forms), "1 prípad")
        self.assertEqual(slovak_count(2, *forms), "2 prípady")
        self.assertEqual(slovak_count(4, *forms), "4 prípady")
        self.assertEqual(slovak_count(5, *forms), "5 prípadov")
        self.assertEqual(slovak_count(21, *forms), "21 prípadov")

    def test_review_decision_message_names_the_judge(self):
        self._review_decider("review-message-names")
        judge = self.feedback.judge_profile
        review_case = AccreditationReviewCase.objects.create(
            judge_profile=judge,
            kind=AccreditationReviewCase.KIND_SUSPENSION_REVIEW,
            target_level=judge.accreditation_level,
        )

        response = self.client.post(
            reverse("accreditation_review_cancel", args=[review_case.id]),
            {"decision_note": "Zrušené."},
            follow=True,
        )

        self.assertContains(response, judge.name)
        messages = [str(m) for m in response.context["messages"]]
        self.assertEqual(
            messages,
            [f"Návrh na pozastavenie pre {judge.name} bol zrušený."],
        )

    def test_review_list_falls_back_to_open_for_unknown_status(self):
        self._review_decider("review-status-unknown")
        response = self.client.get(
            reverse("accreditation_review_list"), {"status": "../../etc/passwd"}
        )
        self.assertEqual(response.context["status"], AccreditationReviewCase.STATUS_OPEN)
        self.assertTrue(response.context["showing_open"])

    def test_review_decision_returns_to_the_filtered_list(self):
        self._review_decider("review-return-filters")
        judge = self.feedback.judge_profile
        review_case = AccreditationReviewCase.objects.create(
            judge_profile=judge,
            kind=AccreditationReviewCase.KIND_SUSPENSION_REVIEW,
            target_level=judge.accreditation_level,
        )

        response = self.client.post(
            reverse("accreditation_review_cancel", args=[review_case.id]),
            {"decision_note": "Zrušené.", "list_query": "q=test&status=decided"},
        )

        self.assertEqual(
            response["Location"],
            reverse("accreditation_review_list") + "?q=test&status=decided",
        )

    def test_review_decision_return_query_drops_unknown_params(self):
        self._review_decider("review-return-sanitised")
        judge = self.feedback.judge_profile
        review_case = AccreditationReviewCase.objects.create(
            judge_profile=judge,
            kind=AccreditationReviewCase.KIND_SUSPENSION_REVIEW,
            target_level=judge.accreditation_level,
        )

        response = self.client.post(
            reverse("accreditation_review_cancel", args=[review_case.id]),
            {
                "decision_note": "Zrušené.",
                "list_query": "next=https://evil.example/&q=test",
            },
        )

        self.assertEqual(
            response["Location"], reverse("accreditation_review_list") + "?q=test"
        )

    def test_rejected_judge_can_be_proposed_again_and_approval_hides_old_rejections(self):
        proposer = get_user_model().objects.create_user("second-proposer", password="secret")
        decider = get_user_model().objects.create_user("approval-decider", password="secret")
        self.grant_registry_permissions(proposer, "manage_accreditation")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="decide_accreditationproposal",
        )
        decider.user_permissions.add(permission)
        judge = self.feedback.judge_profile
        rejection = AccreditationProposal.objects.create(
            judge_profile=judge,
            target_level=1,
            status=AccreditationProposal.STATUS_REJECTED,
            proposed_by=proposer,
            decided_by=decider,
            decided_at=timezone.now(),
            decision_note="Najprv ešte jeden turnaj.",
        )
        self.client.login(username="second-proposer", password="secret")

        self.client.post(
            reverse("judge_propose_accreditation", args=[judge.public_id]),
            {"proposal_note": "Doplnené posudky."},
        )
        pending = AccreditationProposal.objects.get(
            judge_profile=judge,
            target_level=1,
            status=AccreditationProposal.STATUS_PENDING,
        )

        self.client.logout()
        self.client.login(username="approval-decider", password="secret")
        response = self.client.post(
            reverse("accreditation_proposal_approve", args=[pending.id]),
            {"decision_note": "Schválené riaditeľom SDA."},
        )

        self.assertEqual(response.status_code, 302)
        judge.refresh_from_db()
        pending.refresh_from_db()
        rejection.refresh_from_db()
        self.assertEqual(judge.accreditation_level, 1)
        self.assertEqual(pending.status, AccreditationProposal.STATUS_APPROVED)
        self.assertTrue(rejection.hidden_after_approval)
        self.assertTrue(
            judge.historical_accreditation_milestones.filter(
                level=1,
                source_system=JudgeAccreditationMilestone.SOURCE_LIVE,
            ).exists()
        )

    def test_import_log_exists_for_successful_import(self):
        self.assertEqual(ImportEvent.objects.count(), 1)
        self.assertEqual(ImportEvent.objects.get().status, ImportEvent.STATUS_IMPORTED)

    def test_manual_adjudicator_assessment_can_be_created(self):
        user = get_user_model().objects.create_user("editor", password="secret")
        permissions = Permission.objects.filter(
            content_type__app_label="registry",
            codename__in=["add_feedback", "view_judgeprofile"],
        )
        user.user_permissions.set(permissions)
        self.client.login(username="editor", password="secret")
        assessor = JudgeProfile.objects.create(
            name="Peter Kováč",
            primary_email="peter@example.com",
            accreditation_level=2,
        )
        AssessorAuthorization.objects.create(judge_profile=assessor, target_level=1)

        response = self.client.post(
            reverse(
                "judge_feedback_create",
                args=[self.feedback.judge_profile.public_id, Feedback.SOURCE_ADJUDICATOR],
            ),
            {
                "tournament": Tournament.objects.get().id,
                "source_created_at": "2026-05-05T12:00",
                "source_judge_profile": assessor.id,
                "adjudicator_assessment": Feedback.ASSESSMENT_POSITIVE,
                "confirmed": "True",
                "ignored": "False",
                "answers_json": "",
                "comment": "Manuálne vložený pozitívny posudok.",
            },
        )

        self.assertEqual(response.status_code, 302)
        feedback = Feedback.objects.get(source_system="manual")
        self.assertEqual(feedback.source_type, Feedback.SOURCE_ADJUDICATOR)
        self.assertEqual(feedback.source_judge_profile, assessor)
        self.assertEqual(feedback.adjudicator_assessment, Feedback.ASSESSMENT_POSITIVE)
        self.assertEqual(feedback.round_abbreviation, "")
        self.assertIsNone(feedback.debate_id)
        self.assertEqual(feedback.target_judge_role, "")
        self.assertEqual(feedback.assessment_expires_at.date().isoformat(), "2027-05-05")
        self.feedback.judge_profile.refresh_from_db()
        assessor.refresh_from_db()
        self.assertEqual(
            self.feedback.judge_profile.last_activity_at.date().isoformat(),
            "2026-05-05",
        )
        self.assertEqual(assessor.last_activity_at.date().isoformat(), "2026-05-05")
        self.assertTrue(
            FeedbackAnswer.objects.filter(
                feedback=feedback,
                question_reference="assessment_comment",
                normalized_value="Manuálne vložený pozitívny posudok.",
            ).exists()
        )

    def test_manual_feedback_create_reactivates_inactive_target_judge(self):
        user = get_user_model().objects.create_user("reactivation-editor", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="add_feedback",
        )
        user.user_permissions.add(permission)
        judge = self.feedback.judge_profile
        judge.active = False
        judge.save(update_fields=["active", "updated_at"])
        self.client.login(username="reactivation-editor", password="secret")

        response = self.client.post(
            reverse(
                "judge_feedback_create",
                args=[judge.public_id, Feedback.SOURCE_TEAM],
            ),
            {
                "tournament": Tournament.objects.get().id,
                "source_created_at": "2026-05-05T12:00",
                "source_display_name": "Gymnázium test",
                "confirmed": "True",
                "ignored": "False",
                "answers_json": "",
                "comment": "Manuálne vložený feedback.",
            },
        )

        self.assertEqual(response.status_code, 302)
        judge.refresh_from_db()
        self.assertTrue(judge.active)
        self.assertEqual(judge.last_activity_at.date().isoformat(), "2026-05-05")

    def test_manual_adjudicator_create_form_hides_technical_fields(self):
        user = get_user_model().objects.create_user("simple-editor", password="secret")
        permissions = Permission.objects.filter(
            content_type__app_label="registry",
            codename__in=["add_feedback", "view_judgeprofile"],
        )
        user.user_permissions.set(permissions)
        self.client.login(username="simple-editor", password="secret")
        assessor = JudgeProfile.objects.create(
            name="Peter Kováč",
            primary_email="peter@example.com",
            accreditation_level=2,
        )
        AssessorAuthorization.objects.create(judge_profile=assessor, target_level=1)

        response = self.client.get(
            reverse(
                "judge_feedback_create",
                args=[self.feedback.judge_profile.public_id, Feedback.SOURCE_ADJUDICATOR],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Dátum posudku")
        self.assertContains(response, "Profil pre posudzovanie")
        self.assertContains(response, "Odôvodnenie posudku")
        self.assertNotContains(response, "Debate ID")
        self.assertNotContains(response, "Kolo skratka")
        self.assertNotContains(response, "Rola hodnoteného profilu")
        self.assertNotContains(response, "Pokročilé odpovede")
        self.assertNotContains(response, "Ignorované")
        self.assertNotContains(response, "JSON")

    def test_manual_adjudicator_form_rejects_unauthorized_assessor(self):
        user = get_user_model().objects.create_user("restricted-editor", password="secret")
        permissions = Permission.objects.filter(
            content_type__app_label="registry",
            codename__in=["add_feedback", "view_judgeprofile"],
        )
        user.user_permissions.set(permissions)
        self.client.login(username="restricted-editor", password="secret")
        assessor = JudgeProfile.objects.create(
            name="Peter Kováč",
            primary_email="peter@example.com",
            accreditation_level=2,
        )

        response = self.client.post(
            reverse(
                "judge_feedback_create",
                args=[self.feedback.judge_profile.public_id, Feedback.SOURCE_ADJUDICATOR],
            ),
            {
                "tournament": Tournament.objects.get().id,
                "source_created_at": "2026-05-05T12:00",
                "source_judge_profile": assessor.id,
                "adjudicator_assessment": Feedback.ASSESSMENT_POSITIVE,
                "confirmed": "on",
                "comment": "Nemá oprávnenie.",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFormError(
            response.context["form"],
            "source_judge_profile",
            "Vybraný profil nemá oprávnenie na cieľový stupeň.",
        )
        self.assertFalse(Feedback.objects.filter(source_system="manual").exists())

    def test_feedback_can_be_edited(self):
        user = get_user_model().objects.create_user("feedback-editor", password="secret")
        permissions = Permission.objects.filter(
            content_type__app_label="registry",
            codename="change_feedback",
        )
        user.user_permissions.set(permissions)
        self.client.login(username="feedback-editor", password="secret")
        original_activity = timezone.now() - timedelta(days=30)
        judge = self.feedback.judge_profile
        judge.last_activity_at = original_activity
        judge.save(update_fields=["last_activity_at", "updated_at"])

        response = self.client.post(
            reverse("feedback_edit", args=[self.feedback.id]),
            {
                "tournament": self.feedback.tournament_id,
                "source_created_at": "2026-05-05T12:00",
                "round_abbreviation": "R4",
                "source_display_name": "Gymnázium 2",
                "confirmed": "on",
                "ignored": "on",
                "comment": "Upravený komentár.",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.feedback.refresh_from_db()
        judge.refresh_from_db()
        self.assertEqual(self.feedback.round_abbreviation, "R4")
        self.assertEqual(self.feedback.source_display_name, "Gymnázium 2")
        self.assertTrue(self.feedback.ignored)
        self.assertEqual(judge.last_activity_at, original_activity)
        self.assertTrue(
            self.feedback.answers.filter(
                question_reference="comment",
                normalized_value="Upravený komentár.",
            ).exists()
        )

    def test_feedback_delete_button_requires_delete_permission(self):
        user = get_user_model().objects.create_user("feedback-change-only", password="secret")
        permission = Permission.objects.get(
            content_type__app_label="registry",
            codename="change_feedback",
        )
        user.user_permissions.add(permission)
        self.client.login(username="feedback-change-only", password="secret")

        response = self.client.get(reverse("feedback_edit", args=[self.feedback.id]))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Vymazať posudok")
        self.assertEqual(
            self.client.post(reverse("feedback_delete", args=[self.feedback.id])).status_code,
            403,
        )
        self.assertTrue(Feedback.objects.filter(pk=self.feedback.pk).exists())

    def test_feedback_can_be_deleted_from_edit_page(self):
        user = get_user_model().objects.create_user("feedback-deleter", password="secret")
        permissions = Permission.objects.filter(
            content_type__app_label="registry",
            codename__in=["change_feedback", "delete_feedback"],
        )
        user.user_permissions.set(permissions)
        self.client.login(username="feedback-deleter", password="secret")
        self.feedback.source_type = Feedback.SOURCE_ADJUDICATOR
        self.feedback.adjudicator_assessment = Feedback.ASSESSMENT_POSITIVE
        self.feedback.save(update_fields=["source_type", "adjudicator_assessment", "updated_at"])
        FeedbackAnswer.objects.create(
            feedback=self.feedback,
            question_reference="delete-test",
            question_text="Delete test",
            answer_type="text",
            normalized_value="delete me",
        )

        response = self.client.get(reverse("feedback_edit", args=[self.feedback.id]))
        self.assertContains(response, "Vymazať posudok")

        response = self.client.post(reverse("feedback_delete", args=[self.feedback.id]))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response["Location"],
            reverse("judge_detail", args=[self.feedback.judge_profile.public_id])
            + "?section=received-all#sekcia-received-all",
        )
        self.assertFalse(Feedback.objects.filter(pk=self.feedback.pk).exists())
        self.assertFalse(FeedbackAnswer.objects.filter(question_reference="delete-test").exists())
        self.assertTrue(
            ImportEvent.objects.filter(
                idempotency_key=sample_payload()["idempotency_key"],
                feedback__isnull=True,
            ).exists()
        )
