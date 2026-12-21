from django.test import SimpleTestCase
from django.utils import translation

from registry.judge_worklist import attention_state


def state(**kw):
    base = dict(active=True, level=1, suspended=False, pending_proposal=False, open_review=False,
                positive=0, negative=0, assessors=0)
    base.update(kw)
    return attention_state(**base)


class AttentionStateTests(SimpleTestCase):
    def test_priority_order(self):
        self.assertEqual(state(suspended=True, pending_proposal=True, open_review=True, positive=6, assessors=3).key, "suspended")
        self.assertEqual(state(pending_proposal=True, open_review=True, positive=6, assessors=3).key, "pending")
        self.assertEqual(state(open_review=True, positive=6, assessors=3).key, "review")
        self.assertEqual(state(positive=5, assessors=3).key, "must")
        self.assertEqual(state(positive=3, assessors=2).key, "can")

    def test_missing_counts_against_can_threshold(self):
        s = state(positive=1)
        self.assertEqual((s.key, s.missing), ("missing", 2))

    def test_enough_positives_but_too_few_assessors_is_not_missing(self):
        self.assertEqual(state(positive=3, assessors=1).key, "none")

    def test_inactive_wins_and_level_three_is_quiet(self):
        self.assertEqual(state(active=False, suspended=True).key, "inactive")
        self.assertEqual(state(level=3, positive=0).key, "none")

    def test_target_level_is_next(self):
        self.assertEqual(state(level=2, positive=5, assessors=3).target_level, 3)

    def test_labels(self):
        with translation.override("sk"):
            self.assertEqual(state(positive=5, assessors=3).label, "Treba navrhnúť na 2. stupeň")
            self.assertEqual(state(positive=2).label, "Chýba 1 posudok")
            self.assertEqual(state(active=False).label, "Neaktívny")
            self.assertEqual(state(level=3).label, "")


from datetime import timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from registry.judge_worklist import (
    VIEW_KEYS,
    in_view,
    view_counts,
    with_attention,
    worklist_queryset,
)
from registry.models import (
    AccreditationProposal,
    AccreditationReviewCase,
    Feedback,
    JudgeActivityStat,
    JudgeProfile,
    Tournament,
)
from registry.services import get_or_create_current_cycle
from registry.tests.test_views import create_activity_tournament


class WorklistQuerysetTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.tournament = Tournament.objects.create(
            source_system="tabbycat", tabbycat_id=1, slug="t", name="T"
        )
        self.assessors = [
            JudgeProfile.objects.create(name=f"Assessor {i}", accreditation_level=3)
            for i in range(3)
        ]
        self.sdl = create_activity_tournament(1, name="SDL Open", league="SDL")
        self.other = create_activity_tournament(2, name="Iná liga", league="ZDL")
        self.old = create_activity_tournament(3, name="Stará sezóna", season="2025/2026")
        self.index = 0

    def posudok(self, judge, assessor, assessment="positive", expires_in=364, **extra):
        self.index += 1
        return Feedback.objects.create(
            source_system="manual",
            source_feedback_id=f"wl-{self.index}",
            idempotency_key=f"manual:wl:{self.index}",
            judge_profile=judge,
            source_judge_profile=assessor,
            tournament=self.tournament,
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=assessment,
            assessment_expires_at=self.now + timedelta(days=expires_in),
            assessment_cycle=get_or_create_current_cycle(judge),
            assessment_target_level=judge.next_accreditation_level,
            assessor_accreditation_level=assessor.accreditation_level,
            assessment_counts_toward_accreditation=assessment != Feedback.ASSESSMENT_NEUTRAL,
            confirmed=True,
            raw_payload_hash=f"wl-hash-{self.index}",
            **extra,
        )

    def team_feedback(self, judge, ignored=False):
        self.index += 1
        return Feedback.objects.create(
            source_system="manual",
            source_feedback_id=f"wl-{self.index}",
            idempotency_key=f"manual:wl:{self.index}",
            judge_profile=judge,
            tournament=self.tournament,
            source_type=Feedback.SOURCE_TEAM,
            ignored=ignored,
            raw_payload_hash=f"wl-hash-{self.index}",
        )

    def stat(self, judge, tournament, total):
        return JudgeActivityStat.objects.create(
            judge_profile=judge, activity_tournament=tournament, total_count=total
        )

    def full_judge(self, name):
        judge = JudgeProfile.objects.create(name=name, accreditation_level=1)
        for assessor in self.assessors:
            self.posudok(judge, assessor)
        self.team_feedback(judge)
        self.stat(judge, self.sdl, 4)
        self.stat(judge, self.old, 2)
        return judge

    def test_counts_only_valid_posudky(self):
        j = JudgeProfile.objects.create(name="J", accreditation_level=1)
        self.posudok(j, self.assessors[0])
        self.posudok(j, self.assessors[1], expires_in=-1)
        self.posudok(j, self.assessors[2], "negative", ignored=True)
        self.posudok(j, self.assessors[2], "neutral")
        self.stat(j, self.sdl, 5)
        self.stat(j, self.other, 3)
        self.stat(j, self.old, 7)
        self.team_feedback(j)
        self.team_feedback(j, ignored=True)
        judge = worklist_queryset(now=self.now, season="2026/2027").get(pk=j.pk)
        self.assertEqual((judge.valid_positive, judge.valid_negative), (1, 0))
        self.assertEqual((judge.valid_neutral, judge.assessor_count), (1, 1))
        self.assertEqual(judge.nearest_expiry.date(), (self.now + timedelta(days=364)).date())
        self.assertEqual(judge.season_debates, 8)
        self.assertEqual(judge.team_feedback_count, 1)
        self.assertEqual(judge.last_tournament_name, "Stará sezóna")
        self.stat(j, create_activity_tournament(4, name="Bez sezóny", season=""), 6)
        self.assertEqual(worklist_queryset(now=self.now).get(pk=j.pk).season_debates, 0)

    def test_expired_neutral_is_not_valid(self):
        j = JudgeProfile.objects.create(name="Len neutrálny", accreditation_level=1)
        self.posudok(j, self.assessors[0], "neutral", expires_in=-1)
        judge = worklist_queryset(now=self.now).get(pk=j.pk)
        self.assertEqual(judge.valid_neutral, 0)
        self.assertTrue(in_view(judge, "no_posudok", self.now))

    def test_valid_posudok_that_does_not_count_is_not_bez_posudku(self):
        j = JudgeProfile.objects.create(name="Len neutrálny platný", accreditation_level=1)
        self.posudok(j, self.assessors[0], "neutral")
        judge = worklist_queryset(now=self.now).get(pk=j.pk)
        self.assertEqual(judge.valid_total, 1)
        self.assertFalse(in_view(judge, "no_posudok", self.now))
        # A positive posudok that does not count toward accreditation is still a valid posudok.
        k = JudgeProfile.objects.create(name="Nezapočítaný", accreditation_level=1)
        self.posudok(k, self.assessors[0], "positive")
        Feedback.objects.filter(judge_profile=k).update(
            assessment_counts_toward_accreditation=False
        )
        judge = worklist_queryset(now=self.now).get(pk=k.pk)
        self.assertEqual(judge.valid_positive, 0)
        self.assertFalse(in_view(judge, "no_posudok", self.now))

    def test_empty_judge_has_zeros_and_no_expiry(self):
        empty = JudgeProfile.objects.create(name="Prázdny")
        judge = worklist_queryset(now=self.now).get(pk=empty.pk)
        self.assertEqual(
            (judge.valid_positive, judge.season_debates, judge.team_feedback_count), (0, 0, 0)
        )
        self.assertIsNone(judge.nearest_expiry)
        self.assertIsNone(judge.last_tournament_name)
        self.assertFalse(judge.has_pending_proposal)
        self.assertFalse(judge.has_open_review)
        [judge] = with_attention([judge])
        self.assertEqual(judge.attention.key, "missing")

    def test_season_and_league_restrict_the_list(self):
        a = JudgeProfile.objects.create(name="Aktívna v SDL")
        self.stat(a, self.sdl, 1)
        b = JudgeProfile.objects.create(name="Iná liga")
        self.stat(b, self.other, 1)
        c = JudgeProfile.objects.create(name="Stará")
        self.stat(c, self.old, 1)
        names = set(
            worklist_queryset(now=self.now, season="2026/2027", league="SDL").values_list(
                "name", flat=True
            )
        )
        self.assertEqual(names, {"Aktívna v SDL"})
        # A season alone only picks the debates; it hides nobody.
        self.assertIn("Stará", set(
            worklist_queryset(now=self.now, season="2026/2027").values_list("name", flat=True)
        ))

    def test_views_and_counts(self):
        expiring = JudgeProfile.objects.create(name="Vyprší", accreditation_level=1)
        self.posudok(expiring, self.assessors[0], expires_in=30)
        JudgeProfile.objects.create(name="Bez posudku", accreditation_level=1)
        JudgeProfile.objects.create(name="Neaktívny", active=False)
        pending = self.full_judge("Návrh")
        AccreditationProposal.objects.create(judge_profile=pending, target_level=2)
        review = JudgeProfile.objects.create(name="Kontrola", accreditation_level=1)
        self.posudok(review, self.assessors[0])
        AccreditationReviewCase.objects.create(
            judge_profile=review,
            kind=AccreditationReviewCase.KIND_SUSPENSION_REVIEW,
            target_level=1,
        )
        self.full_judge("Treba navrhnúť")

        judges = with_attention(worklist_queryset(now=self.now))
        counts = view_counts(judges, self.now, can_decide=True)
        self.assertEqual(set(counts), set(VIEW_KEYS))
        self.assertEqual(counts["expiring"], 1)
        self.assertEqual(counts["no_posudok"], 1)
        self.assertEqual(counts["inactive"], 1)
        self.assertEqual(counts["pending"], 1)
        self.assertEqual(counts["review"], 1)
        self.assertEqual(counts["propose"], 1)
        self.assertEqual(counts["all"], len(judges) - 1)
        by_name = {j.name: j for j in judges}
        self.assertFalse(in_view(by_name["Návrh"], "propose", self.now))
        self.assertTrue(in_view(by_name["Treba navrhnúť"], "propose", self.now))
        limited = view_counts(judges, self.now, can_decide=False)
        self.assertNotIn("review", limited)
        self.assertNotIn("propose", limited)
        self.assertNotIn("pending", limited)

    def test_query_count_does_not_grow_with_judges(self):
        AccreditationProposal.objects.create(
            judge_profile=self.full_judge("Judge 0"), target_level=2
        )
        for i in range(1, 3):
            self.full_judge(f"Judge {i}")

        def run():
            with CaptureQueriesContext(connection) as ctx:
                judges = with_attention(list(worklist_queryset(now=self.now, season="2026/2027")))
            return len(judges), len(ctx.captured_queries)

        rows, baseline = run()
        self.assertEqual(rows, 3 + len(self.assessors))
        for i in range(3, 30):
            self.full_judge(f"Judge {i}")
        rows, queries = run()
        self.assertEqual((rows, queries), (30 + len(self.assessors), baseline))
