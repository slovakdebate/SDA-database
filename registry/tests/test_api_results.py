"""POST /api/v1/results/ against the sender's example payload."""

import copy
import gzip
import json
from datetime import date
from pathlib import Path
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from registry.models import (
    Season,
    BreakResult,
    Debate,
    DebateAdjudication,
    JudgeProfile,
    Person,
    ResultsImportEvent,
    Round,
    SpeakerStanding,
    Speech,
    Team,
    TeamMember,
    TeamStanding,
    Tournament,
    TournamentAdjudicator,
)
from registry.tests.api_helpers import TEST_API_CLIENTS, TEST_API_TOKEN

FIXTURE = Path(__file__).parent / "fixtures" / "results_payload_example.json"


def example_payload():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@override_settings(API_CLIENTS=TEST_API_CLIENTS)
class ResultsApiTests(TestCase):
    def post(self, payload, *, key=None, gzip_body=False, url_name="api_v1_results", token=TEST_API_TOKEN):
        key = key or payload.get("idempotency_key") or "results-key-1"
        payload = dict(payload, idempotency_key=key)
        body = json.dumps(payload).encode("utf-8")
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}", "HTTP_IDEMPOTENCY_KEY": key}
        if gzip_body:
            body = gzip.compress(body)
            headers["HTTP_CONTENT_ENCODING"] = "gzip"
        return self.client.post(
            reverse(url_name), data=body, content_type="application/json", **headers
        )

    def test_example_snapshot_is_stored(self):
        payload = example_payload()

        response = self.post(payload)

        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body["status"], "imported")
        tournament = Tournament.objects.get(source_system="tabbycat-sda", tabbycat_id=payload["tournament"]["id"])
        self.assertEqual(body["source_id"], f"tournament:{tournament.tabbycat_id}")
        self.assertEqual(tournament.season, "2026/2027")
        self.assertEqual(tournament.format["speakers_per_team"], 3)
        self.assertEqual(str(tournament.starts_on), "2026-11-21")
        self.assertEqual(tournament.break_tournament["region"]["name"], "Západ")
        self.assertTrue(tournament.has_results)

        self.assertEqual(Team.objects.filter(tournament=tournament).count(), len(payload["teams"]))
        speaker_count = sum(len(team["speakers"]) for team in payload["teams"])
        self.assertEqual(TeamMember.objects.filter(tournament=tournament).count(), speaker_count)
        self.assertEqual(Debate.objects.filter(tournament=tournament).count(), len(payload["debates"]))
        self.assertEqual(
            Speech.objects.filter(tournament=tournament).count(),
            sum(len(side["speakers"]) for debate in payload["debates"] for side in debate["teams"]),
        )
        self.assertEqual(
            DebateAdjudication.objects.filter(tournament=tournament).count(),
            sum(len(debate["adjudicators"]) for debate in payload["debates"]),
        )
        self.assertEqual(TeamStanding.objects.filter(tournament=tournament).count(), len(payload["team_standings"]))
        self.assertEqual(SpeakerStanding.objects.filter(tournament=tournament).count(), len(payload["speaker_standings"]))
        self.assertEqual(BreakResult.objects.filter(tournament=tournament).count(), len(payload["breaks"]))
        self.assertTrue(
            Round.objects.filter(tournament=tournament, stage=Round.STAGE_ELIMINATION).exists()
        )

        # Every speaker is a Person; adjudicators are judges.
        self.assertTrue(TeamMember.objects.filter(anonymous=True).exists())
        self.assertEqual(
            Person.objects.filter(team_memberships__tournament=tournament).distinct().count(),
            speaker_count,
        )
        for adjudicator in TournamentAdjudicator.objects.filter(tournament=tournament):
            self.assertTrue(hasattr(adjudicator.person, "judge_profile"))

    def test_reply_and_ghost_speeches_and_scores_are_kept(self):
        self.assertEqual(self.post(example_payload()).status_code, 201)
        self.assertTrue(Speech.objects.filter(reply=True).exists())
        speech = Speech.objects.filter(criteria__isnull=False).exclude(criteria=[]).first()
        self.assertEqual(set(speech.criteria[0]), {"name", "score"})
        reply_tab = SpeakerStanding.objects.filter(kind=SpeakerStanding.KIND_REPLY).first()
        self.assertIn("replies_avg", reply_tab.metrics)

    def test_existing_judge_who_debates_is_recognised_by_email(self):
        payload = example_payload()
        email = payload["teams"][0]["speakers"][0]["email"]
        judge = JudgeProfile.objects.create(name="Someone Else", primary_email=email)

        self.assertEqual(self.post(payload).status_code, 201)

        member = TeamMember.objects.get(source_id=payload["teams"][0]["speakers"][0]["id"])
        self.assertEqual(member.person, judge.person)

    def test_replay_writes_nothing(self):
        payload = example_payload()
        self.assertEqual(self.post(payload).status_code, 201)
        speeches = Speech.objects.count()

        response = self.post(payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "replayed")
        self.assertEqual(Speech.objects.count(), speeches)

    def test_corrected_snapshot_replaces_the_old_one(self):
        first = example_payload()
        self.assertEqual(self.post(first, key="results-A").status_code, 201)
        people_before = set(TeamMember.objects.values_list("source_id", "person_id"))

        corrected = copy.deepcopy(first)
        corrected["debates"][0]["teams"][0]["speakers"][0]["score"] = 99.25
        response = self.post(corrected, key="results-B")

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "updated")
        self.assertEqual(Debate.objects.count(), len(first["debates"]))
        self.assertTrue(Speech.objects.filter(score=99.25).exists())
        self.assertEqual(set(TeamMember.objects.values_list("source_id", "person_id")), people_before)

    def test_reverted_correction_is_applied_again(self):
        original = example_payload()
        corrected = copy.deepcopy(original)
        corrected["debates"][0]["teams"][0]["speakers"][0]["score"] = 99.25

        self.assertEqual(self.post(original, key="results-A").status_code, 201)
        self.assertEqual(self.post(corrected, key="results-B").status_code, 201)
        response = self.post(original, key="results-A")

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "updated")
        self.assertFalse(Speech.objects.filter(score=99.25).exists())
        self.assertEqual(Tournament.objects.get().results_idempotency_key, "results-A")

    def test_broken_reference_rejects_the_whole_snapshot(self):
        payload = example_payload()
        payload["debates"][0]["teams"][0]["team_id"] = 999999

        response = self.post(payload)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["field"], "debates[0].teams[0].team_id")
        self.assertFalse(Team.objects.exists())
        self.assertFalse(Person.objects.filter(team_memberships__isnull=False).exists())
        self.assertEqual(ResultsImportEvent.objects.get().status, ResultsImportEvent.STATUS_FAILED)

    def test_unsupported_version_is_rejected(self):
        payload = example_payload()
        payload["version"] = 2
        response = self.post(payload)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["field"], "version")

    def test_import_log_keeps_no_personal_data(self):
        self.assertEqual(self.post(example_payload()).status_code, 201)
        stored = json.dumps(ResultsImportEvent.objects.get().received_payload)
        self.assertNotIn("@", stored)
        self.assertNotIn("Speaker A1", stored)
        self.assertIn('"counts"', stored)

    def test_gzip_body_is_accepted(self):
        response = self.post(example_payload(), gzip_body=True)
        self.assertEqual(response.status_code, 201, response.content)

    def test_gzip_bomb_is_refused(self):
        with mock.patch("registry.api.views.MAX_DECOMPRESSED_BYTES", 1000):
            response = self.post(example_payload(), gzip_body=True)
        self.assertEqual(response.status_code, 413)

    def test_gzip_is_only_for_results(self):
        response = self.post(example_payload(), gzip_body=True, url_name="api_v1_feedback")
        self.assertEqual(response.status_code, 415)

    @override_settings(
        API_CLIENTS={
            "tabbycat": {
                "tokens": [TEST_API_TOKEN],
                "scopes": {"feedback:write", "activity:write"},
                "source_system": "tabbycat-sda",
            }
        }
    )
    def test_results_need_their_own_scope(self):
        response = self.post(example_payload())
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "forbidden_scope")


