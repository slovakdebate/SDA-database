"""Správa: the staff judge page, built as the staff version of the person page."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from registry.api.ingest import results
from registry.models import (
    AccreditationProposal,
    AccreditationReviewCase,
    Complaint,
    JudgeActivityStat,
    JudgeProfile,
    TeamMember,
)
from registry.tests.test_api_results import example_payload
from registry.tests.test_views import create_activity_tournament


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

    def test_page_opens_with_checklist(self):
        self.login("view_judgeprofile")
        response = self.client.get(self.url)
        content = response.content.decode()
        self.assertContains(response, "<h2>Akreditácia</h2>", html=False)
        self.assertContains(response, "Splnené 0 z 3")
        self.assertContains(response, 'class="data-table checklist"')
        self.assertContains(response, '<td class="num">0</td>', html=False)
        self.assertContains(response, '<td class="num">3</td>', html=False)
        self.assertLess(content.index("Splnené 0 z 3"), content.index("Údaje profilu"))
        # Sections are on the page, closed, and need no JavaScript to load.
        self.assertContains(response, 'id="sekcia-complaints" data-judge-section="complaints">')
        self.assertNotContains(response, "data-section-url")

    def test_header_facts_and_attention(self):
        self.login("view_judgeprofile")
        self.judge.primary_email = "eva@example.com"
        self.judge.save(update_fields=["primary_email"])
        JudgeActivityStat.objects.create(
            judge_profile=self.judge,
            activity_tournament=create_activity_tournament(1, name="Open", season="2025/2026"),
            total_count=2,
        )
        response = self.client.get(self.url)
        self.assertContains(response, 'class="facts"')
        self.assertContains(response, "eva@example.com")
        self.assertContains(response, "Rozhodca od 2025/2026")
        self.assertContains(response, '<span class="state state--wait">Chýbajú 3 posudky</span>', html=False)
        self.assertNotContains(response, "Stav akreditácie")
        self.assertNotContains(response, 'class="judge-actions"')

    def test_suspended_judge_shows_restore_and_bad_state(self):
        self.login("view_judgeprofile", "manage_accreditation")
        self.judge.accreditation_status = JudgeProfile.ACCREDITATION_SUSPENDED
        self.judge.save(update_fields=["accreditation_status"])
        response = self.client.get(self.url)
        self.assertContains(response, '<span class="state state--bad">Pozastavená</span>', html=False)
        self.assertContains(response, 'href="#akcia-obnovit"')
        self.assertContains(response, 'id="akcia-obnovit"')
        self.assertNotContains(response, "Pozastaviť akreditáciu")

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

    def test_manager_sees_every_action_in_the_action_row(self):
        self.login("view_judgeprofile", "manage_accreditation", "add_complaint", "add_feedback", "merge_judgeprofile")
        c = self.client.get(self.url, {"section": "team"}).content.decode()
        self.assertIn('class="btn btn--primary"', c)
        self.assertIn('href="#akcia-navrh"', c)
        self.assertIn("Navrhnúť zvýšenie na 2. stupeň", c)
        self.assertIn('class="action-row"', c)
        self.assertIn('<details class="menu">', c)
        for text in ("Pridať spätnú väzbu", "Pridať sťažnosť", "Odrozhodované turnaje", "Upraviť profil"):
            self.assertIn(text, c)
        self.assertLess(c.index("Spojiť profil"), c.index("menu-divider"))
        self.assertLess(c.index("menu-divider"), c.index("Znížiť na 0. stupeň"))
        self.assertLess(c.index("Pozastaviť akreditáciu"), c.index("Deaktivovať profil"))
        self.assertIn('class="is-danger"', c)
        for panel in ("akcia-navrh", "akcia-staznost", "akcia-znizit", "akcia-pozastavit"):
            self.assertIn(f'id="{panel}"', c)
        # Forms post back to the open section, rendered on the server.
        self.assertIn('name="section" value="team"', c)
        self.assertNotIn("data-section-input", c)

    def test_viewer_sees_no_actions_and_no_case_links(self):
        self.login("view_judgeprofile")
        proposal = AccreditationProposal.objects.create(judge_profile=self.judge, target_level=2)
        review = AccreditationReviewCase.objects.create(
            judge_profile=self.judge, kind=AccreditationReviewCase.KIND_SUSPENSION_REVIEW, target_level=1
        )
        response = self.client.get(self.url)
        for text in ("Pridať posudok", "akcia-", "Upraviť profil", "Deaktivovať profil", "Znížiť na", "Navrhnúť"):
            with self.subTest(text=text):
                self.assertNotContains(response, text)
        self.assertContains(response, "Odrozhodované turnaje")
        self.assertNotContains(response, reverse("accreditation_proposal_detail", args=[proposal.id]))
        self.assertNotContains(response, reverse("accreditation_review_detail", args=[review.id]))
        self.assertNotContains(response, 'class="notice')

    def test_decider_sees_notice_lines_and_no_propose_button_while_pending(self):
        self.login("view_judgeprofile", "manage_accreditation", "decide_accreditationproposal")
        proposal = AccreditationProposal.objects.create(judge_profile=self.judge, target_level=2)
        review = AccreditationReviewCase.objects.create(
            judge_profile=self.judge, kind=AccreditationReviewCase.KIND_SUSPENSION_REVIEW, target_level=1
        )
        response = self.client.get(self.url)
        self.assertContains(response, 'class="notice')
        self.assertContains(response, "Návrh na 2. stupeň čaká na rozhodnutie")
        self.assertContains(response, reverse("accreditation_proposal_detail", args=[proposal.id]))
        self.assertContains(response, reverse("accreditation_review_detail", args=[review.id]))
        self.assertNotContains(response, 'href="#akcia-navrh"')

    def test_complaint_notice_for_every_viewer(self):
        self.login("view_judgeprofile")
        today = timezone.now().date()
        for i in range(2):
            Complaint.objects.create(judge_profile=self.judge, club="Klub", complaint_date=today, description="x")
        response = self.client.get(self.url)
        self.assertContains(response, "Sťažnosti: možné posúdenie")
        self.assertContains(response, "?section=complaints#sekcia-complaints")
        for i in range(2):
            Complaint.objects.create(judge_profile=self.judge, club=f"Klub {i}", complaint_date=today, description="x")
        response = self.client.get(self.url)
        self.assertContains(response, "Sťažnosti: povinné posúdenie")
        self.assertNotContains(response, "Sťažnosti: možné posúdenie")

    def test_checklist_and_level_three(self):
        self.login("view_judgeprofile", "manage_accreditation")
        self.assertContains(self.client.get(self.url), "Splnené 0 z 3")
        self.judge.accreditation_level = 3
        self.judge.save(update_fields=["accreditation_level"])
        response = self.client.get(self.url)
        self.assertNotContains(response, "Splnené")
        self.assertNotContains(response, 'class="data-table checklist"')
        self.assertNotContains(response, 'href="#akcia-navrh"')
        self.assertContains(response, "Najvyšší stupeň.")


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
        self.assertNotContains(response, "Splnené 0 z 3")

    def test_no_tabs_without_a_debater_career(self):
        self.judge.person = None
        self.judge.save(update_fields=["person"])
        response = self.client.get(self.url, {"tab": "debater"})
        self.assertNotContains(response, 'class="page-tabs"')
        self.assertContains(response, "Splnené 0 z 3")
