"""Public Tézy: the motion archive and side success."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from registry.api.ingest import results
from registry.models import Debate, DebateTeam, Motion, Tournament
from registry.tests.test_api_results import example_payload
from registry.tests.test_public_tournaments import configure


def second_payload():
    payload = example_payload()
    payload["tournament"].update(id=69, name="Second Cup", slug="second-cup", short_name="SC")
    payload["tournament"]["season"] = "2025/2026"
    payload["tournament"]["starts_on"] = "2025-11-21"
    payload["tournament"]["ends_on"] = "2025-11-22"
    for round_ in payload["rounds"]:
        for motion in round_["motions"]:
            motion["text"] = motion["text"].replace("This House would", "Second Cup motion")
    return payload


class PublicMotionTests(TestCase):
    def setUp(self):
        self.tournament = results.ingest(example_payload(), "results-1").obj
        self.url = reverse("motion_archive")

    def staff(self):
        admin = get_user_model().objects.create_user("admin", password="pw-123456789")
        admin.groups.add(Group.objects.get(name="superadmin"))
        return admin

    def test_category_off_is_404(self):
        configure(tournaments=True, motions=True)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_private_site_sends_visitors_to_login(self):
        configure(site_public=False, tournaments=True, motions=True, motion_statistics=True)
        response = self.client.get(self.url)
        self.assertRedirects(response, f"{reverse('login')}?next={self.url}", fetch_redirect_response=False)

    def test_signed_in_audience(self):
        configure(tournaments=True, motions=True, motion_statistics="signed_in")
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_login(get_user_model().objects.create_user("member", password="pw-123456789"))
        self.assertContains(self.client.get(self.url), "This House would Kolo 1")

    def test_archive_lists_motions_with_info_slide_and_tournament(self):
        configure(tournaments=True, motions=True, motion_statistics=True)
        response = self.client.get(self.url)
        self.assertContains(response, "This House would Kolo 1")
        self.assertContains(response, "This House would Finále")
        self.assertContains(response, '<details class="motion-info"><summary>Info slide</summary><p>Info 1</p></details>')
        self.assertContains(response, reverse("tournament_detail", args=[self.tournament.pk]))
        self.assertContains(response, "Results Open")
        self.assertContains(response, "Kolo 2")
        self.assertContains(response, "21. 11. 2026")
        self.assertContains(response, "SDL")
        self.assertContains(response, "2026/2027")

    def test_html_info_slides_show_as_text(self):
        configure(tournaments=True, motions=True, motion_statistics=True)
        detail = reverse("tournament_detail", args=[self.tournament.pk])
        cases = (
            (
                '<p>Pr&aacute;vo&nbsp;<b>veta</b></p>\n<ul><li>jeden</li><li>dva</li></ul><p>a &lt;b&gt; c<br>koniec</p>',
                "<p>Právo veta<br>jeden<br>dva<br>a &lt;b&gt; c<br>koniec</p>",
            ),
            ("x < y\nR&amp;D", "<p>x &lt; y<br>R&amp;amp;D</p>"),
        )
        for info_slide, expected in cases:
            Motion.objects.update(info_slide=info_slide)
            for url in (self.url, f"{detail}?tab=tezy"):
                with self.subTest(info_slide=info_slide, url=url):
                    self.assertContains(self.client.get(url), f"<summary>Info slide</summary>{expected}</details>")
        Motion.objects.update(info_slide="<p><br></p>")
        for url in (self.url, f"{detail}?tab=tezy"):
            self.assertNotContains(self.client.get(url), "Info slide")

    def test_motion_text_needs_the_motions_category_of_its_tournament(self):
        configure(tournaments=True, motion_statistics=True)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "This House would")
        self.assertNotContains(response, "Info 1")
        self.assertContains(response, "Takému filtru nezodpovedá žiadna téza.")
        # The season line has no motion text and still counts the debates.
        self.assertContains(response, "Súhlas 4 – Nesúhlas 0")

        # One tournament may publish its motions on its own; the other not.
        results.ingest(second_payload(), "results-2")
        configure(tournaments=True, motions=True, motion_statistics=True)
        Tournament.objects.filter(pk=self.tournament.pk).update(publication=Tournament.PUBLICATION_SIGNED_IN)
        response = self.client.get(self.url)
        self.assertContains(response, "Second Cup motion Kolo 1")
        self.assertNotContains(response, "This House would")

    def test_hidden_tournament_is_left_out(self):
        results.ingest(second_payload(), "results-2")
        configure(tournaments=True, motions=True, motion_statistics=True)
        Tournament.objects.filter(pk=self.tournament.pk).update(publication=Tournament.PUBLICATION_HIDDEN)
        response = self.client.get(self.url)
        self.assertContains(response, "Second Cup motion Kolo 1")
        self.assertNotContains(response, "This House would")
        self.assertNotContains(response, "2026/2027")

    def test_side_counts_leave_out_forfeits_and_byes(self):
        configure(tournaments=True, motions=True, motion_statistics=True)
        kolo1 = Motion.objects.get(tournament=self.tournament, text="This House would Kolo 1")
        debates = list(Debate.objects.filter(motion=kolo1).order_by("source_id"))
        self.assertEqual(len(debates), 2)
        # The first debate: Nesúhlas won instead.
        DebateTeam.objects.filter(debate=debates[0], side=0).update(win=False)
        DebateTeam.objects.filter(debate=debates[0], side=1).update(win=True)
        # Only Kolo 1 is listed; the season line still counts every motion.
        response = self.client.get(self.url, {"q": "Kolo 1"})
        self.assertContains(response, "Súhlas 1 – Nesúhlas 1", count=2)  # desktop cell + phone line
        self.assertContains(response, "Súhlas 3 – Nesúhlas 1")  # the season line

        # A forfeit no longer counts.
        Debate.objects.filter(pk=debates[0].pk).update(forfeit=True)
        response = self.client.get(self.url, {"q": "Kolo 1"})
        self.assertContains(response, "Súhlas 1 – Nesúhlas 0", count=2)
        self.assertContains(response, "Súhlas 3 – Nesúhlas 0")

        # A bye: one team alone, marked as the winner, never counts.
        bye = Debate.objects.create(tournament=self.tournament, round=kolo1.round, motion=kolo1, source_id=999)
        DebateTeam.objects.create(
            tournament=self.tournament,
            debate=bye,
            team=debates[1].sides.first().team,
            side=DebateTeam.SIDE_BYE,
            win=True,
        )
        response = self.client.get(self.url, {"q": "Kolo 1"})
        self.assertContains(response, "Súhlas 1 – Nesúhlas 0", count=2)
        self.assertContains(response, "Súhlas 3 – Nesúhlas 0")

    def test_filters(self):
        results.ingest(second_payload(), "results-2")
        configure(tournaments=True, motions=True, motion_statistics=True)
        found = self.client.get(self.url, {"q": "kolo 2"})
        self.assertContains(found, "This House would Kolo 2")
        self.assertContains(found, "Second Cup motion Kolo 2")
        self.assertNotContains(found, "Kolo 1</p>")

        season = self.client.get(self.url, {"sezona": "2025-2026"})
        self.assertContains(season, "Second Cup motion Kolo 1")
        self.assertNotContains(season, "This House would")

        elims = self.client.get(self.url, {"kolo": "vyradovacie"})
        self.assertContains(elims, "This House would Finále")
        self.assertNotContains(elims, "This House would Kolo 1")
        prelims = self.client.get(self.url, {"kolo": "zakladne"})
        self.assertContains(prelims, "This House would Kolo 1")
        self.assertNotContains(prelims, "Finále</p>")

        self.assertNotContains(self.client.get(self.url, {"liga": "nic"}), "This House would")

    def test_paging(self):
        from registry import public_motions

        configure(tournaments=True, motions=True, motion_statistics=True)
        original = public_motions.PAGE_SIZE
        public_motions.PAGE_SIZE = 2
        try:
            first = self.client.get(self.url, {"q": "House"})
            self.assertContains(first, "Strana 1 z 2")
            self.assertContains(first, "?q=House&amp;strana=2")
            second = self.client.get(self.url, {"q": "House", "strana": 2})
            self.assertContains(second, "This House would Finále")
        finally:
            public_motions.PAGE_SIZE = original

    def test_staff_see_everything_with_markers(self):
        self.client.force_login(self.staff())
        response = self.client.get(self.url)
        self.assertContains(response, "Skryté verejne: archív téz vidia len správcovia.")
        self.assertContains(response, "This House would Kolo 1")
        self.assertContains(response, '<span class="hidden-chip">Len správcovia</span>')

    def test_menu_and_domov(self):
        configure(tournaments=True, motions=True)
        home = self.client.get("/")
        self.assertNotContains(home, f'href="{self.url}"')

        configure(tournaments=True, motions=True, motion_statistics=True)
        home = self.client.get("/")
        self.assertContains(home, f'href="{self.url}"')
        self.assertContains(home, ">Tézy</a>")
