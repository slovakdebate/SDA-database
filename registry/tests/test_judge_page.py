"""Správa: the staff judge page, built as the staff version of the person page."""

from datetime import timedelta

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
    Feedback,
    FeedbackAnswer,
    JudgeAccreditationMilestone,
    JudgeActivityStat,
    JudgeProfile,
    TeamMember,
    Tournament,
)
from registry.services import get_or_create_current_cycle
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

    def add_posudok(self, i, *, days=100, comment="", answer="", assessor=None, tournament=None, **extra):
        cycle = get_or_create_current_cycle(self.judge)
        feedback = Feedback.objects.create(
            source_system="manual", source_feedback_id=f"p-{i}", idempotency_key=f"manual:p:{i}",
            judge_profile=self.judge, source_judge_profile=assessor or self.assessor,
            tournament=tournament or self.tournament, source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment="positive", assessment_cycle=cycle, assessment_target_level=2,
            assessment_expires_at=timezone.now() + timedelta(days=days),
            assessment_counts_toward_accreditation=True, confirmed=True, confirmed_at=timezone.now(),
            raw_payload_hash=f"p-{i}", **extra,
        )
        if comment:
            FeedbackAnswer.objects.create(
                feedback=feedback, question_reference="assessment_comment", question_text="Odôvodnenie",
                answer_type="text", normalized_value=comment,
            )
        if answer:
            FeedbackAnswer.objects.create(
                feedback=feedback, question_reference="q1", question_text="Otázka",
                answer_type="text", normalized_value=answer,
            )
        return feedback

    @property
    def tournament(self):
        if not hasattr(self, "_tournament"):
            self._tournament = Tournament.objects.create(
                source_system="test", tabbycat_id=9100, slug="open-a2", name="Open A2",
                short_name="OA2", season="2026/2027",
            )
        return self._tournament

    @property
    def assessor(self):
        if not hasattr(self, "_assessor"):
            self._assessor = JudgeProfile.objects.create(name="Peter Hodnotiteľ", accreditation_level=2)
        return self._assessor

    def test_default_section_is_current_posudky(self):
        self.login("view_judgeprofile")
        response = self.client.get(self.url)
        self.assertEqual(response.context["section"], "received-current")
        self.assertEqual(response.context["active_section"], "received-current")
        self.assertEqual(response.context["record_kind"], "received")
        self.assertContains(response, 'class="category-card" data-section="received-current" href=')
        self.assertContains(response, 'aria-current="page"><span>Aktuálne</span>', html=False)
        self.assertContains(response, 'class="judge-layout" id="sekcia-received-current"')
        self.assertNotContains(response, "judge_profile.js")
        for key in ("sections", "rail_groups", "filters_active", "ignored_default", "current_ignored"):
            self.assertNotIn(key, response.context)

    def test_cards_list_every_category_with_counts(self):
        self.login("view_judgeprofile", "add_complaint")
        Complaint.objects.create(
            judge_profile=self.judge, club="Klub Gama", complaint_date="2026-11-01", description="Meškal"
        )
        response = self.client.get(self.url, {"section": "complaints"})
        for slug in ("received-current", "received-expired", "received-archived", "received-all",
                     "team", "given", "profile", "complaints", "history", "statistics"):
            self.assertContains(response, f'data-section="{slug}"')
        self.assertContains(response, '<nav class="category-cards" aria-label="Kategórie profilu">', html=False)
        self.assertContains(response, "Klub Gama")
        self.assertContains(response, 'class="data-table"')
        self.assertContains(response, 'name="section" value="complaints"')
        complaints = [link for group in response.context["categories"] for link in group["links"]
                      if link["slug"] == "complaints"][0]
        self.assertEqual(complaints["count"], 1)
        self.assertTrue(complaints["active"])
        self.assertEqual([g["icon"] for g in response.context["categories"]],
                         ["clipboard-check", "message-square", "settings"])

    def test_records_page_at_50_without_per_row_queries(self):
        self.login("view_judgeprofile")
        for i in range(51):
            self.add_posudok(i, comment=f"Komentár {i}")
        self.client.get(self.url)  # warm caches (sessions, permissions)
        with self.assertNumQueriesLessThan(45):
            response = self.client.get(self.url)
        self.assertEqual(len(response.context["page_obj"]), 50)
        self.assertContains(response, "page=2")
        response = self.client.get(self.url, {"page": "2"})
        self.assertEqual(len(response.context["page_obj"]), 1)

    def assertNumQueriesLessThan(self, limit):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        test = self

        class _Ctx(CaptureQueriesContext):
            def __exit__(self, *args):
                super().__exit__(*args)
                test.assertLess(len(self.captured_queries), limit, f"{len(self.captured_queries)} queries")

        return _Ctx(connection)

    def test_rows_expand_to_comment_and_answers(self):
        self.login("view_judgeprofile")
        self.add_posudok(1, comment="Jasné a vecné rozhodnutie.", answer="Dobrá štruktúra")
        response = self.client.get(self.url)
        self.assertContains(response, '<details class="record')
        self.assertContains(response, 'class="record-preview"')
        self.assertContains(response, "Jasné a vecné rozhodnutie.")
        self.assertContains(response, "Dobrá štruktúra")
        self.assertContains(response, "Na 2. stupeň akreditácie")
        self.assertContains(response, reverse("judge_detail", args=[self.assessor.public_id]))

    def test_platny_do_and_expired(self):
        self.login("view_judgeprofile")
        self.add_posudok(1, days=-3)
        self.add_posudok(2, days=200)
        response = self.client.get(self.url, {"section": "received-all"})
        self.assertContains(response, "Platný do")
        self.assertContains(response, "Vypršal")

    def test_filters_and_sort(self):
        self.login("view_judgeprofile")
        other = Tournament.objects.create(
            source_system="test", tabbycat_id=9101, slug="old-a2", name="Old A2", short_name="OLD",
            season="2025/2026",
        )
        self.add_posudok(1, days=10)
        self.add_posudok(2, days=300, tournament=other)
        self.add_posudok(3, days=50, ignored=True)
        response = self.client.get(self.url, {"season": "2025/2026"})
        self.assertEqual([f.source_feedback_id for f in response.context["page_obj"]], ["p-2"])
        self.assertEqual(response.context["filters"]["season"], "2025/2026")
        response = self.client.get(self.url, {"sort": "expiry"})
        self.assertEqual([f.source_feedback_id for f in response.context["page_obj"]], ["p-1", "p-3", "p-2"])
        response = self.client.get(self.url, {"ignored": "included"})
        self.assertEqual(len(response.context["page_obj"]), 2)
        response = self.client.get(self.url, {"q": "Old A2"})
        self.assertEqual(len(response.context["page_obj"]), 1)
        self.assertContains(response, 'class="toolbar-count"')

    def test_expiry_sort_puts_rows_without_expiry_last(self):
        self.login("view_judgeprofile")
        self.add_posudok(1, days=10)
        self.add_posudok(2, days=300)
        no_expiry = self.add_posudok(3, days=50)
        Feedback.objects.filter(pk=no_expiry.pk).update(assessment_expires_at=None)
        response = self.client.get(self.url, {"sort": "expiry", "section": "received-all"})
        self.assertEqual([f.source_feedback_id for f in response.context["page_obj"]], ["p-1", "p-2", "p-3"])

    def test_junk_params_fall_back_to_defaults(self):
        self.login("view_judgeprofile")
        for params in ({"section": "nope"}, {"page": "999"}, {"sort": "bad"}, {"ignored": "bad"},
                       {"assessment": "x"}, {"season": "1999/2000"}):
            with self.subTest(params=params):
                self.assertEqual(self.client.get(self.url, params).status_code, 200)
        self.assertEqual(self.client.get(self.url, {"section": "nope"}).context["section"], "received-current")
        filters = self.client.get(
            self.url, {"sort": "bad", "ignored": "bad", "assessment": "x", "season": "1999/2000"}
        ).context["filters"]
        self.assertEqual(filters, {"query": "", "season": "", "assessment": "", "ignored": "all", "sort": "new"})

    def test_phone_category_select_lists_sections(self):
        self.login("view_judgeprofile")
        response = self.client.get(self.url, {"q": "x"})
        self.assertContains(response, '<form method="get" class="toolbar category-select">', html=False)
        self.assertContains(response, '<select name="section"')
        self.assertContains(response, "<optgroup")
        self.assertContains(response, '<input type="hidden" name="q" value="x">', html=False)

    def test_team_section_has_no_result_filter_or_expiry(self):
        self.login("view_judgeprofile")
        response = self.client.get(self.url, {"section": "team"})
        self.assertEqual(response.context["record_kind"], "team")
        self.assertNotContains(response, 'name="assessment"')
        self.assertNotContains(response, "Platný do")

    def test_statistics_restores_debates_milestones_and_status(self):
        self.login("view_judgeprofile")
        JudgeActivityStat.objects.create(
            judge_profile=self.judge,
            activity_tournament=create_activity_tournament(1, name="Open", season="2025/2026"),
            total_count=4, trainee_count=1,
        )
        JudgeAccreditationMilestone.objects.create(
            judge_profile=self.judge, level=1, achieved_on=timezone.localdate(),
            debates_since_previous_level=6, cumulative_debates=6,
        )
        response = self.client.get(self.url, {"section": "statistics"})
        for text in ("Odrozhodované debaty", "S akreditáciou", "FSDL", "Súčet", "2025/2026",
                     "Získanie akreditácie", "Trvalo 6 debát.", "Negatívne posudky", "Aktuálny cyklus",
                     "žiadne za posledný rok", "Stav profilu"):
            with self.subTest(text=text):
                self.assertContains(response, text)
        self.assertNotContains(response, "Žiadne debaty.")
        JudgeActivityStat.objects.all().delete()
        self.assertContains(self.client.get(self.url, {"section": "statistics"}), "Žiadne debaty.")

    def test_suspend_panel_has_hint(self):
        self.login("view_judgeprofile", "manage_accreditation")
        self.assertContains(
            self.client.get(self.url),
            '<p class="muted">Otvorí kontrolu pozastavenia; o pozastavení rozhodne komisia.</p>',
            html=False,
        )

    def test_pending_proposal_notice_for_viewer_without_decide(self):
        self.login("view_judgeprofile", "manage_accreditation")
        proposal = AccreditationProposal.objects.create(judge_profile=self.judge, target_level=2)
        response = self.client.get(self.url)
        self.assertContains(response, "Návrh na zvýšenie čaká na rozhodnutie")
        self.assertNotContains(response, reverse("accreditation_proposal_detail", args=[proposal.id]))
        self.assertNotContains(response, 'href="#akcia-navrh"')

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
        self.assertContains(response, 'class="view-links"')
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
        self.assertNotContains(response, 'class="view-links"')
        self.assertContains(response, "Splnené 0 z 3")
