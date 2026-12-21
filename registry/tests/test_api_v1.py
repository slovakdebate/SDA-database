"""Behaviour of the v1 API pipeline: auth, errors, idempotency, identity."""

import copy
import json

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.checks import run_checks
from django.test import TestCase, override_settings
from django.urls import reverse

from registry.api import idempotency
from registry.api.errors import PayloadConflictError
from registry.models import (
    Feedback,
    ImportEvent,
    JudgeActivityImportEvent,
    JudgeActivityStat,
    JudgeProfile,
    JudgeProfileMergeAlias,
    UserJudgeProfileClaim,
)
from registry.services import judge_delete_blockers, merge_judge_profiles, MergeBlockedError
from registry.tests.api_helpers import TEST_API_CLIENTS, TEST_API_TOKEN
from registry.tests.test_api import sample_activity_payload, sample_payload


def clients(**overrides):
    config = copy.deepcopy(TEST_API_CLIENTS)
    config["tabbycat"].update(overrides)
    return config


@override_settings(API_CLIENTS=TEST_API_CLIENTS)
class ApiTestCase(TestCase):
    url_name = "api_v1_feedback"

    def post(self, payload=None, *, token=TEST_API_TOKEN, key=None, body=None,
             content_type="application/json", url_name=None, **headers):
        payload = sample_payload() if payload is None else payload
        if key is None and isinstance(payload, dict):
            key = payload.get("idempotency_key", "")
        if token is not None:
            headers["HTTP_AUTHORIZATION"] = f"Bearer {token}"
        if key:
            headers["HTTP_IDEMPOTENCY_KEY"] = key
        return self.client.post(
            reverse(url_name or self.url_name),
            data=body if body is not None else json.dumps(payload),
            content_type=content_type,
            **headers,
        )

    def assertError(self, response, status, code, field=None):
        self.assertEqual(response.status_code, status, response.content)
        error = response.json()["error"]
        self.assertEqual(error["code"], code)
        self.assertTrue(error["message"])
        if field is not None:
            self.assertEqual(error.get("field"), field)


class AuthenticationTests(ApiTestCase):
    @override_settings(API_CLIENTS=clients(tokens=[]))
    def test_unconfigured_server_returns_503(self):
        self.assertError(self.post(), 503, "not_configured")

    def test_missing_token_returns_401(self):
        response = self.post(token=None)
        self.assertError(response, 401, "unauthorized")
        self.assertEqual(response["WWW-Authenticate"], "Bearer")

    def test_wrong_scheme_returns_401(self):
        response = self.post(token=None, HTTP_AUTHORIZATION=f"Basic {TEST_API_TOKEN}")
        self.assertError(response, 401, "unauthorized")

    def test_wrong_token_returns_401_and_logs_nothing(self):
        self.assertError(self.post(token="nope"), 401, "unauthorized")
        self.assertFalse(ImportEvent.objects.exists())

    @override_settings(API_CLIENTS=clients(tokens=["old-token", "new-token"]))
    def test_rotation_accepts_every_configured_token(self):
        first = sample_payload()
        second = sample_payload()
        second["feedback_id"] = 2
        second["idempotency_key"] = "tabbycat-sda:feedback:2:v1"
        self.assertEqual(self.post(first, token="old-token").status_code, 201)
        self.assertEqual(self.post(second, token="new-token").status_code, 201)

    @override_settings(API_CLIENTS=clients(scopes={"activity:write"}))
    def test_missing_scope_returns_403(self):
        self.assertError(self.post(), 403, "forbidden_scope")

    def test_foreign_source_system_returns_403(self):
        payload = sample_payload()
        payload["source_system"] = "someone-else"
        self.assertError(self.post(payload), 403, "forbidden_source", "source_system")
        self.assertFalse(Feedback.objects.exists())

    def test_get_returns_405(self):
        response = self.client.get(
            reverse("api_v1_feedback"), HTTP_AUTHORIZATION=f"Bearer {TEST_API_TOKEN}"
        )
        self.assertError(response, 405, "method_not_allowed")
        self.assertEqual(response["Allow"], "POST")


