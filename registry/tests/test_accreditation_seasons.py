from datetime import date
from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from registry.models import (
    ActivityLeague,
    ActivityLeagueSeason,
    ActivitySeasonRegion,
    JudgeAccreditationMilestone,
    JudgeActivityTournament,
    JudgeProfile,
    Season,
    Tournament,
)
from registry.seasons import season_bounds, season_name_for_date, season_slug_for_name
from registry.services import record_live_accreditation_milestone


class SeasonArithmeticTests(TestCase):
    def test_season_runs_from_september_to_august(self):
        self.assertEqual(season_name_for_date(date(2025, 8, 31)), "2024/2025")
        self.assertEqual(season_name_for_date(date(2025, 9, 1)), "2025/2026")
        self.assertEqual(season_name_for_date(date(2026, 4, 17)), "2025/2026")
        self.assertEqual(season_name_for_date(date(2026, 8, 31)), "2025/2026")
        self.assertEqual(season_name_for_date(date(2026, 9, 1)), "2026/2027")

    def test_season_bounds_and_slug(self):
        self.assertEqual(
            season_bounds("2025/2026"), (date(2025, 9, 1), date(2026, 8, 31))
        )
        self.assertEqual(season_slug_for_name("2025/2026"), "2025-2026")

    def test_unparseable_season_name_has_no_season(self):
        self.assertIsNone(season_bounds("Historické"))
        self.assertIsNone(Season.objects.for_name("Historické"))

    def test_season_is_created_once_per_name(self):
        first = Season.objects.for_date(date(2026, 4, 17))
        second = Season.objects.for_date(date(2025, 12, 1))
        self.assertEqual(first, second)
        self.assertEqual(first.name, "2025/2026")
        self.assertEqual(Season.objects.count(), 1)

    def test_league_season_links_to_global_season(self):
        league, _ = ActivityLeague.objects.get_or_create(
            name="JDL 1. kat", defaults={"slug": "jdl-1-kat"}
        )
        league_season = ActivityLeagueSeason.objects.create(
            league=league, name="2025/2026", slug="jdl-2025-2026"
        )
        self.assertIsNotNone(league_season.season)
        self.assertEqual(league_season.season.name, "2025/2026")

    def test_sync_command_moves_tournaments_with_their_league_season(self):
        league, _ = ActivityLeague.objects.get_or_create(
            name="JDL 1. kat", defaults={"slug": "jdl-1-kat"}
        )
        league_season = ActivityLeagueSeason.objects.create(
            league=league, name="2025/2026", slug="jdl-2025-2026"
        )
        tournament = Tournament.objects.create(
            source_system="test", tabbycat_id=1, slug="t", name="T", league_season=league_season
        )
        # A rename from before save() kept the two in line.
        ActivityLeagueSeason.objects.filter(pk=league_season.pk).update(name="2024/2025")

        call_command("sync_accreditation_seasons", "--commit", stdout=StringIO())

        league_season.refresh_from_db()
        tournament.refresh_from_db()
        self.assertEqual(league_season.season.name, "2024/2025")
        self.assertEqual((tournament.season_ref.name, tournament.season), ("2024/2025", "2024/2025"))


class MilestoneSeasonAssignmentTests(TestCase):
    def test_milestone_season_follows_achieved_on(self):
        judge = JudgeProfile.objects.create(name="Sezónna Rozhodkyňa")
        milestone = JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=1,
            achieved_on=date(2026, 4, 17),
        )
        self.assertEqual(milestone.season.name, "2025/2026")

    def test_milestone_season_is_corrected_when_the_date_moves(self):
        judge = JudgeProfile.objects.create(name="Presunutá Rozhodkyňa")
        milestone = JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=1,
            achieved_on=date(2026, 4, 17),
        )
        milestone.achieved_on = date(2026, 9, 3)  # first day of the next season
        milestone.save(update_fields=["achieved_on"])
        milestone.refresh_from_db()
        self.assertEqual(milestone.season.name, "2026/2027")

    def test_live_accreditation_milestone_gets_a_season_without_a_tournament(self):
        judge = JudgeProfile.objects.create(name="Živá Rozhodkyňa", accreditation_level=1)
        milestone = record_live_accreditation_milestone(judge, 1)
        self.assertIsNone(milestone.activity_tournament)
        self.assertEqual(
            milestone.season.name, season_name_for_date(timezone.localdate())
        )


class AccreditationSeasonViewTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user("season-stats", password="secret")
        user.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="registry", codename="view_judgeprofile"
            )
        )
        self.client.login(username="season-stats", password="secret")

        self.league, _ = ActivityLeague.objects.get_or_create(
            name="SDL", defaults={"slug": "sdl"}
        )
        self.league_season = ActivityLeagueSeason.objects.create(
            league=self.league, name="2025/2026", slug="sdl-2025-2026"
        )
        self.region = ActivitySeasonRegion.objects.create(
            season=self.league_season, name="Západ", slug="zapad"
        )
        self.tournament = JudgeActivityTournament.objects.create(
            source_system="tabbycat",
            source_season_id="season-1",
            source_break_tournament_id="break-1",
            source_tournament_id=1,
            season_slug="season-1",
            season_name="Import 2025/2026",
            tournament_slug="sz262",
            tournament_name="3. západoslovenský turnaj",
            tournament_short_name="SZ262",
            tournament=Tournament.objects.create(
                source_system="tabbycat",
                tabbycat_id=1,
                slug="sz262",
                name="3. západoslovenský turnaj",
                league_season=self.league_season,
                region=self.region,
            ),
            frozen_at=timezone.now(),
        )

        # Accredited in 2025/2026 with no activity tournament at all — the case
        # that used to disappear from every league-filtered view.
        self.unlinked = JudgeAccreditationMilestone.objects.create(
            judge_profile=JudgeProfile.objects.create(name="Tamara Bez Turnaja"),
            level=1,
            achieved_on=date(2026, 4, 17),
            debates_since_previous_level=5,
            cumulative_debates=5,
        )
        # Accredited in 2025/2026 but pointing at a tournament from an earlier
        # season, which used to file it under that other season.
        old_league_season = ActivityLeagueSeason.objects.create(
            league=self.league, name="2024/2025", slug="sdl-2024-2025"
        )
        old_tournament = JudgeActivityTournament.objects.create(
            source_system="tabbycat",
            source_season_id="season-0",
            source_break_tournament_id="break-0",
            source_tournament_id=2,
            season_slug="season-0",
            season_name="Import 2024/2025",
            tournament_slug="sz252",
            tournament_name="Starý turnaj",
            tournament_short_name="SZ252",
            tournament=Tournament.objects.create(
                source_system="tabbycat",
                tabbycat_id=2,
                slug="sz252",
                name="Starý turnaj",
                league_season=old_league_season,
            ),
            frozen_at=timezone.now(),
        )
        self.mislinked = JudgeAccreditationMilestone.objects.create(
            judge_profile=JudgeProfile.objects.create(name="Stará Väzba"),
            level=2,
            achieved_on=date(2025, 11, 29),
            activity_tournament=old_tournament,
            debates_since_previous_level=12,
            cumulative_debates=20,
        )
        # An accreditation whose debate progress could not be reconstructed.
        self.pending = JudgeAccreditationMilestone.objects.create(
            judge_profile=JudgeProfile.objects.create(name="Neznámy Progres"),
            level=1,
            achieved_on=date(2026, 1, 3),
            debates_since_previous_level=0,
            debates_since_previous_level_pending=True,
        )
        # A different season, to prove the filter actually filters.
        self.other_season = JudgeAccreditationMilestone.objects.create(
            judge_profile=JudgeProfile.objects.create(name="Minulá Sezóna"),
            level=1,
            achieved_on=date(2025, 3, 1),
            debates_since_previous_level=4,
            cumulative_debates=4,
        )

    def stats_response(self, querystring=""):
        return self.client.get(
            reverse("debate_activity_list") + "?view=stats" + querystring
        )

    def test_league_and_season_filter_counts_accreditations_without_a_tournament(self):
        response = self.stats_response(
            f"&league=sdl&season={self.league_season.slug}"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["selected_accreditation_season"].name, "2025/2026"
        )
        progress = {row["level"]: row for row in response.context["progress_rows"]}
        self.assertEqual(progress[1]["count"], 2)
        self.assertEqual(progress[2]["count"], 1)
        milestone_ids = {
            milestone.pk for milestone in response.context["milestone_rows"]
        }
        self.assertIn(self.unlinked.pk, milestone_ids)
        self.assertIn(self.mislinked.pk, milestone_ids)
        self.assertNotIn(self.other_season.pk, milestone_ids)

    def test_season_is_selectable_without_a_league(self):
        season = Season.objects.get(name="2025/2026")
        response = self.stats_response(f"&season={season.slug}")

        self.assertEqual(response.context["selected_accreditation_season"], season)
        self.assertEqual(len(response.context["milestone_rows"]), 3)

    def test_global_season_also_scopes_the_activity_ranking(self):
        season = Season.objects.get(name="2025/2026")
        response = self.stats_response(f"&season={season.slug}")

        # The tournament activity below the accreditation panels follows the
        # same season, across every league.
        self.assertEqual(response.context["selected_season"], "2025/2026")

    def test_season_summary_counts_every_accreditation_by_achieved_date(self):
        response = self.stats_response()

        rows = {row["label"]: row for row in response.context["accreditation_season_rows"]}
        self.assertEqual(rows["2025/2026"]["total"], 3)
        self.assertEqual(rows["2025/2026"]["level_row"], [2, 1, 0])
        self.assertEqual(rows["2025/2026"]["without_tournament"], 2)
        self.assertEqual(rows["2025/2026"]["pending"], 1)
        self.assertEqual(rows["2024/2025"]["total"], 1)
        # Newest season first.
        self.assertEqual(
            [row["label"] for row in response.context["accreditation_season_rows"]],
            ["2025/2026", "2024/2025"],
        )

    def test_progress_counts_include_milestones_without_known_progress(self):
        response = self.stats_response("&season=2025-2026")

        progress = {row["level"]: row for row in response.context["progress_rows"]}
        self.assertEqual(progress[1]["count"], 2)
        self.assertEqual(progress[1]["measured_count"], 1)
        self.assertEqual(progress[1]["pending_count"], 1)
        # The averages still ignore the unknown row.
        self.assertEqual(progress[1]["average"], 5.0)

    def test_region_and_tournament_filters_do_not_hide_accreditations(self):
        response = self.stats_response(
            f"&league=sdl&season={self.league_season.slug}"
            f"&region=zapad&tournament={self.tournament.pk}"
        )

        milestone_ids = {
            milestone.pk for milestone in response.context["milestone_rows"]
        }
        self.assertIn(self.unlinked.pk, milestone_ids)
        self.assertIn(self.mislinked.pk, milestone_ids)
