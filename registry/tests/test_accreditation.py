import copy
import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from registry.models import (
    AccreditationEvent,
    AssessorAuthorization,
    Complaint,
    Feedback,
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


@override_settings(TABBYCAT_FEEDBACK_API_TOKEN="secret-token")
class AccreditationWorkflowTests(TestCase):
    def post_payload(self, payload):
        return self.client.post(
            reverse("tabbycat_feedback_api"),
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
