import copy
import json
from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from registry.models import AssessorAuthorization, Feedback, JudgeProfile
from registry.services import merge_judge_profiles
from registry.tests.test_api import sample_payload
from registry.tests.api_helpers import TEST_API_CLIENTS


@override_settings(API_CLIENTS=TEST_API_CLIENTS)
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
            reverse("api_v1_feedback"),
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

    def login_merge_admin(self):
        user = get_user_model().objects.create_user("repair-admin", password="secret")
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="registry", codename="merge_judgeprofile")
        )
        self.client.force_login(user)

    def test_duplicates_page_shows_import_repair_panel(self):
        self.login_merge_admin()

        response = self.client.get(reverse("judge_duplicate_profiles"))

        self.assertContains(response, "Oprava po importe z Tabbycatu")
        self.assertEqual(len(response.context["import_pairs"]), 2)
        self.assertEqual(response.context["unauthorized_assessment_count"], 1)

    def test_repair_button_merges_duplicates_and_recounts(self):
        self.login_merge_admin()

        response = self.client.post(reverse("judge_duplicate_profiles_repair_import"))

        self.assertRedirects(response, reverse("judge_duplicate_profiles"))
        self.feedback.refresh_from_db()
        self.assertEqual(self.feedback.source_judge_profile, self.assessor)
        self.assertEqual(self.feedback.judge_profile, self.target)
        self.assertTrue(self.feedback.assessment_counts_toward_accreditation)

    def test_repair_button_recounts_after_late_authorization(self):
        # Assessor profile that got its authorization only after the import.
        merge_judge_profiles(self.dup_assessor, self.assessor)
        self.feedback.refresh_from_db()
        assert self.feedback.assessment_counts_toward_accreditation
        self.feedback.assessment_counts_toward_accreditation = False
        self.feedback.assessment_ineligibility_reason = "assessor is not authorized for target level"
        self.feedback.save()
        self.login_merge_admin()

        self.client.post(reverse("judge_duplicate_profiles_repair_import"))

        self.feedback.refresh_from_db()
        self.assertTrue(self.feedback.assessment_counts_toward_accreditation)

    def test_repair_button_requires_merge_permission(self):
        user = get_user_model().objects.create_user("plain", password="secret")
        self.client.force_login(user)

        response = self.client.post(reverse("judge_duplicate_profiles_repair_import"))

        self.assertEqual(response.status_code, 403)
        self.feedback.refresh_from_db()
        self.assertEqual(self.feedback.source_judge_profile, self.dup_assessor)
