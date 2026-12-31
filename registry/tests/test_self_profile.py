from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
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


class SelfProfileCase(TestCase):
    """A signed-in judge and a way to give them posudky."""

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


class SelfProfileTests(SelfProfileCase):
    """Môj profil for a judge: one page, never a comment about the judge."""

    def test_judge_gets_one_page_with_received_selected(self):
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
        for text in ("Self Judge", "Akreditácia", "História akreditácie", "Posudky",
                     "Rozhodca od 2023/2024", "2. stupeň", "Self Assessor"):
            self.assertContains(r, text)
        self.assertContains(r, 'href="?posudky=ziskane#posudky" aria-current="page"')
        self.assertEqual(r.context["posudky_categories"][0]["count"], 1)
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
        expired = self.posudok(expires_in=-5, answer="Tajný expirovaný")
        old_cycle = AccreditationCycle.objects.create(
            judge_profile=self.judge, start_level=0, started_at=self.now - timedelta(days=800),
            ended_at=self.now - timedelta(days=400),
        )
        archived = self.posudok(cycle=old_cycle, answer="Tajný archivovaný")
        both = self.posudok(cycle=old_cycle, expires_in=-1, answer="Tajný archivovaný")
        ignored_tournament = Tournament.objects.create(
            source_system="tabbycat", tabbycat_id=2, slug="ign", name="Ignorovaný turnaj"
        )
        self.posudok(ignored=True, tournament=ignored_tournament)
        r = self.client.get(reverse("account_profile"))
        self.assertNotContains(r, "Ignorovaný turnaj")
        self.assertNotContains(r, "Vypršal")
        self.assertContains(r, "neráta sa")
        self.assertEqual([c["count"] for c in r.context["posudky_categories"]], [2, 0, 2, 1])
        self.assertEqual(len(r.context["posudky_page"]), 2)
        for key, rows, says_expired in (
            ("archivovane", [both, archived], False),
            ("expirovane", [expired], True),
        ):
            with self.subTest(key=key):
                history = self.client.get(reverse("account_profile"), {"posudky": key})
                self.assertEqual(list(history.context["posudky_page"]), rows)
                self.assertEqual("Vypršal" in history.content.decode(), says_expired)
                self.assertNotContains(history, "Tajný")
                self.assertNotContains(history, 'class="record-body"')
        positive_row = r.context["checklist"]["rows"][0]
        counted = sum(
            1 for f in r.context["posudky_page"]
            if f.counts_now and f.adjudicator_assessment == Feedback.ASSESSMENT_POSITIVE
        )
        self.assertEqual(positive_row["value"], str(counted))
        self.assertEqual(positive_row["needed"], "4")

    def test_posudky_grouped_by_target_level_newest_first(self):
        old = self.posudok()
        new = self.posudok()
        Feedback.objects.filter(pk=old.pk).update(
            assessment_target_level=1, source_created_at=self.now - timedelta(days=300))
        Feedback.objects.filter(pk=new.pk).update(assessment_target_level=2)
        content = self.client.get(reverse("account_profile")).content.decode()
        self.assertIn("Na 2. stupeň akreditácie", content)
        self.assertIn("Na 1. stupeň akreditácie", content)
        self.assertLess(content.index("Na 2. stupeň akreditácie"), content.index("Na 1. stupeň akreditácie"))

    def test_suspended_status_is_coloured(self):
        JudgeProfile.objects.filter(pk=self.judge.pk).update(accreditation_status=JudgeProfile.ACCREDITATION_SUSPENDED)
        r = self.client.get(reverse("account_profile"))
        self.assertContains(r, '<p class="quiet state--bad">Akreditácia pozastavená</p>', html=True)
        self.assertNotContains(r, "Rozhodca od")

    def test_active_accreditation_is_not_mentioned(self):
        self.assertNotContains(self.client.get(reverse("account_profile")), "Akreditácia aktívna")

    def test_conditions_read_as_progress(self):
        summary = {"positive_count": 3, "assessor_count": 1, "ratio": 0.5}
        with patch("registry.self_profile.accreditation_summary", return_value=summary):
            r = self.client.get(reverse("account_profile"))
        for text in ("3 zo 4", "1 z 2", "50 %, treba 60 %"):
            self.assertContains(r, text)
        self.assertNotContains(r, "Splnené")
        summary = {"positive_count": 5, "assessor_count": 3, "ratio": 0.75}
        with patch("registry.self_profile.accreditation_summary", return_value=summary):
            r = self.client.get(reverse("account_profile"))
        self.assertContains(r, "75 %")
        self.assertContains(r, 'class="is-met"', 3)
        self.assertNotContains(r, "treba")

    def test_history_is_newest_first_and_keeps_unknown_dates(self):
        JudgeProfile.objects.filter(pk=self.judge.pk).update(accreditation_level=2)
        JudgeAccreditationMilestone.objects.create(
            judge_profile=self.judge, level=2, achieved_on=date(2024, 10, 12),
            debates_since_previous_level=1, cumulative_debates=1,
        )
        r = self.client.get(reverse("account_profile"))
        self.assertEqual(r.context["level_history"], [(2, date(2024, 10, 12)), (1, None)])
        self.assertContains(r, "12. 10. 2024")
        self.assertContains(r, "Neznámy dátum", 1)

    def test_no_level_yet(self):
        JudgeProfile.objects.filter(pk=self.judge.pk).update(accreditation_level=0)
        r = self.client.get(reverse("account_profile"))
        self.assertContains(r, "Bez stupňa")
        self.assertNotContains(r, "0. stupeň")
        self.assertNotContains(r, "História akreditácie")
        self.assertNotContains(r, 'class="bricks')

    def test_validity_shows_only_when_it_matters(self):
        self.posudok()
        self.assertNotContains(self.client.get(reverse("account_profile")), "Platný do")
        self.posudok(expires_in=10)
        r = self.client.get(reverse("account_profile"))
        self.assertContains(r, "Platný do", 1)
        self.assertContains(r, "is-soon", 1)

    def test_target_level_heading_only_for_mixed_levels(self):
        self.posudok()
        self.posudok()
        Feedback.objects.update(assessment_target_level=2)
        self.assertNotContains(self.client.get(reverse("account_profile")), "Na 2. stupeň akreditácie")

    def test_top_level_has_no_checklist(self):
        JudgeProfile.objects.filter(pk=self.judge.pk).update(accreditation_level=3)
        r = self.client.get(reverse("account_profile"))
        self.assertIsNone(r.context["checklist"])
        self.assertNotContains(r, 'class="panel goals"')
        self.assertContains(r, "Neznámy dátum", 3)

    def test_empty_judge_renders(self):
        r = self.client.get(reverse("account_profile"), {"posudky_strana": "999"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual([c["count"] for c in r.context["posudky_categories"]], [0, 0, 0, 0])
        self.assertContains(r, "Zatiaľ bez debát.")
        self.assertContains(r, "Zatiaľ bez posudkov.")

    def test_debater_only_and_unlinked_accounts_keep_todays_page(self):
        debater = get_user_model().objects.create_user("debater-only", password="secret")
        UserPersonClaim.objects.create(user=debater, person=Person.objects.create(name="Debater Only"))
        self.client.force_login(debater)
        self.assertTemplateUsed(self.client.get(reverse("account_profile")), "registry/public/person.html")
        self.client.force_login(get_user_model().objects.create_user("unlinked", password="secret"))
        self.assertTemplateUsed(self.client.get(reverse("account_profile")), "registration/account_profile.html")

    def given(self, target, answer="", reference="comment"):
        self.index += 1
        feedback = Feedback.objects.create(
            source_system="manual",
            source_feedback_id=f"given-{self.index}",
            idempotency_key=f"manual:given:{self.index}",
            judge_profile=target,
            source_judge_profile=self.judge,
            tournament=self.tournament,
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE,
            assessment_cycle=get_or_create_current_cycle(target),
            assessment_expires_at=self.now + timedelta(days=200),
            source_created_at=self.now - timedelta(days=5),
            raw_payload_hash=f"given-hash-{self.index}",
        )
        if answer:
            FeedbackAnswer.objects.create(
                feedback=feedback, question_reference=reference, question_text="Komentár",
                answer_type="text", raw_value=answer, normalized_value=answer,
            )
        return feedback

    def test_empty_categories_remain_selectable_and_unknown_category_defaults_to_received(self):
        self.posudok()
        for key in ("udelene", "archivovane", "expirovane"):
            r = self.client.get(reverse("account_profile"), {"posudky": key})
            self.assertContains(r, f'href="?posudky={key}#posudky" aria-current="page"')
            self.assertContains(r, "Zatiaľ bez posudkov.")
        r = self.client.get(reverse("account_profile"), {"posudky": "unknown"})
        self.assertEqual(r.context["posudky_active"], "ziskane")
        self.assertContains(r, "Self Assessor")

    def test_given_rows_expand_to_own_comment_only(self):
        target = JudgeProfile.objects.create(name="Target Judge", accreditation_level=1)
        self.given(target, "Udelený komentár")
        self.index += 1
        foreign = Feedback.objects.create(
            source_system="manual", source_feedback_id="foreign", idempotency_key="manual:foreign",
            judge_profile=target, source_judge_profile=self.assessor, tournament=self.tournament,
            source_type=Feedback.SOURCE_ADJUDICATOR, adjudicator_assessment=Feedback.ASSESSMENT_POSITIVE,
            raw_payload_hash="foreign-hash",
        )
        FeedbackAnswer.objects.create(
            feedback=foreign, question_reference="comment", question_text="Komentár",
            answer_type="text", raw_value="Cudzí komentár", normalized_value="Cudzí komentár",
        )
        self.posudok(answer="Tajný prijatý komentár")
        r = self.client.get(reverse("account_profile"))
        self.assertEqual(r.context["posudky_categories"][1]["count"], 1)
        self.assertNotContains(r, "Udelený komentár")
        r = self.client.get(reverse("account_profile"), {"posudky": "udelene"})
        self.assertContains(r, '<details class="record">')
        self.assertContains(r, "Target Judge")
        self.assertContains(r, "Udelený komentár")
        self.assertNotContains(r, "Cudzí komentár")
        self.assertNotContains(r, "Tajný prijatý komentár")

    def test_debaty_grouped_by_season_all_collapsed(self):
        start = self.now.year if self.now.month >= 9 else self.now.year - 1
        for i, year in enumerate((start, start - 1, start - 2)):
            JudgeActivityStat.objects.create(
                judge_profile=self.judge,
                activity_tournament=create_activity_tournament(
                    200 + i, name=f"Season Tournament {i}", season=f"{year}/{year + 1}"
                ),
                total_count=2, trainee_count=1,
            )
        JudgeActivityStat.objects.create(
            judge_profile=self.judge,
            activity_tournament=create_activity_tournament(210, name="FSDL Tournament", season="", is_fsdl=True),
            total_count=3,
        )
        r = self.client.get(reverse("account_profile"))
        seasons = r.context["debate_seasons"]
        self.assertEqual(
            [s["season"] for s in seasons],
            [f"{start}/{start + 1}", f"{start - 1}/{start}", f"{start - 2}/{start - 1}", "Nezaradené"],
        )
        self.assertEqual(
            {k: seasons[0][k] for k in ("accredited", "fsdl", "shadow", "total")},
            {"accredited": 2, "fsdl": 0, "shadow": 1, "total": 3},
        )
        self.assertEqual(seasons[3]["fsdl"], 3)
        c = r.content.decode()
        self.assertEqual(c.count('<details class="season-group">'), 4)
        # Only what isn't zero, and once: a season with one tournament doesn't repeat its parts.
        self.assertContains(r, '<p class="counts"><span>2 s akreditáciou</span><span>1 shadow</span></p>', 3, html=True)
        self.assertContains(r, '<p class="counts"><span>3 FSDL</span></p>', 1, html=True)
        self.assertContains(r, "Season Tournament 2")

    def test_posudky_and_given_page_at_50(self):
        target = JudgeProfile.objects.create(name="Target Judge", accreditation_level=1)
        for _ in range(51):
            self.posudok()
            self.given(target)
            self.posudok(expires_in=-1)
        for category, param in (
            ("ziskane", "posudky_strana"), ("udelene", "udelene_strana"), ("expirovane", "posudky_strana"),
        ):
            with self.subTest(category=category):
                r = self.client.get(reverse("account_profile"), {"posudky": category})
                self.assertEqual(len(r.context["posudky_page"]), 50)
                self.assertContains(r, f'posudky={category}&amp;{param}=2#posudky')
                second = self.client.get(reverse("account_profile"), {"posudky": category, param: 2})
                self.assertEqual(len(second.context["posudky_page"]), 1)
                self.assertEqual(second.context["posudky_active"], category)
        legacy = self.client.get(reverse("account_profile"), {"udelene_strana": 2})
        self.assertEqual(legacy.context["posudky_active"], "udelene")
        self.assertEqual(len(legacy.context["posudky_page"]), 1)

    def test_self_posudok_is_not_a_given_row(self):
        own = self.given(self.judge, "Komentár o sebe")
        self.assertEqual(own.judge_profile, own.source_judge_profile)
        r = self.client.get(reverse("account_profile"))
        self.assertEqual(r.context["posudky_categories"][1]["count"], 0)
        self.assertNotContains(r, "Komentár o sebe")
        r = self.client.get(reverse("account_profile"), {"posudky": "udelene"})
        self.assertNotContains(r, "Komentár o sebe")

    def test_query_count_does_not_grow_with_rows(self):
        target = JudgeProfile.objects.create(name="Target Judge", accreditation_level=1)

        def count(category="ziskane"):
            with CaptureQueriesContext(connection) as queries:
                self.client.get(reverse("account_profile"), {"posudky": category})
            return len(queries)

        self.given(target, "Prvý")
        self.posudok()
        JudgeActivityStat.objects.create(
            judge_profile=self.judge, activity_tournament=create_activity_tournament(301, name="QC 1", season="2023/2024"),
            total_count=1,
        )
        count()  # warm-up: first request creates session rows
        one = count()
        one_given = count("udelene")
        for i in range(2):
            self.given(target, "Ďalší")
            self.posudok()
            JudgeActivityStat.objects.create(
                judge_profile=self.judge,
                activity_tournament=create_activity_tournament(302 + i, name=f"QC {i + 2}", season=f"202{i}/202{i + 1}"),
                total_count=1,
            )
        self.assertEqual(count(), one)
        self.assertEqual(count("udelene"), one_given)

    def test_checklist_and_list_agree_without_cycle_or_expiry(self):
        no_expiry = self.posudok()
        Feedback.objects.filter(pk=no_expiry.pk).update(assessment_expires_at=None)
        no_cycle = self.posudok()
        Feedback.objects.filter(pk=no_cycle.pk).update(assessment_cycle=None)
        self.posudok()
        r = self.client.get(reverse("account_profile"))
        counted = sum(1 for f in r.context["posudky_page"] if f.counts_now)
        self.assertEqual(counted, 1)
        self.assertEqual(r.context["checklist"]["rows"][0]["value"], "1")

