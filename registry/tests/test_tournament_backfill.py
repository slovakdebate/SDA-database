import io
from contextlib import redirect_stdout
from datetime import date

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


BEFORE = [("registry", "0036_tournament_assignment")]
AFTER = [("registry", "0037_backfill_tournament_assignment")]


class TournamentBackfillMigrationTests(TransactionTestCase):
    def setUp(self):
        executor = MigrationExecutor(connection)
        executor.migrate(BEFORE)
        self.old_apps = executor.loader.project_state(BEFORE).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def migrate(self):
        executor = MigrationExecutor(connection)
        output = io.StringIO()
        with redirect_stdout(output):
            executor.migrate(AFTER)
        self.apps = executor.loader.project_state(AFTER).apps
        return output.getvalue()

    def model(self, name):
        return self.old_apps.get_model("registry", name)

    def activity(self, tabbycat_id, source_system="tabbycat-sda", **fields):
        model = self.model("JudgeActivityTournament")
        return model.objects.create(
            source_system=source_system,
            source_season_id=fields.pop("source_season_id", "s1"),
            source_break_tournament_id=fields.pop("source_break_tournament_id", f"b{tabbycat_id}"),
            source_tournament_id=tabbycat_id,
            season_slug="s",
            season_name="S",
            tournament_slug=f"t-{tabbycat_id}",
            tournament_name=f"Turnaj {tabbycat_id}",
            **fields,
        )

    def league_season(self, name, season=None):
        league, _ = self.model("ActivityLeague").objects.get_or_create(name="SDL", slug="sdl")
        return self.model("ActivityLeagueSeason").objects.create(
            league=league, name=name, slug=name.replace("/", "-").replace(" ", "-").lower(), season=season
        )

    def test_links_activity_row_to_results_tournament(self):
        tournament = self.model("Tournament").objects.create(
            source_system="tabbycat-sda", tabbycat_id=7, slug="t", name="Turnaj", season="2024/2025"
        )
        row = self.activity(7)

        self.migrate()

        Tournament = self.apps.get_model("registry", "Tournament")
        self.assertEqual(Tournament.objects.count(), 1)
        row = self.apps.get_model("registry", "JudgeActivityTournament").objects.get(pk=row.pk)
        self.assertEqual(row.tournament_id, tournament.pk)
        tournament = Tournament.objects.get(pk=tournament.pk)
        self.assertEqual(tournament.season_ref.name, "2024/2025")
        self.assertEqual(tournament.source_season, "2024/2025")

    def test_creates_tournament_for_legacy_activity_row(self):
        row = self.activity(901, source_system="legacy-referee-table", season="2019/2020")

        self.migrate()

        row = self.apps.get_model("registry", "JudgeActivityTournament").objects.get(pk=row.pk)
        tournament = row.tournament
        self.assertEqual(
            (tournament.source_system, tournament.tabbycat_id, tournament.slug, tournament.name),
            ("legacy-referee-table", 901, "t-901", "Turnaj 901"),
        )
        self.assertIsNone(tournament.results_imported_at)
        self.assertEqual(tournament.season, "2019/2020")
        self.assertEqual(tournament.season_ref.name, "2019/2020")

    def test_copies_league_season_region_fsdl(self):
        season = self.model("Season").objects.create(
            name="2025/2026", slug="2025-2026", starts_on=date(2025, 9, 1), ends_on=date(2026, 8, 31)
        )
        league_season = self.league_season("2025/2026", season=season)
        region = self.model("ActivitySeasonRegion").objects.create(season=league_season, name="Západ", slug="zapad")
        tournament = self.model("Tournament").objects.create(
            source_system="tabbycat-sda", tabbycat_id=8, slug="t", name="Turnaj", season="2024/2025"
        )
        self.activity(8, activity_season=league_season, activity_region=region, is_fsdl=True)

        output = self.migrate()

        tournament = self.apps.get_model("registry", "Tournament").objects.get(pk=tournament.pk)
        self.assertEqual(tournament.league_season_id, league_season.pk)
        self.assertEqual(tournament.region_id, region.pk)
        self.assertTrue(tournament.is_fsdl)
        self.assertEqual(tournament.season_ref_id, season.pk)
        self.assertEqual(tournament.season, "2025/2026")
        self.assertEqual(tournament.source_season, "2024/2025")
        self.assertIn(f'season changed: {tournament.pk} Turnaj: "2024/2025" -> "2025/2026"', output)

    def test_conflicting_activity_rows_keep_newest(self):
        older_league_season = self.league_season("2023/2024")
        newer_league_season = self.league_season("2024/2025")
        older = self.activity(9, source_season_id="a", activity_season=older_league_season)
        newer = self.activity(9, source_season_id="b", activity_season=newer_league_season, is_fsdl=True)

        output = self.migrate()

        Tournament = self.apps.get_model("registry", "Tournament")
        tournament = Tournament.objects.get()
        self.assertEqual(tournament.league_season_id, newer_league_season.pk)
        self.assertTrue(tournament.is_fsdl)
        self.assertEqual(tournament.season, "2024/2025")
        rows = self.apps.get_model("registry", "JudgeActivityTournament").objects.filter(tournament=tournament)
        self.assertEqual(rows.count(), 2)
        self.assertIn(
            f'conflict: {tournament.pk} Turnaj 9: league season stays "SDL / 2024/2025", '
            'dropped "SDL / 2023/2024"',
            output,
        )
        self.assertIn(
            f"is_fsdl differs: {tournament.pk} Turnaj 9: activity rows {older.pk}=False, {newer.pk}=True, "
            "result True",
            output,
        )

    def test_region_conflict_names_the_kept_and_the_dropped_region(self):
        league_season = self.league_season("2024/2025")
        Region = self.model("ActivitySeasonRegion")
        west = Region.objects.create(season=league_season, name="Západ", slug="zapad")
        east = Region.objects.create(season=league_season, name="Východ", slug="vychod")
        self.activity(9, source_season_id="a", activity_season=league_season, activity_region=west)
        self.activity(9, source_season_id="b", activity_season=league_season, activity_region=east)

        output = self.migrate()

        tournament = self.apps.get_model("registry", "Tournament").objects.get()
        self.assertEqual(tournament.region_id, east.pk)
        self.assertIn(
            f'conflict: {tournament.pk} Turnaj 9: region stays "SDL / 2024/2025 / Východ", '
            'dropped "SDL / 2024/2025 / Západ"',
            output,
        )
        self.assertNotIn("league season stays", output)

    def test_reports_activity_rows_that_showed_another_season(self):
        tournament = self.model("Tournament").objects.create(
            source_system="tabbycat-sda", tabbycat_id=13, slug="t", name="Turnaj", season="2024/2025"
        )
        same = self.activity(13, source_season_id="a", season="2024/2025")
        other = self.activity(13, source_season_id="b", season="2023/2024")

        output = self.migrate()

        self.assertIn(
            f'activity row season differs: {tournament.pk} Turnaj: row {other.pk} "2023/2024" -> "2024/2025"',
            output,
        )
        self.assertNotIn(f"row {same.pk} ", output)
        self.assertNotIn("season changed:", output)

    def test_reports_fsdl_that_differs_from_the_tournament(self):
        tournament = self.model("Tournament").objects.create(
            source_system="tabbycat-sda", tabbycat_id=14, slug="t", name="Turnaj", is_fsdl=True
        )
        row = self.activity(14)

        output = self.migrate()

        self.assertIn(
            f"is_fsdl differs: {tournament.pk} Turnaj: activity rows {row.pk}=False, result True", output
        )

    def test_reports_nothing_when_nothing_differs(self):
        league_season = self.league_season("2024/2025")
        region = self.model("ActivitySeasonRegion").objects.create(season=league_season, name="Západ", slug="zapad")
        for source_season_id in ("a", "b"):
            self.activity(
                15, source_season_id=source_season_id, season="2024/2025",
                activity_season=league_season, activity_region=region, is_fsdl=True,
            )

        self.assertEqual(self.migrate(), "")

    def test_league_season_without_season_keeps_text(self):
        league_season = self.league_season("Jar 2025")
        tournament = self.model("Tournament").objects.create(
            source_system="tabbycat-sda", tabbycat_id=10, slug="t", name="Turnaj", season="Jar 2025"
        )
        self.activity(10, activity_season=league_season)

        output = self.migrate()

        tournament = self.apps.get_model("registry", "Tournament").objects.get(pk=tournament.pk)
        self.assertEqual(tournament.league_season_id, league_season.pk)
        self.assertIsNone(tournament.season_ref_id)
        self.assertEqual(tournament.season, "Jar 2025")
        self.assertIn(f"no Season for league season: {league_season.pk} Jar 2025", output)

    def test_newest_row_without_league_season_keeps_older_assignment(self):
        league_season = self.league_season("2023/2024")
        region = self.model("ActivitySeasonRegion").objects.create(season=league_season, name="Západ", slug="zapad")
        self.activity(11, source_season_id="a", activity_season=league_season, activity_region=region, is_fsdl=True)
        self.activity(11, source_season_id="b")

        output = self.migrate()

        tournament = self.apps.get_model("registry", "Tournament").objects.get()
        self.assertEqual(tournament.league_season_id, league_season.pk)
        self.assertEqual(tournament.region_id, region.pk)
        self.assertEqual(tournament.season, "2023/2024")
        self.assertNotIn("conflict:", output)

    def test_prefilled_tournament_is_not_overwritten(self):
        Season = self.model("Season")
        kept_season = Season.objects.create(
            name="2022/2023", slug="2022-2023", starts_on=date(2022, 9, 1), ends_on=date(2023, 8, 31)
        )
        kept_league_season = self.league_season("Jar 2023")
        kept_region = self.model("ActivitySeasonRegion").objects.create(
            season=kept_league_season, name="Východ", slug="vychod"
        )
        tournament = self.model("Tournament").objects.create(
            source_system="tabbycat-sda", tabbycat_id=12, slug="t", name="Turnaj", season="2022/2023",
            season_ref=kept_season, league_season=kept_league_season, region=kept_region,
        )
        other_league_season = self.league_season("2024/2025")
        other_region = self.model("ActivitySeasonRegion").objects.create(
            season=other_league_season, name="Západ", slug="zapad"
        )
        self.activity(12, activity_season=other_league_season, activity_region=other_region)

        output = self.migrate()

        self.assertIn(
            f'conflict: {tournament.pk} Turnaj: league season stays "SDL / Jar 2023", dropped "SDL / 2024/2025"',
            output,
        )
        self.assertIn(
            f'conflict: {tournament.pk} Turnaj: region stays "SDL / Jar 2023 / Východ", '
            'dropped "SDL / 2024/2025 / Západ"',
            output,
        )

        tournament = self.apps.get_model("registry", "Tournament").objects.get(pk=tournament.pk)
        self.assertEqual(tournament.league_season_id, kept_league_season.pk)
        self.assertEqual(tournament.region_id, kept_region.pk)
        self.assertEqual(tournament.season_ref_id, kept_season.pk)
        self.assertEqual(tournament.season, "2022/2023")


