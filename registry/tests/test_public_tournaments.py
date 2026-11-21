"""Public tournament pages: list, tournament header and the gated tabs."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from registry.api.ingest import results
from registry.models import PublicationSettings, Tournament
from registry.tests.test_api_results import example_payload


def configure(*, site_public=True, **audiences):
    row = PublicationSettings.load()
    row.site_public = site_public
    row.categories = {key: ("public" if value is True else value) for key, value in audiences.items()}
    row.save()


class PublicTournamentTests(TestCase):
    def setUp(self):
        self.tournament = results.ingest(example_payload(), "results-1").obj
        self.list_url = reverse("tournament_list")
        self.detail_url = reverse("tournament_detail", args=[self.tournament.pk])

    def staff(self):
        admin = get_user_model().objects.create_user("admin", password="pw-123456789")
        admin.groups.add(Group.objects.get(name="superadmin"))
        return admin

    def test_private_site_sends_visitors_to_login(self):
        configure(site_public=False, tournaments=True)
        response = self.client.get(self.detail_url)
        self.assertRedirects(response, f"{reverse('login')}?next={self.detail_url}", fetch_redirect_response=False)
        self.assertEqual(self.client.get(self.list_url).status_code, 302)

    def test_tournaments_off_is_404(self):
        configure()
        self.assertEqual(self.client.get(self.list_url).status_code, 404)
        self.assertEqual(self.client.get(self.detail_url).status_code, 404)

    def test_tournament_without_sections_shows_only_its_header(self):
        configure(tournaments=True)
        listing = self.client.get(self.list_url)
        self.assertContains(listing, "Results Open")
        self.assertContains(listing, self.detail_url)
        detail = self.client.get(self.detail_url)
        self.assertContains(detail, "Results Open")
        self.assertContains(detail, "Výsledky tohto turnaja zatiaľ nie sú zverejnené")
        self.assertNotContains(detail, "Speaker A1")

    def test_team_tab_hides_anonymous_speakers_and_institutions(self):
        configure(tournaments=True, team_tab=True)
        response = self.client.get(self.detail_url)
        self.assertContains(response, 'aria-current="page">Tímy</a>')
        self.assertContains(response, "Gymnázium Alfa A")
        self.assertContains(response, "Speaker A1")
        self.assertNotContains(response, "Speaker A2")
        self.assertContains(response, "Anonymný rečník")
        self.assertContains(response, "Výhry")
        self.assertContains(response, "Balloty")
        self.assertContains(response, "Rečnícke body")
        self.assertNotContains(response, "Súčet rozdielov")
        self.assertNotContains(response, ">Rečníci</a>")
        # Gymnázium Alfa A: 2 wins; ballots counted from the debates (2 + 1).
        row = response.content.decode().split("Gymnázium Alfa A")[1].split("</tr>")[0]
        self.assertIn(">2<", row)
        self.assertIn(">3<", row)

    def test_speaker_scores_need_their_own_category(self):
        configure(tournaments=True, speaker_tab=True)
        response = self.client.get(self.detail_url, {"tab": "recnici"})
        self.assertContains(response, "Speaker C3")
        self.assertNotContains(response, "Priemer")

        configure(tournaments=True, speaker_tab=True, speaker_scores=True)
        response = self.client.get(self.detail_url, {"tab": "recnici"})
        self.assertContains(response, "Priemer")
        self.assertContains(response, "74,5")

    def test_speaker_columns_follow_the_tournament_preferences(self):
        configure(tournaments=True, speaker_tab=True, speaker_scores=True)
        self.tournament.format["speaker_standings_precedence"] = ["trimmed_mean", "total"]
        self.tournament.save()
        standing = self.tournament.speaker_standings.filter(kind="substantive", speaker_category=None).first()
        standing.metrics = {"trimmed_mean": 73.25, "total": 149.0, "average": 74.5}
        standing.save()
        html = self.client.get(self.detail_url, {"tab": "recnici"}).content.decode()
        self.assertIn("Priemer bez min/max", html)
        self.assertLess(html.index("Priemer bez min/max"), html.index(">Súčet<"))
        self.assertIn("73,25", html)
        speakers = html.split('id="replies-heading"')[0]
        self.assertNotIn(">Priemer<", speakers)

    def test_round_results_with_and_without_panels_and_motions(self):
        configure(tournaments=True, round_results=True)
        response = self.client.get(self.detail_url, {"tab": "kola"})
        self.assertContains(response, '<details class="panel breaks-region round-details">')
        self.assertContains(response, "Kolo 1")
        self.assertContains(response, "Súhlas")
        self.assertContains(response, "hlasy 2/3")
        self.assertNotContains(response, "Chair Judge")
        self.assertNotContains(response, "This House would Kolo 1")

        configure(tournaments=True, round_results=True, adjudicators=True, motions=True)
        response = self.client.get(self.detail_url, {"tab": "kola"})
        self.assertContains(response, "Chair Judge (predseda)")
        self.assertContains(response, "This House would Kolo 1")

    def test_motions_tab(self):
        configure(tournaments=True, motions=True)
        motions = self.client.get(self.detail_url, {"tab": "tezy"})
        self.assertContains(motions, "This House would Kolo 1")
        self.assertContains(motions, "Info slide")
        self.assertContains(motions, "Info 1")

    def test_break_tab_only_with_elimination_rounds(self):
        from registry.models import Round

        configure(tournaments=True, breaks=True)
        has_elims = Round.objects.filter(
            tournament=self.tournament, stage=Round.STAGE_ELIMINATION, debates__isnull=False
        ).exists()
        response = self.client.get(self.detail_url, {"tab": "postup"})
        if has_elims:
            self.assertContains(response, "Postup: Open")
        Round.objects.filter(tournament=self.tournament, stage=Round.STAGE_ELIMINATION).delete()
        response = self.client.get(self.detail_url, {"tab": "postup"})
        self.assertNotContains(response, ">Postup</a>")

    def test_audience_levels(self):
        configure(tournaments="signed_in", team_tab="signed_in")
        self.assertEqual(self.client.get(self.detail_url).status_code, 404)
        member = get_user_model().objects.create_user("member", password="pw-123456789")
        self.client.force_login(member)
        self.assertContains(self.client.get(self.detail_url), "Speaker A1")

    def test_tournament_exception_for_signed_in_users(self):
        configure(tournaments=True, team_tab=True)
        self.tournament.publication = Tournament.PUBLICATION_SIGNED_IN
        self.tournament.save()
        self.assertEqual(self.client.get(self.detail_url).status_code, 404)

    def test_staff_see_everything_with_markers(self):
        self.client.force_login(self.staff())
        response = self.client.get(self.detail_url)
        self.assertContains(response, "Skryté verejne: turnaj vidia len správcovia.")
        self.assertContains(response, "· len správcovia")
        self.assertContains(response, "Speaker A2")
        listing = self.client.get(self.list_url)
        self.assertContains(listing, "Len správcovia")

    def test_menu_and_domov_offer_tournaments(self):
        configure(tournaments=True)
        home = self.client.get("/")
        self.assertContains(home, f'href="{self.list_url}"')
        self.assertContains(home, "Výsledky kôl, poradie tímov a rečníkov")

        configure()
        self.assertNotContains(self.client.get("/"), f'href="{self.list_url}"')

    def test_list_filters(self):
        configure(tournaments=True)
        self.assertContains(self.client.get(self.list_url, {"q": "Results"}), "Results Open")
        self.assertNotContains(self.client.get(self.list_url, {"q": "Nič také"}), "Results Open")
