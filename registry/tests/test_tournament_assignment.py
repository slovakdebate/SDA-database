from django.core.exceptions import ValidationError
from django.test import TestCase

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
