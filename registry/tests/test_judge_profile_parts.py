from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from registry.judge_profile_parts import (
    JUDGE_POSITIVE_TARGET,
    accreditation_checklist,
    judge_since_season,
    mark_validity,
)
from registry.models import Feedback, JudgeActivityStat, JudgeProfile, Tournament
from registry.services import get_or_create_current_cycle
from registry.tests.test_views import create_activity_tournament


class ChecklistTests(TestCase):
    def test_checklist_counts_met_rows_against_can_rule(self):
        judge = JudgeProfile.objects.create(name="A", accreditation_level=1)
        c = accreditation_checklist(judge, {"positive_count": 3, "assessor_count": 1, "ratio": 0.75})
        self.assertEqual((c["next_level"], c["met_count"], c["total"]), (2, 2, 3))
        self.assertEqual([r["key"] for r in c["rows"]], ["positive", "assessors", "ratio"])
        self.assertEqual([r["needed"] for r in c["rows"]], ["3", "2", "60 %"])
        self.assertEqual([r["value"] for r in c["rows"]], ["3", "1", "75 %"])
        self.assertEqual([r["met"] for r in c["rows"]], [True, False, True])

    def test_checklist_positive_target_override(self):
        judge = JudgeProfile.objects.create(name="A", accreditation_level=1)
        summary = {"positive_count": 3, "assessor_count": 2, "ratio": 1.0}
        default = accreditation_checklist(judge, summary)["rows"][0]
        own = accreditation_checklist(judge, summary, positive_target=JUDGE_POSITIVE_TARGET)["rows"][0]
        self.assertEqual((default["needed"], default["met"]), ("3", True))
        self.assertEqual((own["needed"], own["met"]), ("4", False))
        self.assertEqual(JUDGE_POSITIVE_TARGET, 4)

    def test_ratio_is_floored_so_unmet_never_reads_as_needed(self):
        judge = JudgeProfile.objects.create(name="A", accreditation_level=1)
        ratio_row = lambda r: accreditation_checklist(
            judge, {"positive_count": 0, "assessor_count": 0, "ratio": r})["rows"][2]
        row = ratio_row(0.595)
        self.assertEqual((row["value"], row["met"]), ("59 %", False))
        self.assertEqual(ratio_row(0.58)["value"], "58 %")
        self.assertEqual(ratio_row(0.6)["value"], "60 %")

    def test_no_checklist_at_level_three(self):
        self.assertIsNone(accreditation_checklist(JudgeProfile(accreditation_level=3), {}))

    def test_judge_since_is_first_activity_season(self):
        judge = JudgeProfile.objects.create(name="A")
        for i, season in enumerate(("2024/2025", "2023/2024"), start=1):
            JudgeActivityStat.objects.create(
                judge_profile=judge,
                activity_tournament=create_activity_tournament(i, name=f"T{i}", season=season),
                total_count=1,
            )
        self.assertEqual(judge_since_season(judge), "2023/2024")
        self.assertEqual(judge_since_season(JudgeProfile.objects.create(name="B")), "")

    def test_checklist_renders_ticks(self):
        judge = JudgeProfile.objects.create(name="A", accreditation_level=1)
        c = accreditation_checklist(judge, {"positive_count": 3, "assessor_count": 1, "ratio": 0.75})
        html = render_to_string("registry/ui/checklist.html", {"checklist": c, "you": True})
        self.assertIn('class="data-table checklist"', html)
        self.assertIn("Máš", html)
        self.assertEqual(html.count('class="tick is-met"'), 2)
        self.assertEqual(html.count("nesplnené"), 1)
        self.assertIn(">Má<", render_to_string("registry/ui/checklist.html", {"checklist": c, "you": False}))


class RecordListTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.judge = JudgeProfile.objects.create(name="Judge", accreditation_level=1)
        self.assessor = JudgeProfile.objects.create(name="Assessor", accreditation_level=3)
        self.tournament = Tournament.objects.create(
            source_system="tabbycat", tabbycat_id=1, slug="t", name="Turnaj T"
        )
        self.index = 0

    def posudok(self, assessment="positive", expires_in=200, counts=True):
        self.index += 1
        return Feedback.objects.create(
            source_system="manual",
            source_feedback_id=f"p-{self.index}",
            idempotency_key=f"manual:p:{self.index}",
            judge_profile=self.judge,
            source_judge_profile=self.assessor,
            tournament=self.tournament,
            source_type=Feedback.SOURCE_ADJUDICATOR,
            adjudicator_assessment=assessment,
            assessment_expires_at=self.now + timedelta(days=expires_in),
            assessment_cycle=get_or_create_current_cycle(self.judge),
            assessment_counts_toward_accreditation=counts,
            source_created_at=self.now - timedelta(days=10),
            raw_payload_hash=f"h-{self.index}",
        )

    def secret_row(self):
        row = mark_validity([self.posudok()], self.now)[0]
        row.assessment_comment_display = "Tajný komentár"
        row.display_answers = [{"label": "Q", "value": "Tajná odpoveď"}]
        return row

    def render(self, rows, **extra):
        context = {"rows": rows, "who": "assessor", "show_expiry": True}
        context.update(extra)
        return render_to_string("registry/ui/record_list.html", context)

    def test_record_list_closed_never_renders_comment(self):
        html = self.render([self.secret_row()], expandable=False)
        for text in ("Tajný komentár", "Tajná odpoveď", "<details", "record-body", "record-preview"):
            self.assertNotIn(text, html)
        self.assertIn("Assessor", html)
        self.assertIn("Turnaj T", html)

    def test_record_list_open_shows_preview_and_body(self):
        html = self.render([self.secret_row()], expandable=True, can_edit=True)
        self.assertIn('<details class="record', html)
        self.assertIn('class="record-preview"', html)
        self.assertIn("Tajný komentár", html)
        self.assertIn("Tajná odpoveď", html)
        self.assertIn("/edit", html)

    def test_expired_valid_and_not_counting_markers(self):
        expired, valid, soon = mark_validity(
            [self.posudok(expires_in=-1), self.posudok(counts=False), self.posudok(expires_in=10)],
            self.now,
        )
        self.assertTrue(expired.is_expired and expired.is_past and not expired.is_archived)
        self.assertFalse(valid.counts_now or valid.is_past)
        html = self.render([expired], expandable=False)
        self.assertIn("Vypršal", html)
        self.assertIn("is-past", html)
        self.assertNotIn("neráta sa", html)
        self.assertIn("neráta sa", self.render([valid], expandable=False))
        self.assertIn("is-soon", self.render([soon], expandable=False))
        self.assertNotIn("is-soon", self.render([valid], expandable=False))

    def test_mark_validity_adds_no_queries_with_select_related(self):
        for _ in range(3):
            self.posudok()
        rows = list(Feedback.objects.select_related("assessment_cycle").filter(judge_profile=self.judge))
        self.assertTrue(all(row.assessment_cycle_id for row in rows))
        with self.assertNumQueries(0):
            mark_validity(rows, self.now)

    def test_negative_result_and_links(self):
        row = mark_validity([self.posudok(assessment="negative")], self.now)[0]
        html = self.render([row], expandable=False)
        self.assertIn("state--bad", html)
        self.assertNotIn("<a ", html)
        self.assertIn(f"/{self.assessor.public_id}", self.render([row], expandable=False, link_people=True))

    def test_empty_message(self):
        self.assertIn("Nič tu nie je", self.render([], expandable=False, empty="Nič tu nie je"))


class JudgeProfileCssTests(SimpleTestCase):
    def test_block_exists_and_uses_no_green(self):
        css = Path(settings.BASE_DIR, "registry/static/registry/css/ui.css").read_text()
        block = css[css.index("/* ---- Judge profiles ---- */"):]
        for sel in (".record-line", ".category-card", ".checklist .tick", ".action-panel", ".season-group",
                    "/* shared */", "/* Správa judge page */", "/* Môj profil */"):
            self.assertIn(sel, block)
        self.assertNotIn("--ui-green", block)
        self.assertNotIn("#21D46E", block.upper())
