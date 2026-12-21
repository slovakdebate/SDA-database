from django.test import SimpleTestCase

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
        self.assertEqual(state(positive=5, assessors=3).label, "Treba navrhnúť na 2. stupeň")
        self.assertEqual(state(positive=2).label, "Chýba 1 posudok")
        self.assertEqual(state(active=False).label, "Neaktívny")
        self.assertEqual(state(level=3).label, "")
