"""Season breaks: the Tabbycat snapshot import and the public pages built on it."""

import copy
import json

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse

from registry.models import PublicationSettings, SeasonBreakSnapshot, SeasonBreaksImportEvent
from registry.tests.api_helpers import TEST_API_CLIENTS, TEST_API_TOKEN


def team_rows(region_id, region, names):
    return [
        {
            "rank": index,
            "team": name,
            "team_id": region_id * 100 + index,
            "region": region,
            "region_id": region_id,
            "wins": float(20 - index),
            "ballots": float(40 - index),
            "speaker_score": 1500.0 - index,
            "participations": 3,
            "advancing": index <= 2,
        }
        for index, name in enumerate(names, start=1)
    ]


def example_snapshot(season_id=7, league="SDL", league_slug="sdl", show_global=False):
    west = team_rows(1, "Západ", ["Tretí hlas", "Kontra", "Bez námietok", "Polemika", "Štyri strany", "Replika"])
    east = team_rows(2, "Východ", ["Sokratovci", "Hlas ľudu", "Tézisti"])
    return {
        "version": 1,
        "published_at": "2026-11-18T10:00:00+00:00",
        "show_global_ranking": show_global,
        "season": {
            "id": season_id,
            "name": f"{league} 2026/27",
            "slug": f"{league_slug}-2026-27",
            "league": league,
            "league_slug": league_slug,
            "league_display": league,
            "regional_slots": 2,
            "invited_teams": 0,
            "effective_regional_slots": 2,
        },
        "regions": [
            {"id": 1, "name": "Západ", "seq": 1, "public_visible": True, "slots": 2, "participations": 18, "ranking": west},
            {"id": 2, "name": "Východ", "seq": 2, "public_visible": True, "slots": 1, "participations": 9, "ranking": east},
        ],
        "global_ranking": west + east,
    }


def example_payload(**snapshot_options):
    return {
        "version": 1,
        "source_system": "tabbycat-sda",
        "generated_at": "2026-11-18T10:00:05+00:00",
        "season": "2026/2027",
        "snapshot": example_snapshot(**snapshot_options),
    }


def store(payload=None, key="breaks-1"):
    """Import through the real ingest code, as the API would."""
    from registry.api.ingest import season_breaks

    return season_breaks.ingest(payload or example_payload(), key).obj


def configure(*, site_public=False, **categories):
    row = PublicationSettings.load()
    row.site_public = site_public
    row.categories = {key: True for key, on in categories.items() if on}
    row.save()


