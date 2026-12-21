"""The site shell ("Dve dvere"): areas, header menus and the public Domov."""

from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.template.loader import render_to_string
from django.contrib.auth.models import Group, Permission
from django.test import RequestFactory, TestCase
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
        # Only the review queue is visible, so that is the home; no 403 loop.
        decider = get_user_model().objects.create_user("decider", password="pw-123456789")
        decider.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="registry", codename="decide_accreditationproposal"
            )
        )
        self.client.force_login(decider)
        self.assertRedirects(
            self.client.get(reverse("dashboard")),
            reverse("accreditation_proposal_list"),
            fetch_redirect_response=False,
        )

    def test_dashboard_without_any_menu_is_forbidden(self):
        nobody = get_user_model().objects.create_user("nobody", password="pw-123456789")
        self.client.force_login(nobody)
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 403)

    def test_statistics_shows_season_tables(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("statistics_dashboard"), follow=True)
        self.assertContains(response, "Debaty podľa sezóny")
        self.assertContains(response, "<h2>Sezóny</h2>", html=True)
