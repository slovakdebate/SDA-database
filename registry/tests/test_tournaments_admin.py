"""Správa → Turnaje and Ligy a sezóny."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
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

    def original(self, tournament):
        """The hidden field with the values a row was rendered with."""
        page = self.client.get(self.url, {"q": tournament.name})
        value = next(t for t in page.context["tournaments"] if t == tournament).original
        self.assertContains(
            page, f'<input type="hidden" name="original_{tournament.pk}" value="{value}">'
        )
        return {f"original_{tournament.pk}": value}

    def row(self, tournament, *, season=None, league=None, region=None, publication=None):
        """The fields one table row posts when the form was opened just now."""
        data = self.original(tournament) | {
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


class StaleFormTests(TournamentsAdminTestCase):
    STALE = "Preskočené turnaje, ktoré medzitým zmenil niekto iný: 1."

    def setUp(self):
        super().setUp()
        self.tournament = self.make_tournament(1)

    def assign_elsewhere(self):
        """Someone else assigns the tournament after the form was opened."""
        self.tournament.league_season = self.sdl_last
        self.tournament.region = self.stred
        self.tournament.save()

    def test_untouched_row_of_an_old_form_is_ignored(self):
        data = self.row(self.tournament, publication=Tournament.PUBLICATION_INHERIT)
        self.assign_elsewhere()

        response = self.client.post(self.url, data, follow=True)

        self.assertNotContains(response, self.STALE)
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.league_season, self.sdl_last)
        self.assertEqual(self.tournament.region, self.stred)

    def test_changed_row_of_an_old_form_is_skipped(self):
        data = self.row(self.tournament, season=self.this_season)
        self.assign_elsewhere()

        response = self.client.post(self.url, data, follow=True)

        self.assertContains(response, self.STALE)
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.league_season, self.sdl_last)
        self.assertFalse(AuditLog.objects.exists())

    def test_fsdl_changed_elsewhere_is_kept(self):
        data = self.row(self.tournament)
        Tournament.objects.update(is_fsdl=True)
        self.client.post(self.url, data)
        self.tournament.refresh_from_db()
        self.assertTrue(self.tournament.is_fsdl)

    def test_stale_publication_does_not_block_the_season(self):
        data = self.row(
            self.tournament, season=self.last_season, publication=Tournament.PUBLICATION_VISIBLE
        )
        Tournament.objects.update(publication=Tournament.PUBLICATION_HIDDEN)

        response = self.client.post(self.url, data, follow=True)

        self.assertContains(response, self.STALE)
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.season_ref, self.last_season)
        self.assertEqual(self.tournament.publication, Tournament.PUBLICATION_HIDDEN)

    def test_stale_season_does_not_block_the_publication(self):
        data = self.row(
            self.tournament, season=self.this_season, publication=Tournament.PUBLICATION_VISIBLE
        )
        self.assign_elsewhere()

        response = self.client.post(self.url, data, follow=True)

        self.assertContains(response, self.STALE)
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.league_season, self.sdl_last)
        self.assertEqual(self.tournament.publication, Tournament.PUBLICATION_VISIBLE)

    def test_missing_or_malformed_original_skips_the_row(self):
        data = self.row(
            self.tournament, season=self.this_season, publication=Tournament.PUBLICATION_VISIBLE
        )
        key = f"original_{self.tournament.pk}"
        for value in (None, "", "x", "|||", "a|b|c|d|e", "|||0|inherit|"):
            with self.subTest(value=value):
                posted = {k: v for k, v in data.items() if k != key}
                if value is not None:
                    posted[key] = value
                response = self.client.post(self.url, posted, follow=True)
                self.assertContains(response, self.STALE)
                self.tournament.refresh_from_db()
                self.assertIsNone(self.tournament.season_ref)
                self.assertEqual(self.tournament.publication, Tournament.PUBLICATION_INHERIT)


class PublicationColumnTests(TournamentsAdminTestCase):
    def test_saving_changes_only_the_listed_tournaments_and_audits(self):
        target = self.make_tournament(7)
        other = self.make_tournament(8)

        self.client.post(
            self.url,
            self.original(target)
            | self.original(other)
            | {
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

    def query_count(self, method, *args):
        with CaptureQueriesContext(connection) as queries:
            method(self.url, *args)
        return len(queries)

    def test_query_count_does_not_grow_with_the_rows(self):
        first = self.make_tournament(1, league_season=self.sdl_last, region=self.stred)
        self.client.get(self.url)  # creates the settings row
        one_row = self.query_count(self.client.get)
        one_save = self.query_count(self.client.post, self.row(first, season=self.this_season))
        data = {"tournament_ids": []}
        for number in range(2, 12):
            tournament = self.make_tournament(
                number, league_season=self.sdl_last, region=self.stred
            )
            data = {**self.row(tournament, season=self.this_season),
                    **data, "tournament_ids": [*data["tournament_ids"], tournament.pk]}

        self.assertEqual(self.query_count(self.client.get), one_row)
        # Only the UPDATE itself is per row.
        self.assertEqual(self.query_count(self.client.post, data), one_save + 9)

    def test_who_sees_it_shows_only_when_the_choice_does_not_say_it(self):
        tournament = self.make_tournament(1)
        self.assertContains(self.client.get(self.url), "Kto vidí: Správcovia")
        tournament.publication = Tournament.PUBLICATION_HIDDEN
        tournament.save()
        self.assertNotContains(self.client.get(self.url), "Kto vidí")

    def test_filters(self):
        self.make_tournament(1, "Prvý", short_name="PRV", league_season=self.sdl_this)
        self.make_tournament(2, "Druhý", league_season=self.jdl_last)
        self.make_tournament(3, "Tretí", season_ref=self.last_season)

        self.assertEqual(self.names(q="PRV"), ["Prvý"])
        self.assertEqual(self.names(season=self.last_season.slug), ["Druhý", "Tretí"])
        self.assertEqual(self.names(season="2026/2027"), ["Prvý"])
        self.assertEqual(self.names(league="jdl-1-kat"), ["Druhý"])
        Tournament.objects.filter(name="Tretí").update(publication="hidden")
        self.assertEqual(self.names(publication="hidden"), ["Tretí"])
        self.assertEqual(len(self.names(publication="nonsense")), 3)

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

    def test_marks_the_selected_league_and_names_every_field(self):
        response = self.client.get(reverse("league_catalog") + "?league=jdl-1-kat")
        self.assertContains(response, 'class="is-selected"', count=1)
        self.assertContains(response, 'aria-label="Názov ligy JDL 1. kat"')
        self.assertNotContains(response, "Stred")  # a region of another league

    def test_delete_region_button_names_the_season(self):
        response = self.client.get(reverse("league_catalog") + "?league=sdl")
        self.assertContains(response, 'aria-label="Odobrať Stred, 2025/2026"')

    def test_add_and_delete_keep_the_selected_league(self):
        url = reverse("league_catalog") + "?league=jdl-1-kat"
        response = self.client.post(
            url, {"action": "add_region", "season_id": self.jdl_last.pk, "name": "Východ"}
        )
        self.assertRedirects(response, url)
        region = ActivitySeasonRegion.objects.get(season=self.jdl_last, name="Východ")
        self.client.post(url, {"action": "delete_region", "region_id": region.pk})
        self.assertFalse(ActivitySeasonRegion.objects.filter(pk=region.pk).exists())

    def rename_season(self, league_season, name):
        return self.client.post(
            reverse("league_catalog"),
            {"action": "rename_season", "season_id": league_season.pk, "name": name},
        )

    def test_renaming_a_season_moves_only_its_own_tournaments(self):
        moved = self.make_tournament(1, league_season=self.sdl_last)
        other = self.make_tournament(2, league_season=self.jdl_last)

        self.rename_season(self.sdl_last, "2024/2025")

        self.sdl_last.refresh_from_db()
        moved.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(self.sdl_last.season.name, "2024/2025")
        self.assertEqual((moved.season_ref.name, moved.season), ("2024/2025", "2024/2025"))
        self.assertEqual((other.season_ref, other.season), (self.last_season, "2025/2026"))

    def test_naming_a_season_properly_gives_its_tournaments_the_season(self):
        league_season = self.make_league_season(self.sdl, "Jar 2025")
        tournament = self.make_tournament(1, season="Jar 2025", league_season=league_season)
        self.assertIsNone(tournament.season_ref)

        self.rename_season(league_season, "2024/2025")

        tournament.refresh_from_db()
        self.assertEqual((tournament.season_ref.name, tournament.season), ("2024/2025", "2024/2025"))

    def test_renaming_to_a_free_name_keeps_the_season(self):
        tournament = self.make_tournament(1, league_season=self.sdl_last)

        self.rename_season(self.sdl_last, "Jar 2026")

        self.sdl_last.refresh_from_db()
        tournament.refresh_from_db()
        self.assertEqual(self.sdl_last.season, self.last_season)
        self.assertEqual((tournament.season_ref, tournament.season), (self.last_season, "2025/2026"))

    def test_saving_other_fields_does_not_apply_an_unsaved_name(self):
        tournament = self.make_tournament(1, league_season=self.sdl_last)

        self.sdl_last.name = "2024/2025"
        self.sdl_last.save(update_fields=["slug"])

        self.sdl_last.refresh_from_db()
        tournament.refresh_from_db()
        self.assertEqual(self.sdl_last.season, self.last_season)
        self.assertEqual(tournament.season_ref, self.last_season)
