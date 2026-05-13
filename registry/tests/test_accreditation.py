import copy
import json

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from registry.models import (
    AccreditationEvent,
    AssessorAuthorization,
    Complaint,
    Feedback,
    JudgeProfile,
)
from registry.services import accreditation_summary, decrease_accreditation, increase_accreditation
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
                "question_text": "Aký posudok dostal rozhodca?",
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
