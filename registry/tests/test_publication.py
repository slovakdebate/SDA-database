"""Zverejňovanie: what the public part of the site may show."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Group, Permission
from django.http import HttpResponse
from django.template import engines
from django.test import RequestFactory, TestCase
from django.urls import reverse

from registry.domain import publication
from registry.models import AuditLog, Person, PublicationSettings, Tournament


def perm(codename):
    return Permission.objects.get(content_type__app_label="registry", codename=codename)


def configure(*, site_public=False, retention=0, **categories):
    row = PublicationSettings.load()
    row.site_public = site_public
    row.retention_seasons = retention
    row.categories = {key: True for key, on in categories.items() if on}
    row.save()
    return row


class PolicyTests(TestCase):
    def setUp(self):
        self.anonymous = AnonymousUser()
        self.staff = get_user_model().objects.create_user("staff", password="pw-123456789")
        self.staff.user_permissions.add(perm("view_dashboard"))
        self.member = get_user_model().objects.create_user("member", password="pw-123456789")
        self.tournament = Tournament.objects.create(
            source_system="tabbycat-sda", tabbycat_id=1, slug="t", name="T", season="2026/2027"
        )

    def test_everything_is_off_by_default(self):
        for category in publication.CATEGORIES:
            self.assertFalse(publication.can_show(self.anonymous, category.key), category.key)
        self.assertFalse(PublicationSettings.load().site_public)

    def test_staff_always_see_everything(self):
        self.assertTrue(publication.can_show(self.staff, "debater_careers"))
        self.assertTrue(publication.can_show(self.staff, "team_tab", self.tournament))

    def test_category_needs_its_requirement(self):
        configure(site_public=True, team_tab=True)
        self.assertFalse(publication.can_show(self.anonymous, "team_tab"))
        configure(site_public=True, team_tab=True, tournaments=True)
        self.assertTrue(publication.can_show(self.anonymous, "team_tab"))

    def test_private_site_shows_categories_only_to_signed_in_users(self):
        configure(site_public=False, tournaments=True)
        self.assertFalse(publication.can_show(self.anonymous, "tournaments"))
        self.assertTrue(publication.can_show(self.member, "tournaments"))

    def test_hidden_tournament_never_shows(self):
        configure(site_public=True, tournaments=True, team_tab=True)
        self.tournament.publication = Tournament.PUBLICATION_HIDDEN
        self.tournament.save()
        self.assertFalse(publication.can_show(self.anonymous, "tournaments", self.tournament))
        self.assertFalse(publication.can_show(self.anonymous, "team_tab", self.tournament))

    def test_visible_tournament_still_needs_section_categories(self):
        configure(site_public=True)
        self.tournament.publication = Tournament.PUBLICATION_VISIBLE
        self.tournament.save()
        self.assertTrue(publication.can_show(self.anonymous, "tournaments", self.tournament))
        self.assertFalse(publication.can_show(self.anonymous, "team_tab", self.tournament))
        configure(site_public=True, team_tab=True)
        self.assertTrue(publication.can_show(self.anonymous, "team_tab", self.tournament))
        self.assertFalse(publication.can_show(self.anonymous, "team_tab"))  # other tournaments

    def test_audiences(self):
        configure(site_public=True)
        row = PublicationSettings.load()
        row.categories = {"tournaments": "public", "team_tab": "signed_in", "motions": "admin"}
        row.save()
        self.assertTrue(publication.can_show(self.anonymous, "tournaments"))
        self.assertFalse(publication.can_show(self.anonymous, "team_tab"))
        self.assertTrue(publication.can_show(self.member, "team_tab"))
        self.assertFalse(publication.can_show(self.member, "motions"))
        self.assertTrue(publication.can_show(self.staff, "motions"))

    def test_audience_is_never_wider_than_a_requirement(self):
        configure(site_public=True)
        row = PublicationSettings.load()
        row.categories = {"tournaments": "signed_in", "team_tab": "public"}
        row.save()
        self.assertEqual(publication.category_audience("team_tab"), publication.AUDIENCE_SIGNED_IN)
        self.assertFalse(publication.can_show(self.anonymous, "team_tab"))
        self.assertTrue(publication.can_show(self.member, "team_tab"))

    def test_private_site_keeps_public_categories_to_signed_in_users(self):
        row = PublicationSettings.load()
        row.categories = {"tournaments": "public"}
        row.save()
        self.assertFalse(publication.can_show(self.anonymous, "tournaments"))
        self.assertTrue(publication.can_show(self.member, "tournaments"))

    def test_tournament_for_signed_in_users_only(self):
        configure(site_public=True, tournaments=True, team_tab=True)
        self.tournament.publication = Tournament.PUBLICATION_SIGNED_IN
        self.tournament.save()
        self.assertFalse(publication.can_show(self.anonymous, "tournaments", self.tournament))
        self.assertTrue(publication.can_show(self.member, "team_tab", self.tournament))

    def test_old_boolean_settings_still_read(self):
        self.assertEqual(publication.normalize_audience(True), publication.AUDIENCE_PUBLIC)
        self.assertEqual(publication.normalize_audience(False), publication.AUDIENCE_ADMIN)
        self.assertEqual(publication.normalize_audience("bogus"), publication.AUDIENCE_ADMIN)

    def test_retention_hides_old_seasons(self):
        configure(site_public=True, tournaments=True, retention=1)
        old = Tournament.objects.create(
            source_system="tabbycat-sda", tabbycat_id=2, slug="o", name="Old", season="2019/2020"
        )
        self.assertFalse(publication.can_show(self.anonymous, "tournaments", old))

    def test_public_names_respect_hiding(self):
        person = Person.objects.create(name="Eva Nová", hide_name_publicly=True)
        self.assertEqual(str(publication.public_person_name(person, self.anonymous)), "Anonymný rečník")
        self.assertEqual(publication.public_person_name(person, self.staff), "Eva Nová")
        visible = Person.objects.create(name="Ján Malý")
        self.assertEqual(
            str(publication.public_person_name(visible, self.anonymous, anonymous=True)),
            "Anonymný rečník",
        )


class PublicViewGuardTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

        @publication.public_view("motions")
        def view(request):
            return HttpResponse("ok")

        self.view = view

    def call(self):
        request = self.factory.get("/vysledky/tezy/")
        request.user = AnonymousUser()
        return self.view(request)

    def test_private_site_sends_visitors_to_login(self):
        response = self.call()
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_hidden_category_is_404(self):
        from django.http import Http404

        configure(site_public=True)
        with self.assertRaises(Http404):
            self.call()

    def test_enabled_category_renders(self):
        configure(site_public=True, tournaments=True, motions=True)
        self.assertEqual(self.call().status_code, 200)


class TemplateHelperTests(TestCase):
    def render(self, user, source):
        request = RequestFactory().get("/")
        request.user = user
        template = engines["django"].from_string(source)
        return template.render({}, request).strip()

    def test_pub_in_templates(self):
        configure(site_public=True, tournaments=True)
        source = "{% if pub.tournaments %}T{% endif %}{% if pub.team_tab %}X{% endif %}{% if pub.hidden.team_tab %}H{% endif %}"
        self.assertEqual(self.render(AnonymousUser(), source), "TH")


class SettingsPageTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user("superadmin-user", password="pw-123456789")
        self.admin.groups.add(Group.objects.get(name="superadmin"))
        self.tournament = Tournament.objects.create(
            source_system="tabbycat-sda", tabbycat_id=1, slug="t", name="ZC263", season="2025/2026"
        )
        self.tournament.results_imported_at = self.tournament.created_at
        self.tournament.save()

    def test_superadmin_group_has_the_permission(self):
        self.assertTrue(self.admin.has_perm(publication.MANAGE_PERMISSION))

    def test_committee_without_permission_is_refused(self):
        user = get_user_model().objects.create_user("committee", password="pw-123456789")
        user.groups.add(Group.objects.get(name="accreditation_admin_committee"))
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("publication_settings")).status_code, 403)

    def test_page_shows_what_limits_a_category(self):
        configure(team_tab=True)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("publication_settings"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Teraz vidia len: Správcovia, lebo to isté platí pre: Turnaje")
        self.assertContains(response, 'name="category_team_tab" value="public" checked')

    def test_saving_settings_and_people_is_audited(self):
        hidden = Person.objects.create(name="Skrytá Osoba", hide_name_publicly=True)
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("publication_settings"),
            {
                "site_public": "1",
                "retention_seasons": "3",
                "category_tournaments": "public",
                "category_team_tab": "signed_in",
                "unhide_person": [hidden.pk],
            },
        )

        self.assertRedirects(response, reverse("publication_settings"))
        row = PublicationSettings.load()
        self.assertTrue(row.site_public)
        self.assertEqual(row.retention_seasons, 3)
        self.assertEqual(row.categories["team_tab"], "signed_in")
        self.assertEqual(row.categories["motions"], "admin")
        hidden.refresh_from_db()
        self.assertFalse(hidden.hide_name_publicly)
        entry = AuditLog.objects.get(action="publication.changed")
        self.assertIn("web verejný: False → True", entry.summary)
        self.assertIn("team_tab: admin → signed_in", entry.summary)
        self.assertIn("Skrytá Osoba", entry.summary)

    def test_main_page_lists_only_tournament_exceptions(self):
        Tournament.objects.create(
            source_system="tabbycat-sda", tabbycat_id=9, slug="x", name="Výnimka Open",
            season="2025/2026", publication=Tournament.PUBLICATION_HIDDEN,
        )
        self.client.force_login(self.admin)

        response = self.client.get(reverse("publication_settings"))

        self.assertContains(response, "Výnimka Open")
        self.assertNotContains(response, f'name="tournament_{self.tournament.pk}"')
        self.assertContains(response, reverse("publication_tournaments"))

    def test_main_page_can_change_an_existing_exception(self):
        self.tournament.publication = Tournament.PUBLICATION_HIDDEN
        self.tournament.save()
        self.client.force_login(self.admin)

        self.client.post(
            reverse("publication_settings"),
            {f"tournament_{self.tournament.pk}": Tournament.PUBLICATION_INHERIT},
        )

        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.publication, Tournament.PUBLICATION_INHERIT)

    def test_management_hub_links_to_the_page(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("management_hub")), reverse("publication_settings"))


class TournamentPublicationPageTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user("superadmin-user", password="pw-123456789")
        self.admin.groups.add(Group.objects.get(name="superadmin"))
        self.client.force_login(self.admin)
        for index in range(35):
            tournament = Tournament.objects.create(
                source_system="tabbycat-sda", tabbycat_id=100 + index, slug=f"t{index}",
                name=f"Turnaj {index:02d}", season="2026/2027" if index % 2 else "2025/2026",
            )
            tournament.results_imported_at = tournament.created_at
            tournament.save()

    def test_list_is_paged_and_filterable(self):
        url = reverse("publication_tournaments")
        first = self.client.get(url)
        self.assertEqual(len(first.context["tournaments"]), 30)
        self.assertEqual(first.context["page_obj"].paginator.count, 35)

        filtered = self.client.get(url, {"q": "Turnaj 07"})
        self.assertEqual([t.name for t in filtered.context["tournaments"]], ["Turnaj 07"])

        by_season = self.client.get(url, {"season": "2025/2026"})
        self.assertEqual(by_season.context["page_obj"].paginator.count, 18)

    def test_saving_changes_only_the_listed_tournaments_and_audits(self):
        target = Tournament.objects.get(name="Turnaj 07")
        other = Tournament.objects.get(name="Turnaj 08")
        url = reverse("publication_tournaments") + "?q=Turnaj+07"

        response = self.client.post(
            url,
            {
                f"tournament_{target.pk}": Tournament.PUBLICATION_VISIBLE,
                f"tournament_{other.pk}": Tournament.PUBLICATION_HIDDEN,
            },
        )

        self.assertRedirects(response, url, fetch_redirect_response=False)
        target.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(target.publication, Tournament.PUBLICATION_VISIBLE)
        self.assertEqual(other.publication, Tournament.PUBLICATION_INHERIT)
        self.assertIn("Turnaj 07", AuditLog.objects.get(action="publication.changed").summary)

    def test_needs_the_permission(self):
        user = get_user_model().objects.create_user("viewer-user", password="pw-123456789")
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("publication_tournaments")).status_code, 403)

