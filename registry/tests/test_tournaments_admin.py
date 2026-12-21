"""Správa → Turnaje and Ligy a sezóny."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from registry.models import (
    ActivityLeague,
    ActivityLeagueSeason,
    ActivitySeasonRegion,
    AuditLog,
    Feedback,
    JudgeActivityStat,
    JudgeActivityTournament,
    JudgeProfile,
    Season,
    Tournament,
)


class TournamentsAdminTestCase(TestCase):
    def setUp(self):
        self.url = reverse("tournaments_admin")
        self.this_season = Season.objects.for_name("2026/2027")
        self.last_season = Season.objects.for_name("2025/2026")
        self.sdl = self.make_league("SDL", "sdl")
        self.jdl = self.make_league("JDL 1. kat", "jdl-1-kat")
        self.sdl_this = self.make_league_season(self.sdl, "2026/2027")
        self.sdl_last = self.make_league_season(self.sdl, "2025/2026")
        self.jdl_last = self.make_league_season(self.jdl, "2025/2026")
        self.stred = self.make_region(self.sdl_last, "Stred")
        self.zapad = self.make_region(self.sdl_this, "Západ")
        self.login("manage_accreditation", "manage_publication")

    def login(self, *codenames):
        user = get_user_model().objects.create_user("-".join(codenames) or "nobody")
        user.user_permissions.add(
            *Permission.objects.filter(content_type__app_label="registry", codename__in=codenames)
        )
        self.client.force_login(user)
        return user

    def make_league(self, name, slug):
        return ActivityLeague.objects.get_or_create(name=name, defaults={"slug": slug})[0]

    def make_league_season(self, league, name):
        return ActivityLeagueSeason.objects.get_or_create(
            league=league, name=name, defaults={"slug": name.replace("/", "-")}
        )[0]

    def make_region(self, season, name):
        return ActivitySeasonRegion.objects.get_or_create(
            season=season, name=name, defaults={"slug": name.lower()}
        )[0]

    def make_tournament(self, number, name=None, *, results=True, **fields):
        tournament = Tournament.objects.create(
            source_system="tabbycat",
            tabbycat_id=number,
            slug=f"t{number}",
            name=name or f"Turnaj {number:02d}",
            **fields,
        )
        if results:
            tournament.results_imported_at = tournament.created_at
            tournament.save()
        return tournament

    def make_activity(self, tournament, number=1):
        return JudgeActivityTournament.objects.create(
            source_system="tabbycat",
            source_season_id="s",
            source_break_tournament_id=str(number),
            source_tournament_id=tournament.tabbycat_id,
            tournament=tournament,
            season_slug="s",
            season_name="S",
            tournament_slug=tournament.slug,
            tournament_name=tournament.name,
        )

    def row(self, tournament, *, season=None, league=None, region=None, publication=None):
        """The fields one table row posts."""
        data = {
            "tournament_ids": [tournament.pk],
            f"season_{tournament.pk}": season.pk if season else "",
            f"league_{tournament.pk}": league.pk if league else "",
            f"region_{tournament.pk}": region.pk if region else "",
        }
        if publication:
            data[f"tournament_{tournament.pk}"] = publication
        return data

    def names(self, **query):
        response = self.client.get(self.url, query)
        return [tournament.name for tournament in response.context["tournaments"]]


class AssignmentTests(TournamentsAdminTestCase):
    def test_staff_sets_season_without_league(self):
        tournament = self.make_tournament(1, season="2019/2020")

        response = self.client.post(
            self.url + "?q=Turnaj", self.row(tournament, season=self.last_season)
        )

        self.assertRedirects(response, self.url + "?q=Turnaj", fetch_redirect_response=False)
        tournament.refresh_from_db()
        self.assertEqual(tournament.season_ref, self.last_season)
        self.assertEqual(tournament.season, "2025/2026")
        self.assertIsNone(tournament.league_season)
        entry = AuditLog.objects.get(action="tournament.assignment")
        self.assertIn("Turnaj 01", entry.summary)
        self.assertIn("2025/2026", entry.summary)

    def test_moves_visible_tournaments_only(self):
        first = self.make_tournament(1, league_season=self.sdl_last, region=self.stred)
        second = self.make_tournament(2, league_season=self.sdl_last, region=self.stred)
        untouched = self.make_tournament(3, league_season=self.sdl_this, region=self.zapad)
        data = self.row(
            first, season=self.this_season, league=self.sdl_this, region=self.zapad
        ) | self.row(second, season=self.last_season, league=self.sdl_last, region=self.stred)
        data["tournament_ids"] = [first.pk, second.pk]
        data["fsdl_tournament_ids"] = [second.pk]

        self.client.post(self.url, data)

        for tournament in (first, second, untouched):
            tournament.refresh_from_db()
        self.assertEqual(first.league_season, self.sdl_this)
        self.assertEqual(first.region, self.zapad)
        self.assertEqual(first.season, "2026/2027")
        self.assertFalse(first.is_fsdl)
        self.assertEqual(second.league_season, self.sdl_last)
        self.assertEqual(second.region, self.stred)
        self.assertTrue(second.is_fsdl)
        self.assertEqual(untouched.region, self.zapad)

    def test_league_choice_must_match_season(self):
        tournament = self.make_tournament(1, season_ref=self.this_season)

        response = self.client.post(
            self.url,
            self.row(tournament, season=self.this_season, league=self.sdl_last),
            follow=True,
        )

        self.assertContains(response, "Preskočené turnaje s ligou mimo vybranej sezóny: 1.")
        tournament.refresh_from_db()
        self.assertEqual(tournament.season_ref, self.this_season)
        self.assertIsNone(tournament.league_season)
        self.assertFalse(AuditLog.objects.exists())

    def test_region_from_other_league_season_is_skipped(self):
        tournament = self.make_tournament(1, season_ref=self.this_season)
        data = self.row(
            tournament,
            season=self.last_season,
            league=self.jdl_last,
            region=self.stred,
            publication=Tournament.PUBLICATION_VISIBLE,
        )
        data["fsdl_tournament_ids"] = [tournament.pk]

        response = self.client.post(self.url, data, follow=True)

        self.assertContains(response, "Preskočené turnaje s regiónom mimo vybranej sezóny: 1.")
        tournament.refresh_from_db()
        self.assertEqual(tournament.season_ref, self.this_season)
        self.assertIsNone(tournament.league_season)
        self.assertFalse(tournament.is_fsdl)
        self.assertEqual(tournament.publication, Tournament.PUBLICATION_INHERIT)

    def test_unassigned_clears_league_and_region_but_keeps_the_text(self):
        tournament = self.make_tournament(1, league_season=self.sdl_last, region=self.stred)

        self.client.post(self.url, self.row(tournament, league=self.sdl_last, region=self.stred))

        tournament.refresh_from_db()
        self.assertIsNone(tournament.season_ref)
        self.assertIsNone(tournament.league_season)
        self.assertIsNone(tournament.region)
        self.assertEqual(tournament.season, "2025/2026")

    def test_saving_keeps_a_league_season_that_has_no_season(self):
        odd = self.make_league_season(self.sdl, "Jar 2020")
        tournament = self.make_tournament(1, league_season=odd, season="Jar 2020")
        page = self.client.get(self.url)
        self.assertContains(page, f'<option value="{odd.pk}" selected>')

        self.client.post(self.url, self.row(tournament, league=odd))

        tournament.refresh_from_db()
        self.assertEqual(tournament.league_season, odd)

    def test_deleted_choice_or_missing_field_never_clears_the_assignment(self):
        tournament = self.make_tournament(1, league_season=self.sdl_last, region=self.stred)
        deleted = self.row(tournament, season=self.last_season) | {f"season_{tournament.pk}": 99999}

        for data in (deleted, {"tournament_ids": [tournament.pk, "x"]}):
            with self.subTest(data=data):
                self.assertEqual(self.client.post(self.url, data).status_code, 302)
                tournament.refresh_from_db()
                self.assertEqual(tournament.league_season, self.sdl_last)
                self.assertEqual(tournament.region, self.stred)


class PublicationColumnTests(TournamentsAdminTestCase):
    def test_saving_changes_only_the_listed_tournaments_and_audits(self):
        target = self.make_tournament(7)
        other = self.make_tournament(8)

        self.client.post(
            self.url,
            {
                "tournament_ids": [target.pk],
                f"tournament_{target.pk}": Tournament.PUBLICATION_VISIBLE,
                f"tournament_{other.pk}": Tournament.PUBLICATION_HIDDEN,
            },
        )

        target.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(target.publication, Tournament.PUBLICATION_VISIBLE)
        self.assertEqual(other.publication, Tournament.PUBLICATION_INHERIT)
        self.assertEqual(
            AuditLog.objects.get(action="publication.changed").summary,
            "turnaje: Turnaj 07: inherit → visible",
        )


class PermissionTests(TournamentsAdminTestCase):
    def test_publication_column_readonly_without_permission(self):
        self.login("manage_accreditation")
        tournament = self.make_tournament(1)

        page = self.client.get(self.url)
        self.assertContains(page, f'name="season_{tournament.pk}"')
        self.assertNotContains(page, f'name="tournament_{tournament.pk}"')
        self.assertContains(page, "Podľa kategórie Turnaje")

        self.client.post(
            self.url,
            self.row(tournament, season=self.last_season, publication=Tournament.PUBLICATION_VISIBLE),
        )
        tournament.refresh_from_db()
        self.assertEqual(tournament.season_ref, self.last_season)
        self.assertEqual(tournament.publication, Tournament.PUBLICATION_INHERIT)

    def test_season_columns_readonly_without_accreditation_permission(self):
        self.login("manage_publication")
        tournament = self.make_tournament(1, league_season=self.sdl_last, region=self.stred)

        page = self.client.get(self.url)
        for field in ("season", "league", "region"):
            self.assertNotContains(page, f'name="{field}_{tournament.pk}"')
        self.assertNotContains(page, "fsdl_tournament_ids")
        self.assertContains(page, "Stred")
        self.assertNotContains(page, reverse("league_catalog"))

        data = self.row(
            tournament, season=self.this_season, publication=Tournament.PUBLICATION_VISIBLE
        )
        data["fsdl_tournament_ids"] = [tournament.pk]
        self.client.post(self.url, data)
        tournament.refresh_from_db()
        self.assertEqual(tournament.league_season, self.sdl_last)
        self.assertFalse(tournament.is_fsdl)
        self.assertEqual(tournament.publication, Tournament.PUBLICATION_VISIBLE)

    def test_pages_need_a_permission(self):
        self.login()
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url).status_code, 403)
        self.login("manage_publication")
        self.assertEqual(self.client.get(reverse("league_catalog")).status_code, 403)

    def test_hub_links(self):
        self.assertContains(self.client.get(reverse("management_hub")), reverse("league_catalog"))
        self.login("manage_publication")
        hub = self.client.get(reverse("management_hub"))
        self.assertContains(hub, self.url)
        self.assertNotContains(hub, reverse("league_catalog"))


class ListTests(TournamentsAdminTestCase):
    def test_old_urls_redirect(self):
        for name in ("judge_activity_tournament_management", "publication_tournaments"):
            with self.subTest(name=name):
                self.assertRedirects(
                    self.client.get(reverse(name) + "?q=Turnaj+07"),
                    self.url + "?q=Turnaj+07",
                    status_code=301,
                )

    def test_lists_results_feedback_and_activity_tournaments_once(self):
        self.make_tournament(1, "Výsledky")
        self.make_tournament(2, "Prázdny", results=False)
        with_feedback = self.make_tournament(3, "Väzba", results=False)
        judge = JudgeProfile.objects.create(name="Jana")
        for number in range(2):
            Feedback.objects.create(
                tournament=with_feedback,
                judge_profile=judge,
                source_type=Feedback.SOURCE_TEAM,
                source_feedback_id=str(number),
                idempotency_key=f"key-{number}",
            )
        with_activity = self.make_tournament(4, "Aktivita", results=False)
        for number in range(2):
            activity = self.make_activity(with_activity, number)
            JudgeActivityStat.objects.create(activity_tournament=activity, judge_profile=judge)

        response = self.client.get(self.url)

        self.assertEqual(
            {t.name: t.judge_count for t in response.context["tournaments"]},
            {"Výsledky": 0, "Väzba": 0, "Aktivita": 1},
        )

    def test_list_is_paged(self):
        for number in range(51):
            self.make_tournament(number)
        response = self.client.get(self.url)
        self.assertEqual(len(response.context["tournaments"]), 50)
        self.assertEqual(response.context["page_obj"].paginator.count, 51)

    def test_filters(self):
        self.make_tournament(1, "Prvý", short_name="PRV", league_season=self.sdl_this)
        self.make_tournament(2, "Druhý", league_season=self.jdl_last)
        self.make_tournament(3, "Tretí", season_ref=self.last_season)

        self.assertEqual(self.names(q="PRV"), ["Prvý"])
        self.assertEqual(self.names(season=self.last_season.slug), ["Druhý", "Tretí"])
        self.assertEqual(self.names(season="2026/2027"), ["Prvý"])
        self.assertEqual(self.names(league="jdl-1-kat"), ["Druhý"])

    def test_unassigned_filter(self):
        self.make_tournament(1, "Zaradený", season_ref=self.last_season)
        self.make_tournament(2, "Nezaradený", season="2019/2020")
        self.assertEqual(self.names(unassigned="1"), ["Nezaradený"])

    def test_tabbycat_note_only_when_the_season_differs(self):
        tournament = self.make_tournament(
            1, season_ref=self.last_season, source_season="2024/2025"
        )
        self.assertContains(self.client.get(self.url), "Tabbycat: 2024/2025")
        tournament.source_season = "2025/2026"
        tournament.save()
        self.assertNotContains(self.client.get(self.url), "Tabbycat: 2025/2026")


class LeagueCatalogTests(TournamentsAdminTestCase):
    def test_catalog_lists_leagues_and_not_tournaments(self):
        self.make_tournament(1, "Season Managed Open")
        response = self.client.get(reverse("league_catalog"))
        self.assertContains(response, "Ligy a sezóny")
        self.assertContains(response, "JDL 1. kat")
        self.assertContains(response, "Stred")
        self.assertNotContains(response, "Season Managed Open")

    def test_add_and_delete_keep_the_selected_league(self):
        url = reverse("league_catalog") + "?league=jdl-1-kat"
        response = self.client.post(
            url, {"action": "add_region", "season_id": self.jdl_last.pk, "name": "Východ"}
        )
        self.assertRedirects(response, url)
        region = ActivitySeasonRegion.objects.get(season=self.jdl_last, name="Východ")
        self.client.post(url, {"action": "delete_region", "region_id": region.pk})
        self.assertFalse(ActivitySeasonRegion.objects.filter(pk=region.pk).exists())
