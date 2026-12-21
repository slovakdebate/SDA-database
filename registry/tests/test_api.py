import copy
import json
from datetime import date

from django.test import TestCase, override_settings
from django.urls import reverse

from registry.models import (
    ActivityLeague,
    ActivityLeagueSeason,
    ActivitySeasonRegion,
    AssessorAuthorization,
    Feedback,
    FeedbackAnswer,
    ImportEvent,
    JudgeActivityImportEvent,
    JudgeActivityStat,
    JudgeActivityTournament,
    JudgeProfile,
    JudgeProfileMergeAlias,
    Season,
    Tournament,
)
from registry.services import accreditation_summary
from registry.tests.api_helpers import TEST_API_CLIENTS


def sample_payload():
    return {
        "source_system": "tabbycat-sda",
        "feedback_id": 12345,
        "idempotency_key": "tabbycat-sda:feedback:12345:v1",
        "version": 1,
        "created_at": "2026-05-05T12:00:00Z",
        "updated_at": "2026-05-05T12:05:00Z",
        "confirmed_at": "2026-05-05T12:05:00Z",
        "confirmed": True,
        "ignored": False,
        "score": 4.5,
        "tournament": {
            "id": 262,
            "slug": "SS-262",
            "name": "Slovenská debatná liga",
            "short_name": "SDL",
            "league": "SDL",
            "league_slug": "sdl",
        },
        "round": {"seq": 3, "name": "Round 3", "abbreviation": "R3"},
        "debate": {"id": 987},
        "target": {
            "judge_profile_id": "judge-42",
            "local_adjudicator_id": 55,
            "name": "Anna Nováková",
            "email": "anna@example.com",
            "role": "chair",
        },
        "source": {
            "type": "team",
            "local_id": 88,
            "display_name": "Gymnázium 1",
        },
        "answers": [
            {
                "question_reference": "clarity",
                "question_text": "How clear was the adjudicator?",
                "answer_type": "integer",
                "raw_value": 5,
                "value": 5,
            },
            {
                "question_reference": "comment",
                "question_text": "Comment",
                "answer_type": "text",
                "raw_value": "Very useful oral adjudication.",
                "value": "Very useful oral adjudication.",
            },
        ],
    }


def sample_activity_payload():
    return {
        "source_system": "tabbycat-sda",
        "idempotency_key": "tabbycat-sda:adjudicator-activity:262:abc123:v2",
        "version": 2,
        "season": {
            "id": 1,
            "slug": "sdl-2026-2027",
            "name": "SDL 2026/2027",
            "league": "SDL",
            "league_slug": "sdl",
        },
        "tournament": {
            "id": 262,
            "slug": "SS-262",
            "name": "Slovenská debatná liga",
            "short_name": "SDL",
            "season": "2026/2027",
        },
        "break_tournament": {
            "id": 12,
            "counts_for_break": True,
            "frozen_at": "2026-05-14T12:00:00Z",
            "region": {
                "name": "Západ",
                "slug": "zapad",
            },
        },
        "adjudicators": [
            {
                "judge_profile_id": "judge-42",
                "local_adjudicator_id": 55,
                "name": "Anna Nováková",
                "email": "anna@example.com",
                "chair_count": 2,
                "panellist_count": 3,
                "trainee_count": 1,
                "total_count": 999,
            },
            {
                "judge_profile_id": "judge-77",
                "local_adjudicator_id": 77,
                "name": "Peter Kováč",
                "email": "peter@example.com",
                "chair_count": 0,
                "panellist_count": 0,
                "trainee_count": 2,
                "total_count": 999,
            },
        ],
    }


def sample_activity_payload_v2():
    return sample_activity_payload()


