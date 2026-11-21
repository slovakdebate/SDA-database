"""Správa: the staff judge page, built as the staff version of the person page."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from registry.api.ingest import results
from registry.models import Complaint, JudgeProfile, TeamMember
from registry.tests.test_api_results import example_payload


class StaffJudgePageTests(TestCase):
    def setUp(self):
        self.judge = JudgeProfile.objects.create(name="Eva Rozhodcová", accreditation_level=1)
        self.url = reverse("judge_detail", args=[self.judge.public_id])

    def login(self, *codenames, group=None):
        user = get_user_model().objects.create_user("staff", password="pw-123456789")
        if group:
            user.groups.add(Group.objects.get(name=group))
        user.user_permissions.add(
            *Permission.objects.filter(content_type__app_label="registry", codename__in=codenames)
        )
        self.client.force_login(user)
        return user

    def test_page_opens_with_accreditation_status_and_staff_flags(self):
        self.login("view_judgeprofile")
        response = self.client.get(self.url)
        content = response.content.decode()
        self.assertContains(response, "Stav akreditácie")
        self.assertContains(response, "Postup k 2. stupňu")
        self.assertContains(response, "0 / 3")
        self.assertContains(response, "Zatiaľ nespĺňa pravidlá")
        self.assertContains(response, "Aktuálny cyklus")
        self.assertContains(response, "Vidia správcovia a rozhodca sám.")
        self.assertNotContains(response, "Vidíš len ty")
        self.assertLess(content.index("Stav akreditácie"), content.index("Údaje profilu"))
        # Sections are on the page, closed, and need no JavaScript to load.
        self.assertContains(response, 'id="sekcia-complaints" data-judge-section="complaints">')
        self.assertNotContains(response, "data-section-url")

    def test_section_parameter_opens_that_section(self):
        self.login("view_judgeprofile")
        Complaint.objects.create(
            judge_profile=self.judge, club="Klub Gama", complaint_date="2026-11-01", description="Meškal"
        )
        response = self.client.get(self.url, {"section": "complaints"})
        self.assertContains(response, 'id="sekcia-complaints" data-judge-section="complaints" open')
        self.assertContains(response, "Klub Gama")
        self.assertContains(response, 'name="section" value="complaints"')

    def test_pc_rail_lists_every_section_and_marks_the_open_one(self):
        self.login("view_judgeprofile")
        response = self.client.get(self.url)
        self.assertContains(response, 'class="category-rail judge-records-rail"')
        self.assertContains(response, "Vyber kategóriu profilu")
        self.assertContains(response, 'data-judge-rail="received-current"')
        self.assertContains(response, 'data-judge-rail="statistics"')
        self.assertNotContains(response, 'class="category-link active"')
        self.assertNotContains(response, "Pridať posudok")  # needs add_feedback
        response = self.client.get(self.url, {"section": "team"})
        self.assertContains(
            response, 'class="category-link active" href="/judges/'
            f'{self.judge.public_id}/?section=team#sekcia-team" data-judge-rail="team"'
        )

    def test_old_section_urls_redirect_to_the_page(self):
        self.login("view_judgeprofile")
        old = reverse("judge_detail_section", args=[self.judge.public_id, "received-all"])
        self.assertRedirects(
            self.client.get(old, {"ignored": "included"}),
            f"{self.url}?ignored=included&section=received-all#sekcia-received-all",
            fetch_redirect_response=False,
        )
        old_actions = reverse("judge_detail_section", args=[self.judge.public_id, "actions"])
        self.assertRedirects(
            self.client.get(old_actions), f"{self.url}?section=history#sekcia-history",
            fetch_redirect_response=False,
        )
        unknown = reverse("judge_detail_section", args=[self.judge.public_id, "nope"])
        self.assertEqual(self.client.get(unknown).status_code, 404)

    def test_actions_go_back_to_the_section_they_came_from(self):
        self.login("view_judgeprofile", "manage_accreditation", "add_complaint")
        response = self.client.post(
            reverse("judge_add_complaint", args=[self.judge.public_id]),
            {"club": "Klub", "complaint_date": "2026-11-01", "status": "new", "section": "team"},
        )
        self.assertRedirects(response, f"{self.url}?section=team#sekcia-team", fetch_redirect_response=False)
        # Without a section, each action has its own home.
        response = self.client.post(reverse("judge_toggle_profile_activity", args=[self.judge.public_id]))
        self.assertRedirects(response, f"{self.url}?section=profile#sekcia-profile", fetch_redirect_response=False)
        response = self.client.post(
            reverse("judge_restore_accreditation", args=[self.judge.public_id]), {"section": "bogus"}
        )
        self.assertRedirects(response, f"{self.url}?section=history#sekcia-history", fetch_redirect_response=False)

    def test_manager_sees_every_action_in_the_side_panel(self):
        self.login("view_judgeprofile", "manage_accreditation", "add_complaint", "add_feedback", "merge_judgeprofile")
        response = self.client.get(self.url)
        for text in (
            'class="judge-actions-toggle"',
            "Navrhnúť zvýšenie na 2. stupeň",
            "Znížiť na 0. stupeň",
            "Pozastaviť akreditáciu",
            "Pridať sťažnosť",
            "Pridať posudok",
            "Pridať spätnú väzbu",
            "Upraviť profil",
            "Spojiť profil",
            "Deaktivovať profil",
        ):
            with self.subTest(text=text):
                self.assertContains(response, text)


class StaffJudgeDebaterTabTests(TestCase):
    def setUp(self):
        tournament = results.ingest(example_payload(), "results-1").obj
        self.person = TeamMember.objects.get(tournament=tournament, name="Speaker A1").person
        self.judge = JudgeProfile.objects.create(name="Speaker A1", person=self.person)
        self.url = reverse("judge_detail", args=[self.judge.public_id])
        admin = get_user_model().objects.create_user("admin", password="pw-123456789")
        admin.groups.add(Group.objects.get(name="superadmin"))
        self.client.force_login(admin)

    def test_debater_tab_shows_the_career(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'class="page-tabs"')
        self.assertContains(response, "?tab=debater")
        self.assertContains(response, reverse("person_detail", args=[self.person.public_id]))
        response = self.client.get(self.url, {"tab": "debater"})
        self.assertContains(response, "person-timeline")
        self.assertContains(response, "Alfa A")
        self.assertNotContains(response, "Stav akreditácie")

    def test_no_tabs_without_a_debater_career(self):
        self.judge.person = None
        self.judge.save(update_fields=["person"])
        response = self.client.get(self.url, {"tab": "debater"})
        self.assertNotContains(response, 'class="page-tabs"')
        self.assertContains(response, "Stav akreditácie")