@override_settings(API_CLIENTS=TEST_API_CLIENTS)
class SeasonBreaksApiTests(TestCase):
    def post(self, payload, key="breaks-key-1"):
        return self.client.post(
            reverse("api_v1_season_breaks"),
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {TEST_API_TOKEN}",
            HTTP_IDEMPOTENCY_KEY=key,
        )

    def test_snapshot_is_stored_as_sent(self):
        response = self.post(example_payload())

        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body["status"], "imported")
        self.assertEqual(body["counts"], {"regions": 2, "teams": 9})
        snapshot = SeasonBreakSnapshot.objects.get()
        self.assertEqual(snapshot.season, "2026/2027")
        self.assertEqual(snapshot.league_slug, "sdl")
        self.assertEqual(snapshot.regions[0]["ranking"][0]["team"], "Tretí hlas")
        self.assertTrue(snapshot.regions[0]["ranking"][1]["advancing"])
        self.assertEqual(
            SeasonBreaksImportEvent.objects.get().status, SeasonBreaksImportEvent.STATUS_IMPORTED
        )

    def test_same_key_replays_and_new_publication_replaces(self):
        self.assertEqual(self.post(example_payload()).status_code, 201)
        replay = self.post(example_payload())
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()["status"], "replayed")

        republished = example_payload()
        republished["snapshot"]["regions"][1]["ranking"] = republished["snapshot"]["regions"][1]["ranking"][:1]
        response = self.post(republished, key="breaks-key-2")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "updated")
        snapshot = SeasonBreakSnapshot.objects.get()
        self.assertEqual(len(snapshot.region(2)["ranking"]), 1)

    def test_season_is_derived_from_publication_date(self):
        payload = example_payload()
        del payload["season"]
        self.assertEqual(self.post(payload).status_code, 201)
        self.assertEqual(SeasonBreakSnapshot.objects.get().season, "2026/2027")

    def test_invalid_row_is_rejected_and_logged(self):
        payload = example_payload()
        del payload["snapshot"]["regions"][0]["ranking"][0]["team"]

        response = self.post(payload)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["field"], "snapshot.regions[0].ranking[0].team")
        self.assertFalse(SeasonBreakSnapshot.objects.exists())
        event = SeasonBreaksImportEvent.objects.get()
        self.assertEqual(event.status, SeasonBreaksImportEvent.STATUS_FAILED)
        self.assertEqual(event.source_season_id, "7")

    def test_unknown_snapshot_version_is_rejected(self):
        payload = example_payload()
        payload["snapshot"]["version"] = 2
        self.assertEqual(self.post(payload).status_code, 400)

    def test_failed_import_is_counted_and_listed(self):
        payload = example_payload()
        payload["season"] = "next year"
        self.assertEqual(self.post(payload).status_code, 400)
        admin = get_user_model().objects.create_user("admin", password="pw-123456789")
        admin.groups.add(Group.objects.get(name="superadmin"))
        self.client.force_login(admin)
        self.assertEqual(self.client.get(reverse("judge_list")).context["failed_import_count"], 1)
        log = self.client.get(reverse("import_log_list"), {"kind": "season_breaks"})
        self.assertContains(log, "breaks-key-1")


