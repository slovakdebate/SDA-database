import copy
import json
from io import StringIO

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from registry.models import AssessorAuthorization, Feedback, JudgeProfile
from registry.services import merge_judge_profiles
from registry.tests.test_api import sample_payload


@override_settings(TABBYCAT_FEEDBACK_API_TOKEN="secret-token")
class RepairImportDuplicateProfilesTests(TestCase):
    def setUp(self):
        self.assessor = JudgeProfile.objects.create(
            name="Peter Kováč", primary_email="peter@example.com", accreditation_level=2
        )
        AssessorAuthorization.objects.create(judge_profile=self.assessor, target_level=1)
        self.target = JudgeProfile.objects.create(
            name="Anna Nováková", primary_email="anna@example.com"
        )
        # State left behind by the buggy import: same-email duplicates
        # keyed by Tabbycat IDs.
        self.dup_assessor = JudgeProfile.objects.create(
            name="Peter Kováč",
            primary_email="peter@example.com",
            external_id="tabbycat-sda:adjudicator:77",
        )
        self.dup_target = JudgeProfile.objects.create(
            name="Anna Nováková", primary_email="anna@example.com", external_id="judge-42"
        )
        payload = copy.deepcopy(sample_payload())
        payload["source"] = {
            "type": "adjudicator",
            "judge_profile_id": "tabbycat-sda:adjudicator:77",
            "display_name": "Peter Kováč",
            "email": "peter@example.com",
        }
        payload["answers"] = [{"question_reference": "assessment", "value": "Pozitívny"}]
        self.client.post(
            reverse("tabbycat_feedback_api"),
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer secret-token",
            HTTP_IDEMPOTENCY_KEY=payload["idempotency_key"],
        )
        self.feedback = Feedback.objects.get()
        assert self.feedback.source_judge_profile == self.dup_assessor
        assert not self.feedback.assessment_counts_toward_accreditation

    def test_dry_run_changes_nothing(self):
        call_command("repair_import_duplicate_profiles", stdout=StringIO())
        self.feedback.refresh_from_db()
        self.assertEqual(self.feedback.source_judge_profile, self.dup_assessor)
        self.assertFalse(self.feedback.assessment_counts_toward_accreditation)

    def test_commit_merges_duplicates_and_recounts_assessment(self):
        out = StringIO()
        call_command("repair_import_duplicate_profiles", "--commit", stdout=out)
        self.feedback.refresh_from_db()
        self.assertEqual(self.feedback.source_judge_profile, self.assessor)
        self.assertEqual(self.feedback.judge_profile, self.target)
        self.assertTrue(self.feedback.assessment_counts_toward_accreditation)
        self.assertEqual(self.feedback.assessment_ineligibility_reason, "")
        self.assertEqual(
            JudgeProfile.objects.filter(active=True, primary_email="peter@example.com").count(), 1
        )
        self.assertEqual(
            JudgeProfile.objects.filter(active=True, primary_email="anna@example.com").count(), 1
        )
        self.assessor.refresh_from_db()
        self.assertEqual(self.assessor.external_id, "tabbycat-sda:adjudicator:77")

    def test_profile_with_manual_data_is_not_merged(self):
        AssessorAuthorization.objects.create(judge_profile=self.dup_assessor, target_level=1)
        out = StringIO()
        call_command("repair_import_duplicate_profiles", "--commit", stdout=out)
        self.dup_assessor.refresh_from_db()
        self.assertTrue(self.dup_assessor.active)
        self.assertIn("Preskočené", out.getvalue())

    def test_manual_merge_recalculates_assessments(self):
        result = merge_judge_profiles(self.dup_assessor, self.assessor)

        self.feedback.refresh_from_db()
        self.assertEqual(self.feedback.source_judge_profile, self.assessor)
        self.assertTrue(self.feedback.assessment_counts_toward_accreditation)
        self.assertEqual(self.feedback.assessment_ineligibility_reason, "")
        self.assertEqual(result.recalculated_assessments, 1)