class RequestValidationTests(ApiTestCase):
    def test_invalid_json_returns_400_and_is_logged(self):
        response = self.post(body="{not json", key="k-invalid")
        self.assertError(response, 400, "invalid_json")
        self.assertEqual(ImportEvent.objects.get().status, ImportEvent.STATUS_FAILED)

    def test_non_object_body_returns_400(self):
        self.assertError(self.post(body="[1, 2]", key="k-list"), 400, "invalid_json")

    def test_wrong_content_type_returns_415(self):
        response = self.post(content_type="text/plain")
        self.assertError(response, 415, "unsupported_media_type")

    @override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=100)
    def test_oversized_body_returns_413(self):
        self.assertError(self.post(), 413, "payload_too_large")

    def test_missing_idempotency_key_returns_400(self):
        payload = sample_payload()
        payload.pop("idempotency_key")
        self.assertError(self.post(payload, key=""), 400, "validation_error", "Idempotency-Key")

    def test_overlong_idempotency_key_returns_400(self):
        payload = sample_payload()
        payload.pop("idempotency_key")
        self.assertError(self.post(payload, key="k" * 256), 400, "validation_error", "Idempotency-Key")

    def test_body_key_must_match_header(self):
        response = self.post(sample_payload(), key="another-key")
        self.assertError(response, 400, "validation_error", "idempotency_key")

    def test_field_errors_name_the_field(self):
        payload = sample_payload()
        payload["tournament"]["id"] = "not-a-number"
        self.assertError(self.post(payload), 400, "validation_error", "tournament.id")

    def test_unknown_source_type_is_rejected(self):
        payload = sample_payload()
        payload["source"]["type"] = "spectator"
        self.assertError(self.post(payload), 400, "validation_error", "source.type")

    def test_success_body_shape(self):
        response = self.post()
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["status"], "imported")
        self.assertEqual(body["source_id"], "12345")
        self.assertEqual(body["idempotency_key"], "tabbycat-sda:feedback:12345:v1")
        self.assertEqual(body["id"], Feedback.objects.get().pk)
        self.assertIn("judge_public_id", body)


class IdempotencyTests(ApiTestCase):
    def test_failed_attempt_can_be_retried_with_fixed_payload(self):
        broken = sample_payload()
        broken["tournament"]["id"] = "x"
        self.assertEqual(self.post(broken).status_code, 400)
        self.assertEqual(ImportEvent.objects.get().status, ImportEvent.STATUS_FAILED)

        response = self.post(sample_payload())

        self.assertEqual(response.status_code, 201)
        event = ImportEvent.objects.get()
        self.assertEqual(event.status, ImportEvent.STATUS_IMPORTED)
        self.assertEqual(event.error_message, "")
        self.assertIsNotNone(event.feedback_id)

    def test_failure_after_success_does_not_corrupt_the_import(self):
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(self.post(body="{broken", key=sample_payload()["idempotency_key"]).status_code, 400)

        event = ImportEvent.objects.get()
        self.assertEqual(event.status, ImportEvent.STATUS_IMPORTED)
        self.assertIsNotNone(event.feedback_id)
        replay = self.post()
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()["status"], "replayed")

    def test_conflict_after_success_keeps_the_import(self):
        self.assertEqual(self.post().status_code, 201)
        changed = sample_payload()
        changed["round"]["name"] = "Round 4"

        self.assertError(self.post(changed), 409, "idempotency_conflict")
        self.assertEqual(ImportEvent.objects.get().status, ImportEvent.STATUS_IMPORTED)

    def test_interrupted_attempt_is_restarted(self):
        ImportEvent.objects.create(
            idempotency_key=sample_payload()["idempotency_key"],
            status=ImportEvent.STATUS_RECEIVED,
            payload_hash="stale",
        )
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(ImportEvent.objects.get().status, ImportEvent.STATUS_IMPORTED)

    def test_new_key_for_known_feedback_reports_update(self):
        self.assertEqual(self.post().status_code, 201)
        payload = sample_payload()
        payload["idempotency_key"] = "tabbycat-sda:feedback:12345:v2"
        payload["round"]["name"] = "Round 4"

        response = self.post(payload)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "updated")
        self.assertEqual(Feedback.objects.get().round_name, "Round 4")

    def test_begin_rejects_a_different_payload_for_an_imported_key(self):
        self.assertEqual(self.post().status_code, 201)
        with self.assertRaises(PayloadConflictError):
            idempotency.begin(
                ImportEvent, "feedback", sample_payload()["idempotency_key"], {}, "other-hash"
            )


class IdentityTests(ApiTestCase):
    def test_curated_name_is_not_overwritten(self):
        judge = JudgeProfile.objects.create(
            name="Anna Nováková-Kráľová", external_id="judge-42"
        )
        self.assertEqual(self.post().status_code, 201)
        judge.refresh_from_db()
        self.assertEqual(judge.name, "Anna Nováková-Kráľová")

    def test_placeholder_name_is_filled_in(self):
        judge = JudgeProfile.objects.create(name="anna@example.com", primary_email="anna@example.com")
        self.assertEqual(self.post().status_code, 201)
        judge.refresh_from_db()
        self.assertEqual(judge.name, "Anna Nováková")

    def test_assessment_is_only_read_from_the_assessment_question(self):
        assessor = JudgeProfile.objects.create(name="Peter Kováč", external_id="judge-77")
        payload = sample_payload()
        payload["source"] = {"type": "adjudicator", "judge_profile_id": assessor.external_id}
        payload["answers"] = [
            {"question_reference": "mood", "question_text": "Mood", "value": "Pozitívny"},
        ]

        self.assertEqual(self.post(payload).status_code, 201)

        feedback = Feedback.objects.get()
        self.assertEqual(feedback.adjudicator_assessment, "")
        self.assertEqual(feedback.assessment_ineligibility_reason, "missing assessment result")