@override_settings(API_CLIENTS=TEST_API_CLIENTS)
class TabbycatFeedbackApiTests(TestCase):
    def post_payload(self, payload=None, token="secret-token", idempotency_key=None):
        payload = payload or sample_payload()
        idempotency_key = idempotency_key or payload["idempotency_key"]
        return self.client.post(
            reverse("api_v1_feedback"),
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
            HTTP_IDEMPOTENCY_KEY=idempotency_key,
        )

    def test_feedback_import_does_not_overwrite_staff_season(self):
        staff_season, _ = Season.objects.get_or_create(
            name="2024/2025",
            defaults={"slug": "2024-2025", "starts_on": date(2024, 9, 1), "ends_on": date(2025, 8, 31)},
        )
        payload = sample_payload()
        Tournament.objects.create(
            source_system="tabbycat-sda",
            tabbycat_id=payload["tournament"]["id"],
            slug="x",
            name="X",
            season_ref=staff_season,
        )
        payload["tournament"]["season"] = "2025/2026"

        self.assertEqual(self.post_payload(payload).status_code, 201)

        tournament = Tournament.objects.get()
        self.assertEqual(tournament.season_ref, staff_season)
        self.assertEqual(tournament.season, "2024/2025")
        self.assertEqual(tournament.source_season, "2025/2026")

    def test_valid_payload_is_saved(self):
        response = self.post_payload()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(JudgeProfile.objects.count(), 1)
        self.assertEqual(Tournament.objects.count(), 1)
        self.assertEqual(Feedback.objects.count(), 1)
        self.assertEqual(ImportEvent.objects.count(), 1)

        feedback = Feedback.objects.select_related("judge_profile", "tournament").get()
        self.assertEqual(feedback.source_system, "tabbycat-sda")
        self.assertEqual(feedback.source_feedback_id, "12345")
        self.assertEqual(feedback.judge_profile.name, "Anna Nováková")
        self.assertEqual(feedback.judge_profile.primary_email, "anna@example.com")
        self.assertEqual(feedback.tournament.short_name, "SDL")
        self.assertEqual(feedback.tournament.season, "2025/2026")
        self.assertEqual(feedback.source_display_name, "Gymnázium 1")
        self.assertFalse(hasattr(feedback, "score"))

    def test_feedback_payload_without_judge_profile_id_matches_by_email(self):
        judge = JudgeProfile.objects.create(
            name="Existing Anna",
            primary_email="anna@example.com",
        )
        payload = copy.deepcopy(sample_payload())
        payload["feedback_id"] = 12446
        payload["idempotency_key"] = "tabbycat-sda:feedback:12446:v1"
        payload["target"]["judge_profile_id"] = None

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Feedback.objects.get().judge_profile, judge)
        self.assertEqual(JudgeProfile.objects.count(), 1)

    def test_feedback_payload_without_profile_or_email_uses_local_adjudicator_fallback(self):
        payload = copy.deepcopy(sample_payload())
        payload["feedback_id"] = 12447
        payload["idempotency_key"] = "tabbycat-sda:feedback:12447:v1"
        payload["target"]["judge_profile_id"] = None
        payload["target"]["email"] = ""

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        judge = Feedback.objects.get().judge_profile
        self.assertEqual(judge.external_id, "tabbycat-sda:adjudicator:55")
        self.assertEqual(judge.name, "Anna Nováková")

    def test_import_reactivates_inactive_target_judge(self):
        judge = JudgeProfile.objects.create(
            name="Inactive Anna",
            primary_email="anna@example.com",
            external_id="judge-42",
            active=False,
        )

        response = self.post_payload()

        self.assertEqual(response.status_code, 201)
        judge.refresh_from_db()
        self.assertTrue(judge.active)
        self.assertEqual(judge.last_activity_at.date().isoformat(), "2026-05-05")

    def test_import_reactivates_inactive_source_judge_for_assessment(self):
        assessor = JudgeProfile.objects.create(
            name="Peter Kováč",
            primary_email="peter@example.com",
            external_id="judge-77",
            accreditation_level=2,
            active=False,
        )
        AssessorAuthorization.objects.create(judge_profile=assessor, target_level=1)
        payload = sample_payload()
        payload["feedback_id"] = 334
        payload["idempotency_key"] = "tabbycat-sda:feedback:334:v1"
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

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        assessor.refresh_from_db()
        self.assertTrue(assessor.active)
        self.assertEqual(assessor.last_activity_at.date().isoformat(), "2026-05-05")

    def test_ignored_team_feedback_does_not_reactivate_or_update_activity(self):
        judge = JudgeProfile.objects.create(
            name="Ignored Anna",
            primary_email="anna@example.com",
            external_id="judge-42",
            active=False,
        )
        payload = sample_payload()
        payload["feedback_id"] = 335
        payload["idempotency_key"] = "tabbycat-sda:feedback:335:v1"
        payload["ignored"] = True

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        judge.refresh_from_db()
        self.assertFalse(judge.active)
        self.assertIsNone(judge.last_activity_at)

    def test_ignored_adjudicator_assessment_reactivates_judges(self):
        target = JudgeProfile.objects.create(
            name="Ignored Assessment Target",
            primary_email="anna@example.com",
            external_id="judge-42",
            active=False,
        )
        assessor = JudgeProfile.objects.create(
            name="Ignored Assessment Assessor",
            primary_email="peter@example.com",
            external_id="judge-77",
            active=False,
        )
        payload = sample_payload()
        payload["feedback_id"] = 336
        payload["idempotency_key"] = "tabbycat-sda:feedback:336:v1"
        payload["ignored"] = True
        payload["source"] = {
            "type": "adjudicator",
            "local_id": 77,
            "display_name": "Ignored Assessment Assessor",
            "judge_profile_id": "judge-77",
            "email": "peter@example.com",
        }
        payload["answers"] = [
            {
                "question_reference": "assessment",
                "question_text": "Aký je výsledok posudku?",
                "answer_type": "choice",
                "raw_value": "Negatívny",
                "value": "Negatívny",
            }
        ]

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        target.refresh_from_db()
        assessor.refresh_from_db()
        self.assertTrue(target.active)
        self.assertTrue(assessor.active)
        self.assertEqual(target.last_activity_at.date().isoformat(), "2026-05-05")
        self.assertEqual(assessor.last_activity_at.date().isoformat(), "2026-05-05")

    def test_repeated_payload_does_not_create_duplicate_feedback(self):
        first = self.post_payload()
        second = self.post_payload()

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(Feedback.objects.count(), 1)
        self.assertEqual(FeedbackAnswer.objects.count(), 2)
        self.assertEqual(ImportEvent.objects.count(), 1)
        self.assertEqual(ImportEvent.objects.get().status, ImportEvent.STATUS_REPLAYED)

    def test_bad_token_returns_401_and_does_not_store_payload(self):
        response = self.post_payload(token="wrong")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(Feedback.objects.count(), 0)
        self.assertEqual(ImportEvent.objects.count(), 0)

    def test_ignored_feedback_is_saved_as_ignored(self):
        payload = sample_payload()
        payload["feedback_id"] = 222
        payload["idempotency_key"] = "tabbycat-sda:feedback:222:v1"
        payload["ignored"] = True

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        self.assertTrue(Feedback.objects.get().ignored)

    def test_non_ignored_import_updates_target_activity_timestamp(self):
        response = self.post_payload()

        self.assertEqual(response.status_code, 201)
        judge = JudgeProfile.objects.get(external_id="judge-42")
        self.assertIsNotNone(judge.last_activity_at)
        self.assertEqual(judge.last_activity_at.date().isoformat(), "2026-05-05")

    def test_answers_are_saved(self):
        response = self.post_payload()

        self.assertEqual(response.status_code, 201)
        answers = {
            answer.question_reference: answer.normalized_value
            for answer in FeedbackAnswer.objects.all()
        }
        self.assertEqual(answers["clarity"], 5)
        self.assertEqual(answers["comment"], "Very useful oral adjudication.")

    def test_feedback_import_stores_tournament_league(self):
        payload = sample_payload()
        payload["feedback_id"] = 337
        payload["idempotency_key"] = "tabbycat-sda:feedback:337:v1"
        payload["tournament"]["league"] = "JDL 1. kat"
        payload["tournament"]["league_slug"] = "jdl-1-kat"

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Tournament.objects.get().league_format, "JDL 1. kat")

    def test_adjudicator_assessment_and_source_judge_are_saved(self):
        assessor = JudgeProfile.objects.create(
            name="Peter Kováč",
            primary_email="peter@example.com",
            external_id="judge-77",
            accreditation_level=2,
        )
        AssessorAuthorization.objects.create(judge_profile=assessor, target_level=1)
        payload = sample_payload()
        payload["feedback_id"] = 333
        payload["idempotency_key"] = "tabbycat-sda:feedback:333:v1"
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

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        feedback = Feedback.objects.select_related("source_judge_profile").get()
        self.assertEqual(feedback.source_type, Feedback.SOURCE_ADJUDICATOR)
        self.assertEqual(feedback.adjudicator_assessment, Feedback.ASSESSMENT_POSITIVE)
        self.assertIsNotNone(feedback.source_judge_profile)
        self.assertEqual(feedback.source_judge_profile.name, "Peter Kováč")
        self.assertEqual(feedback.assessor_accreditation_level, 2)
        self.assertEqual(feedback.assessment_target_level, 1)
        self.assertTrue(feedback.assessment_counts_toward_accreditation)
        self.assertEqual(
            feedback.assessment_expires_at.date().isoformat(), "2027-05-05"
        )

    def test_payload_is_sanitized_before_storage(self):
        payload = sample_payload()
        payload["ip_address"] = "203.0.113.9"
        payload["private_url"] = "https://tabbycat.example/admin/private"
        payload["authorization"] = "Bearer should-not-be-stored"
        payload["secret_token"] = "should-not-be-stored"
        payload["target"]["admin_user"] = "internal-admin"
        payload["target"]["password"] = "should-not-be-stored"
        payload["source"]["private_url"] = "https://tabbycat.example/source/private"
        payload["answers"][1]["value"] = "https://tabbycat.example/private/comment"
        payload["answers"][1]["raw_value"] = "https://tabbycat.example/private/comment"
        payload["unexpected_private_note"] = "drop me"

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        stored_event = json.dumps(ImportEvent.objects.get().received_payload)
        stored_answers = json.dumps(
            list(FeedbackAnswer.objects.values_list("raw_value", "normalized_value"))
        )
        self.assertNotIn("203.0.113.9", stored_event)
        self.assertNotIn("private_url", stored_event)
        self.assertNotIn("internal-admin", stored_event)
        self.assertNotIn("should-not-be-stored", stored_event)
        self.assertNotIn("unexpected_private_note", stored_event)
        self.assertNotIn("tabbycat.example", stored_event)
        self.assertNotIn("tabbycat.example", stored_answers)

    def test_malformed_payload_returns_400_not_500(self):
        payload = sample_payload()
        payload["version"] = "not-an-integer"

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Feedback.objects.exists())
        self.assertEqual(ImportEvent.objects.get().status, ImportEvent.STATUS_FAILED)

    def test_duplicate_answer_reference_returns_400(self):
        payload = sample_payload()
        payload["answers"][1]["question_reference"] = "clarity"

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Feedback.objects.exists())
        self.assertEqual(ImportEvent.objects.get().status, ImportEvent.STATUS_FAILED)

    def test_idempotency_conflict_preserves_original_import_status(self):
        self.assertEqual(self.post_payload().status_code, 201)
        event = ImportEvent.objects.get()
        self.assertEqual(event.status, ImportEvent.STATUS_IMPORTED)

        payload = sample_payload()
        payload["confirmed"] = False
        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 409)
        event.refresh_from_db()
        self.assertEqual(event.status, ImportEvent.STATUS_IMPORTED)

    def test_same_source_feedback_id_with_new_idempotency_key_updates_feedback(self):
        self.post_payload()
        payload = copy.deepcopy(sample_payload())
        payload["idempotency_key"] = "tabbycat-sda:feedback:12345:v2"
        payload["updated_at"] = "2026-05-05T13:05:00Z"
        payload["score"] = 5

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Feedback.objects.count(), 1)
        self.assertFalse(hasattr(Feedback.objects.get(), "score"))
        self.assertEqual(ImportEvent.objects.count(), 2)

    def test_neutral_assessment_does_not_affect_positive_ratio(self):
        assessor = JudgeProfile.objects.create(
            name="Peter Kováč",
            primary_email="peter@example.com",
            external_id="judge-77",
            accreditation_level=2,
        )
        AssessorAuthorization.objects.create(judge_profile=assessor, target_level=1)
        payload = sample_payload()
        payload["feedback_id"] = 444
        payload["idempotency_key"] = "tabbycat-sda:feedback:444:v1"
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
                "raw_value": "Neutrálny",
                "value": "Neutrálny",
            }
        ]

        self.post_payload(payload)

        feedback = Feedback.objects.get()
        self.assertFalse(feedback.assessment_counts_toward_accreditation)
        self.assertEqual(feedback.assessment_ineligibility_reason, "neutral assessment")
        summary = accreditation_summary(feedback.judge_profile)
        self.assertEqual(summary["positive_count"], 0)
        self.assertEqual(summary["ratio"], 0)

    def assessment_payload(self, feedback_id, source):
        payload = copy.deepcopy(sample_payload())
        payload["feedback_id"] = feedback_id
        payload["idempotency_key"] = f"tabbycat-sda:feedback:{feedback_id}:v1"
        payload["source"] = source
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

    def test_assessor_with_local_id_matches_existing_profile_by_email(self):
        assessor = JudgeProfile.objects.create(
            name="Peter Kováč",
            primary_email="peter@example.com",
            accreditation_level=2,
        )
        AssessorAuthorization.objects.create(judge_profile=assessor, target_level=1)
        payload = self.assessment_payload(
            901,
            {
                "type": "adjudicator",
                "local_id": 77,
                "display_name": "Peter Kováč",
                "email": "Peter@Example.com",
            },
        )

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        feedback = Feedback.objects.get()
        self.assertEqual(feedback.source_judge_profile, assessor)
        self.assertTrue(feedback.assessment_counts_toward_accreditation)
        self.assertEqual(JudgeProfile.objects.filter(primary_email__iexact="peter@example.com").count(), 1)

    def test_assessor_with_unknown_profile_id_matches_existing_profile_by_email(self):
        assessor = JudgeProfile.objects.create(
            name="Peter Kováč",
            primary_email="peter@example.com",
            accreditation_level=2,
        )
        AssessorAuthorization.objects.create(judge_profile=assessor, target_level=1)
        payload = self.assessment_payload(
            902,
            {
                "type": "adjudicator",
                "local_id": 77,
                "display_name": "Peter Kováč",
                "judge_profile_id": "new-tabbycat-id",
                "email": "peter@example.com",
            },
        )

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        feedback = Feedback.objects.get()
        self.assertEqual(feedback.source_judge_profile, assessor)
        self.assertTrue(feedback.assessment_counts_toward_accreditation)
        assessor.refresh_from_db()
        self.assertEqual(assessor.external_id, "new-tabbycat-id")

    def test_target_with_unknown_profile_id_matches_existing_profile_by_email(self):
        judge = JudgeProfile.objects.create(
            name="Anna Nováková",
            primary_email="anna@example.com",
            accreditation_level=1,
        )

        response = self.post_payload()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Feedback.objects.get().judge_profile, judge)
        self.assertEqual(JudgeProfile.objects.count(), 1)


