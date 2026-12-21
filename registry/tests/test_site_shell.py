"""The site shell ("Dve dvere"): areas, header menus and the public Domov."""

from django.contrib.auth import get_user_model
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
        self.assertRedirects(self.client.get("/"), "/sprava/")

    def test_staff_can_switch_areas(self):
        self.client.force_login(self.admin)
        home = self.client.get("/?vysledky")
        self.assertContains(home, 'class="area-switch" href="/sprava/"')
        self.assertContains(home, 'href="/?vysledky"')
        self.assertNotContains(home, "topbar--admin")
        self.assertEqual(home.context["nav"].area, navigation.AREA_RESULTS)

        dashboard = self.client.get("/sprava/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "topbar--admin")
        self.assertContains(dashboard, 'class="area-switch" href="/?vysledky"')
        labels = [str(item["label"]) for item in dashboard.context["nav"].menu]
        self.assertIn("Prehľad", labels)
        self.assertIn("Nástroje", labels)

    def test_signed_in_member_without_permissions_has_no_switch(self):
        member = get_user_model().objects.create_user("member", password="pw-123456789")
        self.client.force_login(member)
        response = self.client.get("/")
        self.assertNotContains(response, 'area-switch')
        self.assertEqual(response.context["nav"].admin_menu, [])

    def test_viewer_menu_respects_permissions(self):
        viewer = get_user_model().objects.create_user("viewer", password="pw-123456789")
        viewer.user_permissions.add(
            Permission.objects.get(content_type__app_label="registry", codename="view_dashboard")
        )
        self.client.force_login(viewer)
        response = self.client.get("/sprava/")
        labels = [str(item["label"]) for item in response.context["nav"].menu]
        self.assertEqual(labels, ["Prehľad"])