@override_settings(API_CLIENTS=TEST_API_CLIENTS)
class ActivityTests(ApiTestCase):
    url_name = "api_v1_activity"

    def test_version_1_payload_is_rejected(self):
        payload = sample_activity_payload()
        payload["version"] = 1
        self.assertError(self.post(payload), 400, "validation_error", "version")

    def test_rows_resolving_to_one_judge_are_summed(self):
        payload = sample_activity_payload()
        target = JudgeProfile.objects.get_or_create(name="Peter Kováč", external_id="judge-77")[0]
        JudgeProfileMergeAlias.objects.create(
            source_public_id="00000000-0000-0000-0000-000000000042",
            source_external_id="judge-42",
            target_profile=target,
        )

        response = self.post(payload)

        self.assertEqual(response.status_code, 201, response.content)
        stat = JudgeActivityStat.objects.get()
        self.assertEqual(stat.judge_profile, target)
        self.assertEqual(stat.chair_count, 2)
        self.assertEqual(stat.trainee_count, 3)
        self.assertEqual(stat.total_count, 5)

    def test_negative_count_names_the_row(self):
        payload = sample_activity_payload()
        payload["adjudicators"][1]["chair_count"] = -1
        self.assertError(self.post(payload), 400, "validation_error", "adjudicators[1].chair_count")
        self.assertEqual(
            JudgeActivityImportEvent.objects.get().status, JudgeActivityImportEvent.STATUS_FAILED
        )

    def test_reimport_with_new_key_reports_update(self):
        self.assertEqual(self.post(sample_activity_payload()).status_code, 201)
        payload = sample_activity_payload()
        payload["idempotency_key"] = "tabbycat-sda:adjudicator-activity:262:def:v2"
        response = self.post(payload)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "updated")
        self.assertEqual(response.json()["source_id"], "tournament:262")


class SystemCheckTests(TestCase):
    @override_settings(DEBUG=False, API_CLIENTS=clients(tokens=["short"]))
    def test_short_token_is_an_error(self):
        ids = {message.id for message in run_checks()}
        self.assertIn("registry.E001", ids)

    @override_settings(API_CLIENTS=clients(tokens=[]))
    def test_missing_token_is_a_warning(self):
        ids = {message.id for message in run_checks()}
        self.assertIn("registry.W001", ids)


class MergeKeepsAccountLinkTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("anna", "anna@example.com", "pw-123456789")
        self.source = JudgeProfile.objects.create(name="Anna N.", primary_email="anna@example.com")
        self.target = JudgeProfile.objects.create(name="Anna Nováková")

    def test_claim_moves_to_target(self):
        UserJudgeProfileClaim.objects.create(user=self.user, judge_profile=self.source)

        result = merge_judge_profiles(self.source, self.target)

        self.assertTrue(result.moved_claim)
        claim = UserJudgeProfileClaim.objects.get(user=self.user)
        self.assertEqual(claim.judge_profile, self.target)

    def test_merge_is_blocked_when_both_profiles_are_claimed(self):
        other = get_user_model().objects.create_user("anna2", "a2@example.com", "pw-123456789")
        UserJudgeProfileClaim.objects.create(user=self.user, judge_profile=self.source)
        UserJudgeProfileClaim.objects.create(user=other, judge_profile=self.target)

        with self.assertRaises(MergeBlockedError):
            merge_judge_profiles(self.source, self.target)

        self.assertEqual(UserJudgeProfileClaim.objects.get(user=self.user).judge_profile, self.source)

    def test_claimed_profile_is_not_deletable(self):
        UserJudgeProfileClaim.objects.create(user=self.user, judge_profile=self.source)
        self.assertTrue(judge_delete_blockers(self.source))


@override_settings(API_CLIENTS=TEST_API_CLIENTS)
class ImportLogTests(ApiTestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user("viewer", "v@example.com", "pw-123456789")
        self.staff.user_permissions.add(
            Permission.objects.get(codename="view_importevent"),
            Permission.objects.get(codename="view_judgeprofile"),
        )
        self.client.force_login(self.staff)

    def test_log_lists_feedback_and_activity_events(self):
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(self.post(sample_activity_payload(), url_name="api_v1_activity").status_code, 201)

        response = self.client.get(reverse("import_log_list"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_obj"].paginator.count, 2)
        self.assertContains(response, "Anna Nováková")
        self.assertContains(response, "Slovenská debatná liga")

        only_activity = self.client.get(reverse("import_log_list"), {"kind": "activity"})
        self.assertEqual(only_activity.context["page_obj"].paginator.count, 1)

    def test_judge_list_counts_failed_imports(self):
        self.post(body="{broken", key="k-1")
        self.post(sample_activity_payload() | {"version": 1}, url_name="api_v1_activity")

        response = self.client.get(reverse("judge_list"))

        self.assertEqual(response.context["failed_import_count"], 2)
        self.assertContains(response, "?status=failed")
