import copy
import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from registry.models import (
    AccreditationEvent,
    AssessorAuthorization,
    Complaint,
    Feedback,
    JudgeAccreditationMilestone,
    JudgeActivityStat,
    JudgeActivityTournament,
    JudgeProfile,
    JudgeProfileMergeAlias,
    Tournament,
)
from registry.services import (
    accreditation_summary,
    decrease_accreditation,
    increase_accreditation,
    merge_judge_profiles,
)
from registry.tests.test_api import sample_payload
from registry.tests.api_helpers import TEST_API_CLIENTS


@override_settings(API_CLIENTS=TEST_API_CLIENTS)
class AccreditationWorkflowTests(TestCase):
    def activity_tournament(self, identifier, days_ago=10, is_fsdl=False):
        return JudgeActivityTournament.objects.create(
            source_system="test",
            source_season_id=f"season-{identifier}",
            source_break_tournament_id=f"break-{identifier}",
            source_tournament_id=1000 + int(identifier),
            season_slug=f"season-{identifier}",
            season_name="Test season",
            tournament_slug=f"activity-{identifier}",
            tournament_name=f"Activity {identifier}",
            tournament_short_name=f"T{identifier}",
            tournament=Tournament.objects.create(
                source_system="test",
                tabbycat_id=1000 + int(identifier),
                slug=f"activity-{identifier}",
                name=f"Activity {identifier}",
                season="2025/2026",
                is_fsdl=is_fsdl,
            ),
            frozen_at=timezone.now() - timedelta(days=days_ago),
        )

    def post_payload(self, payload):
        return self.client.post(
            reverse("api_v1_feedback"),
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer secret-token",
            HTTP_IDEMPOTENCY_KEY=payload["idempotency_key"],
        )

    def assessment_payload(
        self,
        feedback_id,
        target_id="judge-42",
        source_level=2,
        authorized_targets=(1,),
    ):
        assessor, _ = JudgeProfile.objects.update_or_create(
            external_id="judge-77",
            defaults={
                "name": "Peter Kováč",
                "primary_email": "peter@example.com",
                "accreditation_level": source_level,
            },
        )
        for target_level in authorized_targets:
            AssessorAuthorization.objects.get_or_create(
                judge_profile=assessor,
                target_level=target_level,
            )
        payload = copy.deepcopy(sample_payload())
        payload["feedback_id"] = feedback_id
        payload["idempotency_key"] = f"tabbycat-sda:feedback:{feedback_id}:v1"
        payload["target"]["judge_profile_id"] = target_id
        payload["source"] = {
            "type": "adjudicator",
            "local_id": 77,
            "display_name": "Peter Kováč",
            "judge_profile_id": "judge-77",
            "email": "peter@example.com",
        }
        payload["answers"] = [
            {
                "question_reference": "assessment",
                "question_text": "Aký je výsledok posudku?",
                "answer_type": "choice",
                "raw_value": "Pozitívny",
                "value": "Pozitívny",
            }
        ]
        return payload

    def test_expired_assessment_is_visible_but_not_counted(self):
        payload = self.assessment_payload(7001)
        payload["created_at"] = "2020-05-05T12:00:00Z"

        self.assertEqual(self.post_payload(payload).status_code, 201)

        feedback = Feedback.objects.get()
        self.assertEqual(feedback.assessment_expires_at.date().isoformat(), "2021-05-05")
        self.assertFalse(feedback.assessment_counts_toward_accreditation)
        self.assertEqual(feedback.assessment_ineligibility_reason, "expired")
        summary = accreditation_summary(feedback.judge_profile)
        self.assertEqual(summary["positive_count"], 0)

    def test_level_increase_closes_cycle_and_resets_current_counters(self):
        payload = self.assessment_payload(7002)
        self.assertEqual(self.post_payload(payload).status_code, 201)
        judge = JudgeProfile.objects.get(external_id="judge-42")
        self.assertEqual(accreditation_summary(judge)["positive_count"], 1)

        user = get_user_model().objects.create_user("admin", password="secret")
        increase_accreditation(judge, user=user, note="Approved")

        judge.refresh_from_db()
        self.assertEqual(judge.accreditation_level, 1)
        self.assertEqual(judge.accreditation_cycles.filter(ended_at__isnull=True).count(), 1)
        self.assertEqual(
            judge.feedbacks.filter(assessment_cycle__ended_at__isnull=False).count(), 1
        )
        self.assertEqual(accreditation_summary(judge)["positive_count"], 0)
        milestone = judge.historical_accreditation_milestones.get(level=1)
        self.assertEqual(
            milestone.source_system,
            JudgeAccreditationMilestone.SOURCE_LIVE,
        )
        self.assertEqual(milestone.achieved_on, timezone.localdate())
        self.assertFalse(milestone.debates_since_previous_level_pending)

    def test_level_decrease_closes_cycle_and_opens_new_cycle(self):
        judge = JudgeProfile.objects.create(
            name="Anna Nováková",
            primary_email="anna@example.com",
            external_id="judge-42",
            accreditation_level=2,
        )
        user = get_user_model().objects.create_user("admin", password="secret")

        decrease_accreditation(judge, user=user, note="Review decision")

        judge.refresh_from_db()
        self.assertEqual(judge.accreditation_level, 1)
        self.assertEqual(judge.accreditation_cycles.filter(ended_at__isnull=True).count(), 1)
        event = judge.accreditation_events.get()
        self.assertEqual(event.action, AccreditationEvent.ACTION_LEVEL_DECREASED)
        self.assertEqual(event.from_level, 2)
        self.assertEqual(event.to_level, 1)
        self.assertFalse(
            judge.historical_accreditation_milestones.filter(
                source_system=JudgeAccreditationMilestone.SOURCE_LIVE
            ).exists()
        )

    def test_level_increase_records_live_milestone_debate_counts(self):
        judge = JudgeProfile.objects.create(name="Live Count", accreditation_level=1)
        previous_date = timezone.localdate() - timedelta(days=30)
        JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=1,
            achieved_on=previous_date,
            debates_since_previous_level=2,
            cumulative_debates=2,
        )
        before_previous = self.activity_tournament(910, days_ago=40)
        between = self.activity_tournament(911, days_ago=10)
        fsdl = self.activity_tournament(912, days_ago=8, is_fsdl=True)
        JudgeActivityStat.objects.create(
            activity_tournament=before_previous,
            judge_profile=judge,
            unknown_count=10,
            total_count=10,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=between,
            judge_profile=judge,
            unknown_count=5,
            trainee_count=1,
            total_count=5,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=fsdl,
            judge_profile=judge,
            unknown_count=2,
            total_count=2,
        )

        increase_accreditation(judge, note="Live promotion")

        milestone = judge.historical_accreditation_milestones.get(level=2)
        self.assertEqual(milestone.achieved_on, timezone.localdate())
        self.assertEqual(milestone.debates_since_previous_level, 8)
        self.assertEqual(milestone.shadow_debates_since_previous_level, 1)
        self.assertEqual(milestone.cumulative_debates, 18)
        self.assertFalse(milestone.debates_since_previous_level_pending)

    def test_level_increase_marks_debate_count_pending_without_previous_milestone(self):
        judge = JudgeProfile.objects.create(name="Missing Previous", accreditation_level=2)
        tournament = self.activity_tournament(920, days_ago=5)
        JudgeActivityStat.objects.create(
            activity_tournament=tournament,
            judge_profile=judge,
            unknown_count=4,
            total_count=4,
        )

        increase_accreditation(judge, note="Live promotion")

        milestone = judge.historical_accreditation_milestones.get(level=3)
        self.assertEqual(milestone.achieved_on, timezone.localdate())
        self.assertTrue(milestone.debates_since_previous_level_pending)
        self.assertEqual(milestone.debates_since_previous_level, 0)
        self.assertEqual(milestone.cumulative_debates, 4)

    def test_level_increase_does_not_duplicate_existing_milestone(self):
        judge = JudgeProfile.objects.create(name="Existing Milestone", accreditation_level=0)
        JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=1,
            achieved_on=timezone.localdate() - timedelta(days=20),
            debates_since_previous_level=3,
            cumulative_debates=3,
        )

        increase_accreditation(judge, note="Live promotion")

        self.assertEqual(judge.historical_accreditation_milestones.filter(level=1).count(), 1)

    def test_admin_level_increase_uses_live_accreditation_flow(self):
        admin = get_user_model().objects.create_superuser(
            "admin-level", "admin@example.com", "secret"
        )
        self.client.force_login(admin)
        judge = JudgeProfile.objects.create(name="Admin Increase", accreditation_level=0)

        response = self.client.post(
            reverse("admin:registry_judgeprofile_change", args=[judge.pk]),
            {
                "name": judge.name,
                "primary_email": "",
                "additional_emails": "[]",
                "external_id": "",
                "active": "on",
                "accreditation_level": "1",
                "accreditation_status": JudgeProfile.ACCREDITATION_ACTIVE,
                "notes": "",
                "_save": "Save",
            },
        )

        self.assertEqual(response.status_code, 302)
        judge.refresh_from_db()
        self.assertEqual(judge.accreditation_level, 1)
        self.assertTrue(
            judge.historical_accreditation_milestones.filter(
                level=1,
                source_system=JudgeAccreditationMilestone.SOURCE_LIVE,
            ).exists()
        )

    def test_admin_rejects_multi_level_accreditation_jump(self):
        admin = get_user_model().objects.create_superuser(
            "admin-jump", "jump@example.com", "secret"
        )
        self.client.force_login(admin)
        judge = JudgeProfile.objects.create(name="Admin Jump", accreditation_level=0)

        response = self.client.post(
            reverse("admin:registry_judgeprofile_change", args=[judge.pk]),
            {
                "name": judge.name,
                "primary_email": "",
                "additional_emails": "[]",
                "external_id": "",
                "active": "on",
                "accreditation_level": "2",
                "accreditation_status": JudgeProfile.ACCREDITATION_ACTIVE,
                "notes": "",
                "_save": "Save",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "podporené iba zvýšenie o 1 stupeň")
        judge.refresh_from_db()
        self.assertEqual(judge.accreditation_level, 0)

    def test_admin_index_groups_registry_models_by_domain(self):
        admin = get_user_model().objects.create_superuser(
            "admin-groups", "groups@example.com", "secret"
        )
        self.client.force_login(admin)

        response = self.client.get(reverse("admin:index"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Profily")
        self.assertContains(response, "Akreditácie")
        self.assertContains(response, "Spätné väzby a importy")
        self.assertContains(response, "Aktivita")
        self.assertContains(response, "Účty a nastavenia")
        self.assertNotContains(response, ">Registry<", html=False)
        app_list = response.context["app_list"]
        profiles = next(app for app in app_list if app["name"] == "Profily")
        accreditation = next(app for app in app_list if app["name"] == "Akreditácie")
        self.assertIn("JudgeProfile", [model["object_name"] for model in profiles["models"]])
        self.assertIn(
            "AccreditationProposal",
            [model["object_name"] for model in accreditation["models"]],
        )

    def test_feedback_admin_proxy_lists_split_source_types(self):
        admin = get_user_model().objects.create_superuser(
            "admin-feedback", "feedback@example.com", "secret"
        )
        self.client.force_login(admin)
        judge = JudgeProfile.objects.create(name="Admin Feedback Judge")
        tournament = Tournament.objects.create(
            source_system="test",
            tabbycat_id=999,
            slug="admin-feedback",
            name="Admin feedback tournament",
        )
        feedbacks = {}
        for source_type in [
            Feedback.SOURCE_ADJUDICATOR,
            Feedback.SOURCE_TEAM,
            Feedback.SOURCE_UNKNOWN,
        ]:
            feedbacks[source_type] = Feedback.objects.create(
                source_system="test",
                source_feedback_id=f"admin-{source_type}",
                idempotency_key=f"admin-{source_type}",
                judge_profile=judge,
                tournament=tournament,
                source_type=source_type,
                raw_payload_hash=source_type,
            )

        assessment_response = self.client.get(
            reverse("admin:registry_adjudicatorassessment_changelist")
        )
        team_response = self.client.get(reverse("admin:registry_teamfeedback_changelist"))
        all_response = self.client.get(reverse("admin:registry_feedback_changelist"))

        self.assertEqual(assessment_response.status_code, 200)
        self.assertEqual(team_response.status_code, 200)
        self.assertEqual(all_response.status_code, 200)
        self.assertEqual(
            set(assessment_response.context["cl"].queryset),
            {feedbacks[Feedback.SOURCE_ADJUDICATOR]},
        )
        self.assertEqual(
            set(team_response.context["cl"].queryset),
            {feedbacks[Feedback.SOURCE_TEAM]},
        )
        self.assertEqual(set(all_response.context["cl"].queryset), set(feedbacks.values()))

    def test_feedback_admin_proxy_lists_reuse_feedback_view_permission(self):
        viewer = get_user_model().objects.create_user(
            "feedback-viewer",
            password="secret",
            is_staff=True,
        )
        viewer.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="registry",
                codename="view_feedback",
            )
        )
        self.client.force_login(viewer)

        assessment_response = self.client.get(
            reverse("admin:registry_adjudicatorassessment_changelist")
        )
        team_response = self.client.get(reverse("admin:registry_teamfeedback_changelist"))
        index_response = self.client.get(reverse("admin:index"))

        self.assertEqual(assessment_response.status_code, 200)
        self.assertEqual(team_response.status_code, 200)
        feedback_group = next(
            app
            for app in index_response.context["app_list"]
            if app["name"] == "Spätné väzby a importy"
        )
        object_names = [model["object_name"] for model in feedback_group["models"]]
        self.assertIn("AdjudicatorAssessment", object_names)
        self.assertIn("TeamFeedback", object_names)

    def test_merge_judge_profiles_moves_feedback_and_current_cycle(self):
        source = JudgeProfile.objects.create(name="Duplicate Judge")
        target = JudgeProfile.objects.create(name="Canonical Judge")
        source_cycle = source.accreditation_cycles.get(ended_at__isnull=True)
        target_cycle = target.accreditation_cycles.get(ended_at__isnull=True)
        tournament = Tournament.objects.create(
            source_system="test",
            tabbycat_id=1,
            slug="test",
            name="Test tournament",
        )
        received = Feedback.objects.create(
            source_system="legacy",
            source_feedback_id="received",
            idempotency_key="received",
            judge_profile=source,
            tournament=tournament,
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE,
            assessment_cycle=source_cycle,
            assessment_target_level=1,
            assessment_expires_at=timezone.now() + timedelta(days=30),
            assessment_counts_toward_accreditation=True,
            confirmed=True,
            raw_payload_hash="received",
        )
        given = Feedback.objects.create(
            source_system="legacy",
            source_feedback_id="given",
            idempotency_key="given",
            judge_profile=target,
            source_judge_profile=source,
            tournament=tournament,
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=Feedback.ASSESSMENT_NEGATIVE,
            assessment_target_level=1,
            confirmed=True,
            raw_payload_hash="given",
        )

        result = merge_judge_profiles(source, target)

        received.refresh_from_db()
        given.refresh_from_db()
        self.assertEqual(result.moved_received, 1)
        self.assertEqual(result.moved_given, 1)
        self.assertTrue(result.source_deleted)
        self.assertFalse(JudgeProfile.objects.filter(pk=source.pk).exists())
        self.assertTrue(
            JudgeProfileMergeAlias.objects.filter(
                source_public_id=source.public_id,
                target_profile=target,
            ).exists()
        )
        self.assertEqual(received.judge_profile, target)
        self.assertEqual(received.assessment_cycle, target_cycle)
        self.assertEqual(given.source_judge_profile, target)

    def test_merge_judge_profiles_merges_activity_stats_for_same_tournament(self):
        source = JudgeProfile.objects.create(name="Duplicate Activity")
        target = JudgeProfile.objects.create(name="Canonical Activity")
        activity_tournament = JudgeActivityTournament.objects.create(
            source_system="tabbycat-sda",
            source_season_id="season-1",
            source_break_tournament_id="break-1",
            source_tournament_id=1,
            tournament=Tournament.objects.create(
                source_system="tabbycat-sda", tabbycat_id=1, slug="tournament-1", name="Tournament 1"
            ),
            season_slug="season-1",
            season_name="Season 1",
            tournament_slug="tournament-1",
            tournament_name="Tournament 1",
        )
        JudgeActivityStat.objects.create(
            activity_tournament=activity_tournament,
            judge_profile=source,
            chair_count=1,
            panellist_count=2,
            trainee_count=3,
            total_count=3,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=activity_tournament,
            judge_profile=target,
            chair_count=4,
            panellist_count=5,
            trainee_count=6,
            total_count=9,
        )

        result = merge_judge_profiles(source, target)

        self.assertTrue(result.source_deleted)
        self.assertEqual(result.merged_activity_stat_conflicts, 1)
        stat = JudgeActivityStat.objects.get(judge_profile=target)
        self.assertEqual(stat.chair_count, 5)
        self.assertEqual(stat.panellist_count, 7)
        self.assertEqual(stat.trainee_count, 9)
        self.assertEqual(stat.total_count, 12)
        self.assertFalse(JudgeProfile.objects.filter(pk=source.pk).exists())

    def test_higher_accreditation_does_not_authorize_other_targets_automatically(self):
        JudgeProfile.objects.create(
            name="Anna Nováková",
            primary_email="anna@example.com",
            external_id="judge-42",
            accreditation_level=1,
        )
        payload = self.assessment_payload(
            7003,
            source_level=3,
            authorized_targets=(1,),
        )

        self.assertEqual(self.post_payload(payload).status_code, 201)

        feedback = Feedback.objects.get()
        self.assertEqual(feedback.assessment_target_level, 2)
        self.assertEqual(feedback.assessor_accreditation_level, 3)
        self.assertFalse(feedback.assessment_counts_toward_accreditation)
        self.assertEqual(
            feedback.assessment_ineligibility_reason,
            "assessor is not authorized for target level",
        )

    def test_explicit_authorization_controls_assessment_target(self):
        JudgeProfile.objects.create(
            name="Anna Nováková",
            primary_email="anna@example.com",
            external_id="judge-42",
            accreditation_level=1,
        )
        payload = self.assessment_payload(
            7004,
            source_level=2,
            authorized_targets=(2,),
        )

        self.assertEqual(self.post_payload(payload).status_code, 201)

        feedback = Feedback.objects.get()
        self.assertEqual(feedback.assessment_target_level, 2)
        self.assertEqual(feedback.assessor_accreditation_level, 2)
        self.assertTrue(feedback.assessment_counts_toward_accreditation)

    def test_complaint_counts_follow_one_year_rules(self):
        judge = JudgeProfile.objects.create(name="Anna Nováková", external_id="judge-42")
        today = timezone.now().date()
        Complaint.objects.create(
            judge_profile=judge,
            club="Klub A",
            complaint_date=today,
            description="First",
        )
        Complaint.objects.create(
            judge_profile=judge,
            club="Klub B",
            complaint_date=today,
            description="Second",
        )

        summary = accreditation_summary(judge)

        self.assertEqual(summary["complaint_count"], 2)
        self.assertEqual(summary["complaint_club_count"], 2)
        self.assertTrue(summary["complaint_should_review"])
        self.assertFalse(summary["complaint_must_review"])