class SeasonPagesTests(TestCase):
    def setUp(self):
        self.snapshot = store()

    def overview(self, **params):
        return self.client.get(reverse("season_overview"), params)

    def test_private_site_sends_visitors_to_login(self):
        response = self.overview()
        self.assertRedirects(
            response, f"{reverse('login')}?next={reverse('season_overview')}", fetch_redirect_response=False
        )

    def test_category_off_is_404(self):
        configure(site_public=True)
        self.assertEqual(self.overview().status_code, 404)
        region_url = reverse("season_region", args=[self.snapshot.pk, 1])
        self.assertEqual(self.client.get(region_url).status_code, 404)

    def test_overview_shows_who_advances_and_links_to_full_ranking(self):
        configure(site_public=True, league_standings=True)
        response = self.overview()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "2026/2027")
        self.assertContains(response, "Tretí hlas")
        self.assertContains(response, "postupuje")
        self.assertContains(response, "Postupová hranica")
        # Two slots + two rows below the line; the rest is on the region page.
        self.assertContains(response, "Polemika")
        self.assertNotContains(response, "Štyri strany")
        self.assertContains(response, reverse("season_region", args=[self.snapshot.pk, 1]))
        self.assertContains(response, "všetkých 6 tímov")
        self.assertNotContains(response, "skryté verejne")
        self.assertNotContains(response, "Vedie")

    def test_region_page_shows_the_full_ranking(self):
        configure(site_public=True, league_standings=True)
        response = self.client.get(reverse("season_region", args=[self.snapshot.pk, 1]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Štyri strany")
        self.assertContains(response, "Replika")
        self.assertContains(response, "Postupová hranica", count=1)
        self.assertEqual(
            self.client.get(reverse("season_region", args=[self.snapshot.pk, 99])).status_code, 404
        )

    def test_global_ranking_only_when_tabbycat_publishes_it(self):
        configure(site_public=True, league_standings=True)
        url = reverse("season_global", args=[self.snapshot.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(self.overview(), url)

        snapshot = store(example_payload(show_global=True), key="breaks-2")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sokratovci")
        self.assertContains(self.overview(), url)
        self.assertEqual(snapshot.pk, self.snapshot.pk)

    def test_league_switch_and_season_choice(self):
        configure(site_public=True, league_standings=True)
        jdl = example_payload(season_id=8, league="JDL", league_slug="jdl")
        jdl["snapshot"]["regions"][0]["ranking"][0]["team"] = "Malí rečníci"
        store(jdl, key="breaks-jdl")

        default = self.overview()
        self.assertContains(default, 'aria-current="page">JDL</a>')
        self.assertContains(default, "Malí rečníci")
        sdl = self.overview(liga="sdl", sezona="2026-2027")
        self.assertContains(sdl, "Tretí hlas")
        self.assertNotContains(sdl, "Malí rečníci")
        self.assertEqual(self.overview(sezona="1999-2000").status_code, 404)

    def test_staff_see_hidden_standings_with_a_marker(self):
        admin = get_user_model().objects.create_user("admin", password="pw-123456789")
        admin.groups.add(Group.objects.get(name="superadmin"))
        self.client.force_login(admin)

        response = self.overview()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Skryté verejne: postupy sezóny nie sú zverejnené.")
        global_page = self.client.get(reverse("season_global", args=[self.snapshot.pk]))
        self.assertEqual(global_page.status_code, 200)
        self.assertContains(global_page, "Tabbycat celkové poradie nezverejňuje")


class PublicHomeTests(TestCase):
    def test_private_site_sends_visitors_to_login(self):
        response = self.client.get("/")
        self.assertRedirects(response, f"{reverse('login')}?next=/", fetch_redirect_response=False)

    def test_nothing_published_shows_the_empty_state(self):
        configure(site_public=True)
        store()
        response = self.client.get("/")
        self.assertContains(response, "Výsledky zatiaľ nie sú zverejnené")
        self.assertNotContains(response, reverse("season_overview"))

    def test_sections_appear_when_published(self):
        configure(site_public=True, league_standings=True)
        response = self.client.get("/")
        self.assertContains(response, "Výsledky zatiaľ nie sú zverejnené")  # no snapshot yet

        store()
        response = self.client.get("/")
        self.assertContains(response, "Prehľad sezóny 2026/2027")
        self.assertContains(response, reverse("season_overview"))
        self.assertNotContains(response, "Sezóna")  # the banner lives on the overview only

    def test_home_previews_only_published_rankings_and_preserves_league_choice(self):
        snapshot = store()
        configure(site_public=True, tournaments=True)
        hidden = self.client.get("/?liga=sdl")
        self.assertNotContains(hidden, "Tretí hlas")
        self.assertNotContains(hidden, "Sokratovci")
        configure(site_public=True, league_standings=True)
        store(example_payload(season_id=8, league="JDL", league_slug="jdl"), key="breaks-2")
        home = self.client.get("/?liga=sdl")
        self.assertEqual(home.context["standings"], snapshot)
        self.assertContains(home, "Tretí hlas")
        self.assertContains(home, "Sokratovci")
        self.assertNotContains(home, "Polemika")
        self.assertContains(home, reverse("season_region", args=[snapshot.pk, 1]))
        self.assertContains(home, "?vysledky&amp;liga=jdl")

    def test_staff_see_hidden_sections_marked(self):
        store()
        admin = get_user_model().objects.create_user("admin", password="pw-123456789")
        admin.groups.add(Group.objects.get(name="superadmin"))
        self.client.force_login(admin)
        response = self.client.get("/?vysledky")
        self.assertContains(response, "Prehľad sezóny 2026/2027")
        self.assertContains(response, "skryté verejne")
        self.assertContains(response, "web je dostupný iba po prihlásení")


class SnapshotCleaningTests(TestCase):
    def test_extra_fields_are_dropped(self):
        payload = example_payload()
        snapshot = copy.deepcopy(payload["snapshot"])
        snapshot["regions"][0]["ranking"][0]["email"] = "someone@example.test"
        payload["snapshot"] = snapshot
        stored = store(payload)
        self.assertNotIn("email", stored.regions[0]["ranking"][0])