@override_settings(API_CLIENTS=TEST_API_CLIENTS)
class TournamentSeasonTests(TestCase):
    """A results import never invents a season from the export date."""

    post = ResultsApiTests.post

    def payload_without_dates(self):
        payload = example_payload()
        payload["tournament"].update(
            {"season": None, "starts_on": None, "ends_on": None, "league": None, "league_slug": None}
        )
        payload["generated_at"] = "2026-11-20T18:00:00Z"
        for round_ in payload["rounds"]:
            round_["starts_at"] = None
        return payload

    def test_results_import_does_not_overwrite_staff_season(self):
        payload = example_payload()
        staff_season, _ = Season.objects.get_or_create(
            name="2024/2025",
            defaults={"slug": "2024-2025", "starts_on": date(2024, 9, 1), "ends_on": date(2025, 8, 31)},
        )
        Tournament.objects.create(
            source_system="tabbycat-sda",
            tabbycat_id=payload["tournament"]["id"],
            slug="zc263",
            name="Old",
            season_ref=staff_season,
        )
        payload["tournament"]["season"] = "2025/2026"

        self.assertEqual(self.post(payload).status_code, 201)

        tournament = Tournament.objects.get(tabbycat_id=payload["tournament"]["id"])
        self.assertEqual(tournament.season_ref, staff_season)
        self.assertEqual(tournament.season, "2024/2025")
        self.assertEqual(tournament.source_season, "2025/2026")

    def test_season_known_from_feedback_is_kept(self):
        payload = self.payload_without_dates()
        Tournament.objects.create(
            source_system="tabbycat-sda",
            tabbycat_id=payload["tournament"]["id"],
            slug="zc263",
            name="Old",
            season="2025/2026",
            league_format="JDL",
        )

        self.assertEqual(self.post(payload).status_code, 201)

        tournament = Tournament.objects.get(tabbycat_id=payload["tournament"]["id"])
        self.assertEqual(tournament.season, "2025/2026")
        self.assertEqual(tournament.league_format, "JDL")

    def test_season_comes_from_round_dates_not_export_date(self):
        payload = self.payload_without_dates()
        payload["rounds"][0]["starts_at"] = "2026-05-23T08:00:00Z"

        self.assertEqual(self.post(payload).status_code, 201)

        self.assertEqual(Tournament.objects.get().season, "2025/2026")

    def test_no_dates_at_all_leaves_season_empty(self):
        self.assertEqual(self.post(self.payload_without_dates()).status_code, 201)
        self.assertEqual(Tournament.objects.get().season, "")
