from django.core.exceptions import ValidationError
from django.test import TestCase

from registry.tournament_catalog import suggest_assignment, tournament_for_activity
from registry.models import (
    ActivityLeague,
    ActivityLeagueSeason,
    ActivitySeasonRegion,
    Season,
    Tournament,
)


class TournamentAssignmentTests(TestCase):
    def make(self, **kwargs):
        return Tournament.objects.create(
            source_system="t", tabbycat_id=1, slug="a", name="A", **kwargs
        )

    def league_season(self, name):
        league = ActivityLeague.objects.create(name="Liga", slug="liga")
        return ActivityLeagueSeason.objects.create(league=league, name=name, slug=name[:4])

    def test_save_derives_season_text_from_season_ref(self):
        t = self.make(season="x", season_ref=Season.objects.for_name("2025/2026"))
        self.assertEqual(t.season, "2025/2026")

    def test_save_keeps_text_when_season_ref_null(self):
        t = self.make(season="2019/2020")
        self.assertEqual(Tournament.objects.get(pk=t.pk).season, "2019/2020")

    def test_save_aligns_season_ref_with_league_season(self):
        ls = self.league_season("2024/2025")
        t = self.make(season_ref=Season.objects.for_name("2025/2026"), league_season=ls)
        self.assertEqual(t.season_ref.name, "2024/2025")
        self.assertEqual(t.season, "2024/2025")

    def test_clean_rejects_region_of_other_league_season(self):
        ls = self.league_season("2024/2025")
        other = ActivityLeagueSeason.objects.create(
            league=ls.league, name="2023/2024", slug="2023"
        )
        region = ActivitySeasonRegion.objects.create(season=other, name="Západ", slug="zapad")
        t = self.make(league_season=ls, region=region)
        with self.assertRaises(ValidationError) as ctx:
            t.clean()
        self.assertIn("region", ctx.exception.message_dict)


class SuggestAssignmentTests(TestCase):
    def make(self, **kwargs):
        return Tournament.objects.create(
            source_system="t", tabbycat_id=1, slug="a", name="A", **kwargs
        )

    def league_season(self, name="2025/2026", slug="sdl"):
        league, _ = ActivityLeague.objects.get_or_create(slug=slug, defaults={"name": slug.upper()})
        return ActivityLeagueSeason.objects.create(
            league=league, name=name, slug=name[:4], season=Season.objects.for_name(name)
        )

    def test_fills_season_league_region_on_empty_tournament(self):
        ls = self.league_season()
        region = ActivitySeasonRegion.objects.create(season=ls, name="Západ", slug="zapad")
        t = self.make()
        changed = suggest_assignment(
            t, season_name="2025/2026", league_slug="sdl", region_slug="zapad"
        )
        t.refresh_from_db()
        self.assertEqual((t.season_ref, t.league_season, t.region), (ls.season, ls, region))
        self.assertEqual(t.season, "2025/2026")
        self.assertEqual(set(changed), {"league_season", "season_ref", "region"})

    def test_keeps_staff_season(self):
        t = self.make(season_ref=Season.objects.for_name("2024/2025"))
        self.assertEqual(suggest_assignment(t, season_name="2025/2026"), [])
        t.refresh_from_db()
        self.assertEqual(t.season_ref.name, "2024/2025")

    def test_keeps_what_staff_saved_after_the_importer_loaded_the_row(self):
        staff_league_season = self.league_season("2024/2025")
        self.league_season("2025/2026")
        loaded_by_importer = self.make()
        staff_copy = Tournament.objects.get(pk=loaded_by_importer.pk)
        staff_copy.league_season = staff_league_season
        staff_copy.is_fsdl = True
        staff_copy.save()

        changed = suggest_assignment(
            loaded_by_importer,
            season_name="2025/2026",
            league_slug="sdl",
            is_fsdl=False,
        )

        self.assertEqual(changed, [])
        self.assertEqual(loaded_by_importer.season, "2024/2025")
        stored = Tournament.objects.get()
        self.assertEqual(stored.league_season, staff_league_season)
        self.assertEqual((stored.season_ref.name, stored.season), ("2024/2025", "2024/2025"))
        self.assertTrue(stored.is_fsdl)

    def test_adds_league_when_season_matches(self):
        ls = self.league_season()
        t = self.make(season_ref=ls.season)
        suggest_assignment(t, season_name="2025/2026", league_slug="sdl")
        t.refresh_from_db()
        self.assertEqual(t.league_season, ls)

    def test_skips_league_when_season_differs(self):
        self.league_season()
        t = self.make(season_ref=Season.objects.for_name("2024/2025"))
        suggest_assignment(t, season_name="2025/2026", league_slug="sdl")
        t.refresh_from_db()
        self.assertIsNone(t.league_season)
        self.assertEqual(t.season_ref.name, "2024/2025")

    def test_refills_after_staff_clear(self):
        t = self.make(season_ref=Season.objects.for_name("2024/2025"))
        t.season_ref = None
        t.save()
        suggest_assignment(t, season_name="2025/2026")
        t.refresh_from_db()
        self.assertEqual(t.season_ref.name, "2025/2026")

    def test_is_fsdl_only_on_create(self):
        t = self.make()
        suggest_assignment(t, is_fsdl=True)
        t.refresh_from_db()
        self.assertFalse(t.is_fsdl)
        suggest_assignment(t, is_fsdl=True, created=True)
        t.refresh_from_db()
        self.assertTrue(t.is_fsdl)

    def test_tournament_for_activity_reuses_results_row(self):
        existing = Tournament.objects.create(
            source_system="tabbycat", tabbycat_id=7, slug="x", name="X"
        )
        tournament, created = tournament_for_activity(
            "tabbycat",
            {"source_tournament_id": 7, "tournament_slug": "y", "tournament_name": "Y"},
        )
        self.assertEqual(tournament.pk, existing.pk)
        self.assertFalse(created)
        self.assertEqual(tournament.name, "X")