class DropActivityAssignmentMigrationTests(TransactionTestCase):
    """0038 links rows old code wrote after 0037; 0039 then drops their fields."""

    BEFORE = [("registry", "0037_backfill_tournament_assignment")]

    def setUp(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.BEFORE)
        self.old_apps = executor.loader.project_state(self.BEFORE).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_links_unlinked_row_and_fills_empty_assignment(self):
        model = lambda name: self.old_apps.get_model("registry", name)  # noqa: E731
        league, _ = model("ActivityLeague").objects.get_or_create(slug="sdl", defaults={"name": "SDL"})
        league_season = model("ActivityLeagueSeason").objects.create(league=league, name="2025/2026", slug="sdl-2025-2026")
        region = model("ActivitySeasonRegion").objects.create(season=league_season, name="Západ", slug="zapad")
        unlinked = model("JudgeActivityTournament").objects.create(
            source_system="tabbycat-sda", source_season_id="s", source_break_tournament_id="b",
            source_tournament_id=31, season_slug="s", season_name="S", tournament_slug="t-31",
            tournament_name="Turnaj 31", season="2025/2026",
            activity_season=league_season, activity_region=region, is_fsdl=True,
        )

        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate(latest)

        JudgeActivityTournament = executor.loader.project_state(latest).apps.get_model(
            "registry", "JudgeActivityTournament"
        )
        field_names = {field.name for field in JudgeActivityTournament._meta.get_fields()}
        self.assertFalse({"activity_season", "activity_region", "season", "is_fsdl"} & field_names)
        self.assertFalse(JudgeActivityTournament._meta.get_field("tournament").null)
        row = JudgeActivityTournament.objects.get(pk=unlinked.pk)
        tournament = row.tournament
        self.assertEqual((tournament.source_system, tournament.tabbycat_id, tournament.slug), ("tabbycat-sda", 31, "t-31"))
        self.assertEqual((tournament.league_season_id, tournament.region_id), (league_season.pk, region.pk))
        self.assertTrue(tournament.is_fsdl)
        self.assertEqual(tournament.season, "2025/2026")
        self.assertEqual(tournament.season_ref.name, "2025/2026")
