from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from registry.models import (
    AccreditationCycle,
    Feedback,
    FeedbackAnswer,
    JudgeAccreditationMilestone,
    JudgeActivityStat,
    JudgeProfile,
    Person,
    Tournament,
    UserJudgeProfileClaim,
    UserPersonClaim,
)
from registry.services import get_or_create_current_cycle
from registry.tests.test_views import create_activity_tournament


class SelfProfileTests(TestCase):
    """Môj profil for a judge: one page, never a comment about the judge."""

    def setUp(self):
        self.now = timezone.now()
        self.user = get_user_model().objects.create_user("self-judge", password="secret")
        self.judge = JudgeProfile.objects.create(name="Self Judge", accreditation_level=1)
        UserJudgeProfileClaim.objects.create(user=self.user, judge_profile=self.judge)
        self.assessor = JudgeProfile.objects.create(name="Self Assessor", accreditation_level=3)
        self.tournament = Tournament.objects.create(
            source_system="tabbycat", tabbycat_id=1, slug="t", name="Turnaj T"
        )
        self.index = 0
        self.client.force_login(self.user)

    def posudok(self, assessment=Feedback.ASSESSMENT_POSITIVE, *, expires_in=200, counts=True,
                ignored=False, cycle=None, tournament=None, answer=""):
        self.index += 1
        feedback = Feedback.objects.create(
            source_system="manual",
            source_feedback_id=f"self-{self.index}",
            idempotency_key=f"manual:self:{self.index}",
            judge_profile=self.judge,
            source_judge_profile=self.assessor,
            tournament=tournament or self.tournament,
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=assessment,
            assessment_cycle=cycle or get_or_create_current_cycle(self.judge),
            assessment_expires_at=self.now + timedelta(days=expires_in),
            assessment_counts_toward_accreditation=counts,
            ignored=ignored,
            source_created_at=self.now - timedelta(days=10),
            raw_payload_hash=f"self-hash-{self.index}",
        )
        if answer:
            FeedbackAnswer.objects.create(
                feedback=feedback,
                question_reference=f"q-{self.index}",
                question_text="Komentár",
                answer_type="text",
                raw_value=answer,
                normalized_value=answer,
            )
        return feedback

    def test_judge_gets_one_page_without_tabs(self):
        JudgeAccreditationMilestone.objects.create(
            judge_profile=self.judge, level=1, achieved_on=timezone.localdate(),
            debates_since_previous_level=1, cumulative_debates=1,
        )
        JudgeActivityStat.objects.create(
            judge_profile=self.judge,
            activity_tournament=create_activity_tournament(91, name="Self Activity", season="2023/2024"),
            total_count=2,
        )
        self.posudok()
        r = self.client.get(reverse("account_profile"))
        self.assertTemplateUsed(r, "registration/account_profile_judge.html")
        for text in ("Self Judge", "Akreditácia", "Splnené", "História", "Posudky",
                     "Rozhodca od 2023/2024", "Akreditácia aktívna", "Získaný 1. stupeň",
                     "Self Assessor", "Máš"):
            self.assertContains(r, text)
        self.assertNotContains(r, "?tab=")
        self.assertNotContains(r, "Stav akreditácie")
        self.assertNotContains(r, "Debatér")

    def test_judge_never_sees_comments_or_feedback_about_them(self):
        self.posudok(answer="Tajný prijatý komentár")
        self.posudok(Feedback.ASSESSMENT_NEGATIVE, answer="Tajná odpoveď")
        Feedback.objects.create(
            source_system="manual",
            source_feedback_id="self-team",
            idempotency_key="manual:self:team",
            judge_profile=self.judge,
            source_display_name="Team Feedback Source",
            tournament=self.tournament,
            source_type=Feedback.SOURCE_TEAM,
            raw_payload_hash="self-team-hash",
        )
        for params in ({}, {"section": "given"}, {"section": "received-all"}, {"tab": "posudky"},
                       {"posudky_strana": "2"}):
            with self.subTest(params=params):
                r = self.client.get(reverse("account_profile"), params)
                self.assertEqual(r.status_code, 200)
                for text in ("Tajný prijatý komentár", "Tajná odpoveď", "Team Feedback Source", "Spätné väzby"):
                    self.assertNotContains(r, text)
        rows = list(r.context["posudky_page"])
        self.assertEqual(len(rows), 2)
        self.assertFalse(any(hasattr(f, "_prefetched_objects_cache") for f in rows))

    def test_posudky_rows_agree_with_checklist(self):
        self.posudok()  # valid, counts
        self.posudok(counts=False)  # valid, does not count
        self.posudok(expires_in=-5)  # expired
        old_cycle = AccreditationCycle.objects.create(
            judge_profile=self.judge, start_level=0, started_at=self.now - timedelta(days=800),
            ended_at=self.now - timedelta(days=400),
        )
        self.posudok(cycle=old_cycle)  # archived
        ignored_tournament = Tournament.objects.create(
            source_system="tabbycat", tabbycat_id=2, slug="ign", name="Ignorovaný turnaj"
        )
        self.posudok(ignored=True, tournament=ignored_tournament)
        r = self.client.get(reverse("account_profile"))
        self.assertNotContains(r, "Ignorovaný turnaj")
        self.assertContains(r, "Vypršal")
        self.assertContains(r, "Archivovaný cyklus")
        self.assertContains(r, "neráta sa")
        self.assertEqual(r.context["posudky_count"], 4)
        positive_row = r.context["checklist"]["rows"][0]
        counted = sum(
            1 for f in r.context["posudky_page"]
            if f.counts_now and f.adjudicator_assessment == Feedback.ASSESSMENT_POSITIVE
        )
        self.assertEqual(positive_row["value"], str(counted))
        self.assertEqual(positive_row["needed"], "4")

    def test_suspended_status_is_coloured(self):
        JudgeProfile.objects.filter(pk=self.judge.pk).update(accreditation_status=JudgeProfile.ACCREDITATION_SUSPENDED)
        r = self.client.get(reverse("account_profile"))
        self.assertContains(r, '<span class="state--bad">Akreditácia pozastavená</span>', html=True)

    def test_top_level_has_no_checklist(self):
        JudgeProfile.objects.filter(pk=self.judge.pk).update(accreditation_level=3)
        r = self.client.get(reverse("account_profile"))
        self.assertIsNone(r.context["checklist"])
        self.assertContains(r, "Najvyšší stupeň.")
        self.assertContains(r, "Neznáme dáta")

    def test_empty_judge_renders(self):
        r = self.client.get(reverse("account_profile"), {"posudky_strana": "999"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["posudky_count"], 0)

    def test_debater_only_and_unlinked_accounts_keep_todays_page(self):
        debater = get_user_model().objects.create_user("debater-only", password="secret")
        UserPersonClaim.objects.create(user=debater, person=Person.objects.create(name="Debater Only"))
        self.client.force_login(debater)
        self.assertTemplateUsed(self.client.get(reverse("account_profile")), "registry/public/person.html")
        self.client.force_login(get_user_model().objects.create_user("unlinked", password="secret"))
        self.assertTemplateUsed(self.client.get(reverse("account_profile")), "registration/account_profile.html")
