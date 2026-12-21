"""The site shell ("Dve dvere"): areas, header menus and the public Domov."""

from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.template.loader import render_to_string
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import resolve, reverse

from registry import navigation
from registry.models import PublicationSettings


def configure(*, site_public=False, **categories):
    row = PublicationSettings.load()
    row.site_public = site_public
    row.categories = {key: True for key, on in categories.items() if on}
    row.save()




class AreaTests(TestCase):
    def area(self, path):
        request = RequestFactory().get(path)
        request.resolver_match = resolve(path)
        return navigation.area_for(request)

    def test_dashboard_lives_under_sprava(self):
        self.assertEqual(reverse("dashboard"), "/sprava/")
        self.assertEqual(reverse("public_home"), "/")

    def test_areas(self):
        self.assertEqual(self.area("/"), navigation.AREA_RESULTS)
        self.assertEqual(self.area(reverse("season_overview")), navigation.AREA_RESULTS)
        self.assertEqual(self.area("/sprava/"), navigation.AREA_ADMIN)
        self.assertEqual(self.area(reverse("publication_settings")), navigation.AREA_ADMIN)
        self.assertEqual(self.area(reverse("judge_list")), navigation.AREA_ADMIN)
        self.assertIsNone(self.area(reverse("login")))


class HeaderTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user("admin", password="pw-123456789")
        self.admin.groups.add(Group.objects.get(name="superadmin"))
        configure(site_public=True)

    def test_anonymous_sees_results_menu_and_sign_in(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'area-switch')
        self.assertContains(response, "Prihlásiť sa")
        self.assertNotContains(response, "topbar--admin")

    def test_staff_land_in_sprava(self):
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.get("/"), "/judges/", fetch_redirect_response=False)
        self.assertRedirects(
            self.client.get("/sprava/"), reverse("judge_list"), fetch_redirect_response=False
        )

    def test_staff_can_switch_areas(self):
        self.client.force_login(self.admin)
        home = self.client.get("/?vysledky")
        self.assertContains(home, 'class="area-switch" href="/judges/"')
        self.assertContains(home, 'href="/?vysledky"')
        self.assertNotContains(home, "topbar--admin")
        self.assertEqual(home.context["nav"].area, navigation.AREA_RESULTS)

        dashboard = self.client.get("/sprava/", follow=True)
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "topbar--admin")
        self.assertContains(dashboard, 'class="area-switch" href="/?vysledky"')
        labels = [str(item["label"]) for item in dashboard.context["nav"].menu]
        self.assertEqual(labels[0], "Rozhodcovia")
        self.assertNotIn("Prehľad", labels)
        self.assertIn("Nástroje", labels)

    def test_signed_in_member_without_permissions_has_no_switch(self):
        member = get_user_model().objects.create_user("member", password="pw-123456789")
        self.client.force_login(member)
        response = self.client.get("/")
        self.assertNotContains(response, 'area-switch')
        self.assertEqual(response.context["nav"].admin_menu, [])

    def test_brand_falls_back_to_public_home_when_admin_menu_is_empty(self):
        nav = SimpleNamespace(in_admin=True, admin_menu=[], can_switch=False, menu=[])
        request = RequestFactory().get("/judges/")
        request.user = AnonymousUser()
        html = render_to_string("registry/base.html", {"nav": nav}, request=request)
        self.assertIn('class="brand" href="/?vysledky"', html)

    def test_viewer_menu_respects_permissions(self):
        viewer = get_user_model().objects.create_user("viewer", password="pw-123456789")
        viewer.user_permissions.add(
            Permission.objects.get(content_type__app_label="registry", codename="view_judgeprofile")
        )
        self.client.force_login(viewer)
        response = self.client.get(reverse("judge_list"))
        labels = [str(item["label"]) for item in response.context["nav"].menu]
        self.assertEqual(labels, ["Rozhodcovia", "Aktivita"])
        self.assertNotContains(response, ">Prehľad<")

    def test_dashboard_sends_user_without_judge_list_to_their_home(self):
        # Only the records page is visible, so that is the home; no 403 loop.
        decider = get_user_model().objects.create_user("decider", password="pw-123456789")
        decider.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="registry", codename="view_feedback"
            )
        )
        self.client.force_login(decider)
        self.assertRedirects(
            self.client.get(reverse("dashboard")),
            reverse("feedback_list"),
            fetch_redirect_response=False,
        )

    def test_dashboard_without_any_menu_is_forbidden(self):
        nobody = get_user_model().objects.create_user("nobody", password="pw-123456789")
        self.client.force_login(nobody)
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 403)

    def test_statistics_tab_is_active_and_season_tables_moved_off_progress(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("statistics_dashboard"), follow=True)
        self.assertEqual(response.context["view_mode"], "overview")
        self.assertContains(
            response, '<a href="?view=overview" aria-current="page">'
        )
        progress = self.client.get(reverse("debate_activity_list") + "?view=stats")
        self.assertNotContains(progress, "Debaty podľa sezóny")
        self.assertNotContains(progress, "<h2>Sezóny</h2>", html=True)
        ranking = self.client.get(reverse("accreditation_assessor_ranking"))
        self.assertContains(ranking, "view=overview")

    def test_statistics_import_and_record_sections_follow_permissions(self):
        url = reverse("debate_activity_list") + "?view=overview"
        only_judges = self._user_with("view_judgeprofile")
        self.client.force_login(only_judges)
        response = self.client.get(url)
        self.assertNotContains(response, "Posledné importy")
        self.assertNotContains(response, "Najnovšie záznamy")
        both = self._user_with("view_judgeprofile", "view_importevent", "view_feedback")
        self.client.force_login(both)
        response = self.client.get(url)
        self.assertContains(response, "Posledné importy")
        self.assertContains(response, "Všetky importy")
        self.assertContains(response, "Najnovšie záznamy")
        self.assertContains(response, "Všetky záznamy")

    def test_statistics_recent_records_query_count_is_flat(self):
        from registry.models import Feedback, JudgeProfile, Tournament

        self.client.force_login(self._user_with("view_judgeprofile", "view_feedback"))
        url = reverse("debate_activity_list") + "?view=overview"

        def add(n):
            for i in range(n):
                judge = JudgeProfile.objects.create(name=f"Judge {n}-{i}")
                source = JudgeProfile.objects.create(name=f"Source {n}-{i}")
                tournament = Tournament.objects.create(
                    source_system="test",
                    tabbycat_id=9000 + n * 100 + i,
                    slug=f"t-{n}-{i}",
                    name=f"T {n}-{i}",
                    season="2026/2027",
                )
                Feedback.objects.create(
                    source_system="test",
                    source_feedback_id=f"f-{n}-{i}",
                    idempotency_key=f"stats:{n}:{i}",
                    judge_profile=judge,
                    source_judge_profile=source,
                    tournament=tournament,
                    source_type=Feedback.SOURCE_ADJUDICATOR,
                    raw_payload_hash=f"h-{n}-{i}",
                )

        add(1)
        with CaptureQueriesContext(connection) as few:
            self.client.get(url)
        add(8)
        with CaptureQueriesContext(connection) as many:
            self.client.get(url)
        self.assertEqual(len(few), len(many))

    def _user_with(self, *codenames):
        user = get_user_model().objects.create_user(
            f"u{len(codenames)}{'-'.join(codenames)}", password="pw-123456789"
        )
        user.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="registry", codename__in=codenames
            )
        )
        return user

    def test_statistics_shows_season_tables(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("statistics_dashboard"), follow=True)
        self.assertContains(response, "Debaty podľa sezóny")
        self.assertContains(response, "<h2>Sezóny</h2>", html=True)
        for header in ("Posudky", "Pozitívne", "Negatívne", "Podiel pozitívnych", "Spätné väzby"):
            self.assertContains(response, f">{header}</th>")
        self.assertNotContains(response, ">Pomer</th>")

    def test_statistics_season_totals_row_and_facts(self):
        from registry.models import Feedback, JudgeProfile, Tournament

        judge = JudgeProfile.objects.create(name="Judge")
        rows = [
            ("2025/2026", Feedback.SOURCE_ADJUDICATOR, Feedback.ASSESSMENT_POSITIVE),
            ("2025/2026", Feedback.SOURCE_ADJUDICATOR, Feedback.ASSESSMENT_NEGATIVE),
            ("2025/2026", Feedback.SOURCE_TEAM, ""),
            ("2026/2027", Feedback.SOURCE_ADJUDICATOR, Feedback.ASSESSMENT_POSITIVE),
            ("2026/2027", Feedback.SOURCE_ADJUDICATOR, Feedback.ASSESSMENT_POSITIVE),
        ]
        for i, (season, source_type, assessment) in enumerate(rows):
            tournament, _ = Tournament.objects.get_or_create(
                source_system="test", slug=season.replace("/", "-"),
                defaults={"tabbycat_id": 8000 + i, "name": season, "season": season},
            )
            Feedback.objects.create(
                source_system="test", source_feedback_id=f"tot-{i}", idempotency_key=f"tot:{i}",
                judge_profile=judge, tournament=tournament, source_type=source_type,
                adjudicator_assessment=assessment, raw_payload_hash=f"tot-{i}",
            )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("debate_activity_list") + "?view=overview")
        self.assertEqual(
            response.context["season_totals"],
            {"adjudicator_count": 4, "team_count": 1, "positive_count": 3, "negative_count": 1},
        )
        self.assertContains(response, "<tfoot>")
        self.assertContains(response, "75 %")
        self.assertContains(response, "<span>4 posudky</span>", html=True)
        self.assertContains(response, "<span>1 spätná väzba</span>", html=True)