@override_settings(API_CLIENTS=TEST_API_CLIENTS)
class TabbycatAdjudicatorStatsApiTests(TestCase):
    def post_payload(self, payload=None, token="secret-token", idempotency_key=None):
        payload = payload or sample_activity_payload()
        idempotency_key = idempotency_key or payload["idempotency_key"]
        return self.client.post(
            reverse("api_v1_activity"),
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
            HTTP_IDEMPOTENCY_KEY=idempotency_key,
        )

    def test_valid_payload_replaces_tournament_snapshot_and_updates_activity(self):
        response = self.post_payload()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(JudgeActivityTournament.objects.count(), 1)
        self.assertEqual(JudgeActivityStat.objects.count(), 2)
        self.assertEqual(JudgeActivityImportEvent.objects.count(), 1)

        anna = JudgeProfile.objects.get(external_id="judge-42")
        peter = JudgeProfile.objects.get(external_id="judge-77")
        self.assertEqual(anna.last_activity_at.date().isoformat(), "2026-05-14")
        self.assertEqual(peter.last_activity_at.date().isoformat(), "2026-05-14")

        anna_stat = JudgeActivityStat.objects.get(judge_profile=anna)
        peter_stat = JudgeActivityStat.objects.get(judge_profile=peter)
        self.assertEqual(anna_stat.chair_count, 2)
        self.assertEqual(anna_stat.panellist_count, 3)
        self.assertEqual(anna_stat.trainee_count, 1)
        self.assertEqual(anna_stat.total_count, 5)
        self.assertEqual(peter_stat.trainee_count, 2)
        self.assertEqual(peter_stat.total_count, 0)
        self.assertEqual(JudgeActivityTournament.objects.get().tournament.season, "2026/2027")

    def test_activity_import_links_tournament_and_fills_league(self):
        sdl = ActivityLeague.objects.get(slug="sdl")
        league_season = ActivityLeagueSeason.objects.create(
            league=sdl, name="2026/2027", slug="sdl-2026-2027"
        )
        region = ActivitySeasonRegion.objects.create(
            season=league_season, name="Západ", slug="zapad"
        )
        feedback_payload = sample_payload()
        feedback_payload["tournament"]["season"] = "2026/2027"
        response = self.client.post(
            reverse("api_v1_feedback"),
            data=json.dumps(feedback_payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer secret-token",
            HTTP_IDEMPOTENCY_KEY=feedback_payload["idempotency_key"],
        )
        self.assertEqual(response.status_code, 201)
        tournament = Tournament.objects.get()
        self.assertEqual(tournament.season, "2026/2027")
        self.assertIsNone(tournament.league_season)

        self.assertEqual(self.post_payload().status_code, 201)

        tournament.refresh_from_db()
        self.assertEqual(Tournament.objects.count(), 1)
        self.assertEqual(JudgeActivityTournament.objects.get().tournament, tournament)
        self.assertEqual(tournament.league_season, league_season)
        self.assertEqual(tournament.region, region)

    def test_v2_activity_payload_is_keyed_by_source_tournament_not_break_tournament(self):
        payload = sample_activity_payload_v2()

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        activity_tournament = JudgeActivityTournament.objects.get()
        self.assertEqual(activity_tournament.source_season_id, "tournament")
        self.assertEqual(activity_tournament.source_break_tournament_id, "tournament:262")
        self.assertEqual(activity_tournament.source_tournament_id, 262)

    def test_v2_activity_payload_without_break_metadata_imports(self):
        payload = sample_activity_payload_v2()
        payload["season"] = None
        payload["break_tournament"] = None
        payload["tournament"]["league"] = None
        payload["tournament"]["league_slug"] = None
        payload["tournament"]["season"] = None

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        activity_tournament = JudgeActivityTournament.objects.get()
        self.assertEqual(activity_tournament.source_season_id, "tournament")
        self.assertEqual(activity_tournament.source_break_tournament_id, "tournament:262")
        self.assertIsNone(activity_tournament.tournament.league_season)
        self.assertIsNone(activity_tournament.tournament.region)
        self.assertEqual(JudgeActivityStat.objects.count(), 2)

    def test_v2_reimport_replaces_same_tournament_even_if_break_metadata_changes(self):
        first_payload = sample_activity_payload_v2()
        second_payload = sample_activity_payload_v2()
        second_payload["idempotency_key"] = "tabbycat-sda:adjudicator-activity:262:def456:v2"
        second_payload["season"]["id"] = 99
        second_payload["break_tournament"]["id"] = 88
        second_payload["adjudicators"] = [
            {
                "judge_profile_id": "judge-42",
                "local_adjudicator_id": 55,
                "name": "Anna Nováková",
                "email": "anna@example.com",
                "chair_count": 1,
                "panellist_count": 0,
                "trainee_count": 0,
                "total_count": 1,
            }
        ]

        self.assertEqual(self.post_payload(first_payload).status_code, 201)
        self.assertEqual(self.post_payload(second_payload).status_code, 201)

        self.assertEqual(JudgeActivityTournament.objects.count(), 1)
        self.assertEqual(JudgeActivityStat.objects.count(), 1)
        self.assertEqual(JudgeActivityStat.objects.get().chair_count, 1)

    def test_v2_import_reuses_existing_v1_tournament_for_same_source_tournament(self):
        # Rows created by the retired version-1 payload were keyed by the
        # season and break-tournament IDs.
        legacy = JudgeActivityTournament.objects.create(
            source_system="tabbycat-sda",
            source_season_id="1",
            source_break_tournament_id="12",
            source_tournament_id=262,
            tournament=Tournament.objects.create(
                source_system="tabbycat-sda", tabbycat_id=262, slug="sdl", name="Slovenská debatná liga"
            ),
            tournament_name="Slovenská debatná liga",
        )
        JudgeActivityStat.objects.create(
            activity_tournament=legacy,
            judge_profile=JudgeProfile.objects.create(name="Old Row"),
            chair_count=9,
        )
        new_payload = sample_activity_payload_v2()
        new_payload["adjudicators"] = [
            {
                "judge_profile_id": "judge-42",
                "local_adjudicator_id": 55,
                "name": "Anna Nováková",
                "email": "anna@example.com",
                "chair_count": 4,
                "panellist_count": 0,
                "trainee_count": 0,
                "total_count": 4,
            }
        ]

        self.assertEqual(self.post_payload(new_payload).status_code, 201)

        activity_tournament = JudgeActivityTournament.objects.get()
        self.assertEqual(activity_tournament.pk, legacy.pk)
        self.assertEqual(activity_tournament.source_season_id, "tournament")
        self.assertEqual(activity_tournament.source_break_tournament_id, "tournament:262")
        self.assertEqual(JudgeActivityStat.objects.count(), 1)
        self.assertEqual(JudgeActivityStat.objects.get().chair_count, 4)

    def test_activity_import_attaches_known_managed_league_season_and_region(self):
        sdl = ActivityLeague.objects.get(slug="sdl")
        season = ActivityLeagueSeason.objects.create(
            league=sdl,
            name="2026/2027",
            slug="sdl-2026-2027",
        )
        region = ActivitySeasonRegion.objects.create(
            season=season,
            name="Západ",
            slug="zapad",
        )

        response = self.post_payload()

        self.assertEqual(response.status_code, 201)
        activity_tournament = JudgeActivityTournament.objects.get()
        self.assertEqual(activity_tournament.tournament.league_season, season)
        self.assertEqual(activity_tournament.tournament.region, region)

    def test_activity_import_still_attaches_season_when_region_is_missing(self):
        sdl = ActivityLeague.objects.get(slug="sdl")
        season = ActivityLeagueSeason.objects.create(
            league=sdl,
            name="2026/2027",
            slug="sdl-2026-2027",
        )
        payload = copy.deepcopy(sample_activity_payload())
        payload["break_tournament"].pop("region", None)

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        activity_tournament = JudgeActivityTournament.objects.get()
        self.assertEqual(activity_tournament.tournament.league_season, season)
        self.assertIsNone(activity_tournament.tournament.region)

    def test_activity_import_matches_managed_league_by_slug_before_name(self):
        sdl = ActivityLeague.objects.get(slug="sdl")
        sdl.name = "Slovenská debatná liga"
        sdl.save(update_fields=["name", "updated_at"])
        season = ActivityLeagueSeason.objects.create(
            league=sdl,
            name="2026/2027",
            slug="sdl-2026-2027",
        )
        payload = copy.deepcopy(sample_activity_payload())
        payload["season"]["league"] = "Different incoming league name"
        payload["season"]["league_slug"] = "sdl"

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(JudgeActivityTournament.objects.get().tournament.league_season, season)

    def test_activity_import_uses_legacy_jdl_alias(self):
        jdl2 = ActivityLeague.objects.get(slug="jdl-2-kat")
        season = ActivityLeagueSeason.objects.create(
            league=jdl2,
            name="2026/2027",
            slug="jdl-2-kat-2026-2027",
        )
        payload = copy.deepcopy(sample_activity_payload())
        payload["season"]["slug"] = "jdl-2026-2027"
        payload["season"]["name"] = "JDL 2026/2027"
        payload["season"]["league"] = "JDL"
        payload["season"].pop("league_slug", None)

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(JudgeActivityTournament.objects.get().tournament.league_season, season)

    def test_activity_import_uses_merge_alias_instead_of_creating_duplicate(self):
        target = JudgeProfile.objects.create(
            name="Anna Canonical",
            primary_email="anna.canonical@example.com",
        )
        JudgeProfileMergeAlias.objects.create(
            target_profile=target,
            source_public_id="11111111-1111-1111-1111-111111111111",
            source_name="Anna Nováková",
            source_primary_email="anna@example.com",
            source_email_keys=["anna@example.com"],
            source_external_id="judge-42",
        )

        response = self.post_payload()

        self.assertEqual(response.status_code, 201)
        target.refresh_from_db()
        self.assertEqual(target.external_id, "judge-42")
        self.assertTrue(JudgeActivityStat.objects.filter(judge_profile=target).exists())
        self.assertEqual(JudgeProfile.objects.count(), 2)

    def test_reimport_does_not_overwrite_manual_activity_season(self):
        self.assertEqual(self.post_payload().status_code, 201)
        tournament = JudgeActivityTournament.objects.get().tournament
        tournament.season_ref = Season.objects.for_name("2020/2021")
        tournament.save()

        payload = copy.deepcopy(sample_activity_payload())
        payload["idempotency_key"] = "tabbycat-sda:adjudicator-stats:1:12:manual-season:v1"
        payload["tournament"]["season"] = "2021/2022"
        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        tournament.refresh_from_db()
        self.assertEqual(tournament.season, "2020/2021")

    def test_reimport_after_league_season_rename_keeps_the_new_season(self):
        league, _ = ActivityLeague.objects.get_or_create(name="SDL", defaults={"slug": "sdl"})
        league_season = ActivityLeagueSeason.objects.create(
            league=league, name="2026/2027", slug="sdl-2026-2027"
        )
        self.assertEqual(self.post_payload().status_code, 201)
        tournament = Tournament.objects.get()
        self.assertEqual(tournament.league_season, league_season)
        league_season.name = "2025/2026"
        league_season.save()

        payload = copy.deepcopy(sample_activity_payload())
        payload["idempotency_key"] = "tabbycat-sda:adjudicator-stats:1:12:renamed:v1"
        self.assertEqual(self.post_payload(payload).status_code, 201)

        tournament.refresh_from_db()
        self.assertEqual((tournament.season_ref.name, tournament.season), ("2025/2026", "2025/2026"))
        self.assertEqual(tournament.league_season, league_season)

    def test_repeated_payload_does_not_create_duplicate_activity_stats(self):
        first = self.post_payload()
        second = self.post_payload()

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(JudgeActivityTournament.objects.count(), 1)
        self.assertEqual(JudgeActivityStat.objects.count(), 2)
        self.assertEqual(JudgeActivityImportEvent.objects.count(), 1)
        self.assertEqual(
            JudgeActivityImportEvent.objects.get().status,
            JudgeActivityImportEvent.STATUS_REPLAYED,
        )

    def test_same_tournament_new_idempotency_key_replaces_old_rows(self):
        self.assertEqual(self.post_payload().status_code, 201)
        payload = copy.deepcopy(sample_activity_payload())
        payload["idempotency_key"] = "tabbycat-sda:adjudicator-stats:1:12:def456:v1"
        payload["adjudicators"] = [
            {
                "judge_profile_id": "judge-42",
                "local_adjudicator_id": 55,
                "name": "Anna Nováková",
                "email": "anna@example.com",
                "chair_count": 1,
                "panellist_count": 0,
                "trainee_count": 0,
                "total_count": 1,
            }
        ]

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(JudgeActivityTournament.objects.count(), 1)
        self.assertEqual(JudgeActivityStat.objects.count(), 1)
        self.assertEqual(JudgeActivityStat.objects.get().total_count, 1)
        self.assertEqual(JudgeActivityImportEvent.objects.count(), 2)

    def test_idempotency_conflict_returns_409(self):
        self.assertEqual(self.post_payload().status_code, 201)
        payload = copy.deepcopy(sample_activity_payload())
        payload["adjudicators"][0]["chair_count"] = 9

        response = self.post_payload(payload)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(JudgeActivityStat.objects.get(source_judge_profile_id="judge-42").chair_count, 2)

    def test_bad_token_returns_401_and_does_not_store_payload(self):
        response = self.post_payload(token="wrong")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(JudgeActivityTournament.objects.count(), 0)
        self.assertEqual(JudgeActivityImportEvent.objects.count(), 0)
