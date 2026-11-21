"""The results import must stay fast: bulk person matching and bulk inserts.

Heroku cuts requests at 30 seconds; a real tournament import once timed out
while saving rows one by one.
"""

import copy

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from registry.api.ingest import results
from registry.models import Person, PersonEmail, PersonIdentifier, TeamMember
from registry.people import merge_persons, resolve_people_bulk
from registry.tests.test_api_results import example_payload

KIND = PersonIdentifier.KIND_SPEAKER
SOURCE = "tabbycat-sda"


class ResolvePeopleBulkTests(TestCase):
    def resolve(self, rows):
        return resolve_people_bulk(source_system=SOURCE, kind=KIND, rows=rows)

    def test_known_identifier_wins(self):
        person = Person.objects.create(name="Eva Nová")
        PersonIdentifier.objects.create(source_system=SOURCE, kind=KIND, value="7", person=person)
        self.assertEqual(self.resolve([(7, "Iné Meno", "")])["7"], person)

    def test_unique_email_then_unique_name(self):
        by_email = Person.objects.create(name="Adam Malý")
        PersonEmail.objects.create(person=by_email, email="adam@example.test")
        by_name = Person.objects.create(name="Ľudmila Šťastná")
        people = self.resolve([(1, "Adam M.", "ADAM@example.test"), (2, "Ludmila Stastna", "")])
        self.assertEqual(people["1"], by_email)
        self.assertEqual(people["2"], by_name)
        self.assertTrue(PersonIdentifier.objects.filter(value="2", person=by_name).exists())

    def test_ambiguous_name_creates_a_new_person(self):
        Person.objects.create(name="Ján Kováč")
        Person.objects.create(name="Ján Kováč")
        person = self.resolve([(3, "Ján Kováč", "")])["3"]
        self.assertEqual(Person.objects.filter(normalized_name="jan kovac").count(), 3)
        self.assertEqual(person.normalized_name, "jan kovac")

    def test_repeats_in_one_batch_are_one_person(self):
        people = self.resolve([(4, "Nová Osoba", "nova@example.test"), (5, "Nová Osoba", "")])
        self.assertEqual(people["4"].pk, people["5"].pk)
        self.assertEqual(PersonEmail.objects.filter(normalized_email="nova@example.test").count(), 1)

    def test_identifier_of_a_merged_person_follows_the_merge(self):
        old = Person.objects.create(name="Starý Záznam")
        new = Person.objects.create(name="Nový Záznam")
        PersonIdentifier.objects.create(source_system=SOURCE, kind=KIND, value="9", person=old)
        merge_persons(old, new)
        self.assertEqual(self.resolve([(9, "Starý Záznam", "")])["9"], new)

    def test_new_api_email_is_recorded_as_api(self):
        person = self.resolve([(6, "Mail Osoba", "mail@example.test")])["6"]
        row = PersonEmail.objects.get(person=person)
        self.assertEqual(row.origin, PersonEmail.ORIGIN_API)
        self.assertEqual(row.normalized_email, "mail@example.test")


def scaled_payload(teams=20):
    payload = copy.deepcopy(example_payload())
    template_team = payload["teams"][0]
    payload["teams"] = []
    for t in range(1, teams + 1):
        team = copy.deepcopy(template_team)
        team["id"] = 1000 + t
        team["name"] = f"Tím {t}"
        team["speakers"] = [
            dict(speaker, id=100000 + t * 10 + s, name=f"Rečník {t}-{s}", email=None)
            for s, speaker in enumerate(template_team["speakers"])
        ]
        payload["teams"].append(team)
    template_debate = payload["debates"][0]
    payload["debates"] = []
    for r_index, round_ in enumerate(payload["rounds"]):
        for d in range(teams // 2):
            debate = copy.deepcopy(template_debate)
            debate["id"] = 50000 + r_index * 100 + d
            debate["round_id"] = round_["id"]
            debate["motion_id"] = None
            for side, team_id in enumerate((1000 + 2 * d + 1, 1000 + 2 * d + 2)):
                debate["teams"][side]["team_id"] = team_id
                for k, speech in enumerate(debate["teams"][side]["speakers"]):
                    speech["speaker_id"] = 100000 + (team_id - 1000) * 10 + min(k, 2)
            payload["debates"].append(debate)
    payload["team_standings"] = []
    payload["speaker_standings"] = []
    payload["breaks"] = []
    return payload


class ImportQueryBudgetTests(TestCase):
    def test_query_count_does_not_grow_with_the_tournament(self):
        results.ingest(scaled_payload(teams=4), "warm-up")  # judges now exist

        small, large = scaled_payload(teams=4), scaled_payload(teams=40)
        small["tournament"]["id"] = large["tournament"]["id"] = 777
        with CaptureQueriesContext(connection) as small_run:
            results.ingest(small, "small")
        with CaptureQueriesContext(connection) as large_run:
            results.ingest(large, "large")

        self.assertEqual(TeamMember.objects.filter(tournament__tabbycat_id=777).count(), 120)
        # Ten times the teams and debates may cost only a little more.
        self.assertLess(len(large_run.captured_queries), len(small_run.captured_queries) + 40)
        self.assertLess(len(large_run.captured_queries), 250)


class ByeDebateTests(TestCase):
    """Tabbycat sends a bye as a debate with one team on side -1."""

    def payload_with_bye(self, side=-1):
        payload = copy.deepcopy(example_payload())
        bye = copy.deepcopy(payload["debates"][0])
        bye["id"] = 99999
        bye["adjudicators"] = []
        bye["teams"] = [dict(bye["teams"][0], side=side, side_name="", votes_given=None, votes_possible=None, speakers=[])]
        payload["debates"].append(bye)
        return payload

    def test_bye_is_imported_and_shown(self):
        from django.urls import reverse

        from registry.models import DebateTeam, PublicationSettings

        tournament = results.ingest(self.payload_with_bye(), "bye-1").obj
        self.assertTrue(DebateTeam.objects.filter(tournament=tournament, side=-1).exists())

        row = PublicationSettings.load()
        row.site_public = True
        row.categories = {"tournaments": "public", "round_results": "public"}
        row.save()
        response = self.client.get(reverse("tournament_detail", args=[tournament.pk]), {"tab": "kola"})
        self.assertContains(response, "Voľno")

    def test_side_below_bye_is_rejected(self):
        from registry.api.errors import PayloadValidationError

        with self.assertRaises(PayloadValidationError) as raised:
            results.ingest(self.payload_with_bye(side=-2), "bye-2")
        self.assertIn(".side", raised.exception.field)
