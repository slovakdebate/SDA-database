import csv
import tempfile
from datetime import date, timedelta
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from openpyxl import Workbook

from registry.legacy_posudky import LegacyPosudkyImporter, parse_workbook
from registry.models import AccreditationCycle, Feedback, JudgeProfile, Season, Tournament
from registry.services import accreditation_summary


def build_workbook(rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "posudky"
    sheet.cell(row=1, column=1, value="Stav akreditačného procesu")
    sheet.cell(row=1, column=2, value="V zozname ?")
    sheet.cell(row=1, column=3, value="M e n o")
    sheet.cell(row=1, column=4, value="Aktuálna akreditácia")
    sheet.cell(row=1, column=5, value="Začiatočná akreditácia")
    sheet.cell(row=4, column=6, value="Dátum")
    sheet.cell(row=4, column=7, value="Pos")
    sheet.cell(row=4, column=8, value="Meno")
    for row_number, row in rows:
        sheet.cell(row=row_number, column=1, value=row["status"])
        sheet.cell(row=row_number, column=3, value=row["name"])
        sheet.cell(row=row_number, column=4, value=row["current"])
        sheet.cell(row=row_number, column=5, value=row["start"])
        for index, triple in enumerate(row.get("assessments", [])):
            column = 6 + index * 3
            sheet.cell(row=row_number, column=column, value=triple[0])
            sheet.cell(row=row_number, column=column + 1, value=triple[1])
            sheet.cell(row=row_number, column=column + 2, value=triple[2])
        for column, value in row.get("helper_values", {}).items():
            sheet.cell(row=row_number, column=column, value=value)

    handle = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    handle.close()
    workbook.save(handle.name)
    return Path(handle.name)


class LegacyPosudkyImportTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.recent = (self.now - timedelta(days=30)).replace(tzinfo=None)
        self.old = (self.now - timedelta(days=500)).replace(tzinfo=None)

    def make_judge(self, name, level=0):
        return JudgeProfile.objects.create(name=name, accreditation_level=level)

    def test_parser_reads_real_process_columns_and_ignores_helper_columns(self):
        path = build_workbook(
            [
                (
                    5,
                    {
                        "status": "Otvorený",
                        "name": "Anna Nováková",
                        "current": 0,
                        "start": 0,
                        "assessments": [(self.recent, "j", "Peter Kováč")],
                        "helper_values": {
                            39: self.recent,
                            40: "j",
                            41: "Peter Kováč",
                        },
                    },
                )
            ]
        )

        processes, issues = parse_workbook(path, now=self.now)

        self.assertEqual(len(processes), 1)
        self.assertEqual(len(processes[0].assessments), 1)
        self.assertEqual(
            processes[0].assessments[0].source_feedback_id, "posudky:r5:p1"
        )
        self.assertEqual(issues, [])

    def test_import_maps_codes_target_level_and_counts_open_recent_assessment(self):
        self.make_judge("Anna Nováková", level=1)
        self.make_judge("Peter Kováč", level=0)
        path = build_workbook(
            [
                (
                    5,
                    {
                        "status": "Otvorený",
                        "name": "Anna Nováková",
                        "current": 1,
                        "start": 1,
                        "assessments": [(self.recent, 0, "Peter Kováč")],
                    },
                )
            ]
        )

        summary = LegacyPosudkyImporter(path, now=self.now).run(commit=True)

        self.assertEqual(summary.feedback_created, 1)
        feedback = Feedback.objects.select_related("assessment_cycle").get()
        self.assertEqual(feedback.adjudicator_assessment, Feedback.ASSESSMENT_NEGATIVE)
        self.assertEqual(feedback.assessment_target_level, 2)
        self.assertTrue(feedback.assessment_counts_toward_accreditation)
        self.assertIsNone(feedback.assessment_cycle.ended_at)
        self.assertEqual(
            accreditation_summary(feedback.judge_profile)["negative_count"], 1
        )

    def test_rerun_keeps_staff_season_on_standin(self):
        self.make_judge("Anna Nováková")
        self.make_judge("Peter Kováč")
        path = build_workbook(
            [
                (
                    5,
                    {
                        "status": "Otvorený",
                        "name": "Anna Nováková",
                        "current": 0,
                        "start": 0,
                        "assessments": [(self.recent, "j", "Peter Kováč")],
                    },
                )
            ]
        )
        LegacyPosudkyImporter(path, now=self.now).run(commit=True)
        staff_season, _ = Season.objects.get_or_create(
            name="2019/2020",
            defaults={"slug": "2019-2020", "starts_on": date(2019, 9, 1), "ends_on": date(2020, 8, 31)},
        )
        tournament = Tournament.objects.get()
        source_season = tournament.season
        self.assertNotIn(source_season, ("", "2019/2020"))
        tournament.season_ref = staff_season
        tournament.save()

        LegacyPosudkyImporter(path, now=self.now).run(commit=True)

        tournament.refresh_from_db()
        self.assertEqual(tournament.season_ref, staff_season)
        self.assertEqual(tournament.season, "2019/2020")
        self.assertEqual(tournament.source_season, source_season)

    def test_closed_cycle_assessment_is_visible_but_not_counted(self):
        self.make_judge("Anna Nováková", level=1)
        self.make_judge("Peter Kováč", level=0)
        path = build_workbook(
            [
                (
                    5,
                    {
                        "status": "Dokončený",
                        "name": "Anna Nováková",
                        "current": 1,
                        "start": 0,
                        "assessments": [(self.recent, "j", "Peter Kováč")],
                    },
                )
            ]
        )

        LegacyPosudkyImporter(path, now=self.now).run(commit=True)

        feedback = Feedback.objects.select_related("assessment_cycle").get()
        self.assertFalse(feedback.assessment_counts_toward_accreditation)
        self.assertEqual(
            feedback.assessment_ineligibility_reason, "legacy closed cycle"
        )
        self.assertIsNotNone(feedback.assessment_cycle.ended_at)

    def test_import_is_idempotent(self):
        self.make_judge("Anna Nováková")
        self.make_judge("Peter Kováč")
        path = build_workbook(
            [
                (
                    5,
                    {
                        "status": "Otvorený",
                        "name": "Anna Nováková",
                        "current": 0,
                        "start": 0,
                        "assessments": [(self.recent, "j", "Peter Kováč")],
                    },
                )
            ]
        )

        first = LegacyPosudkyImporter(path, now=self.now).run(commit=True)
        second = LegacyPosudkyImporter(path, now=self.now).run(commit=True)

        self.assertEqual(first.feedback_created, 1)
        self.assertEqual(second.feedback_created, 0)
        self.assertEqual(second.feedback_updated, 1)
        self.assertEqual(Feedback.objects.count(), 1)
        target_judge = JudgeProfile.objects.get(name="Anna Nováková")
        open_cycles = target_judge.accreditation_cycles.filter(ended_at__isnull=True)
        self.assertEqual(open_cycles.count(), 1)
        self.assertEqual(
            Feedback.objects.values_list(
                "assessment_cycle_id", flat=True
            ).distinct().count(),
            1,
        )

    def test_unresolved_assessor_is_imported_with_raw_name_and_reported(self):
        self.make_judge("Anna Nováková")
        self.make_judge("Jakub Neužil")
        self.make_judge("Kuba Neužil")
        path = build_workbook(
            [
                (
                    5,
                    {
                        "status": "Otvorený",
                        "name": "Anna Nováková",
                        "current": 0,
                        "start": 0,
                        "assessments": [(self.recent, "j", "Neužil")],
                    },
                )
            ]
        )
        report = Path(tempfile.NamedTemporaryFile(suffix=".csv", delete=False).name)

        LegacyPosudkyImporter(path, now=self.now).run(commit=True, report_path=report)

        feedback = Feedback.objects.get()
        self.assertIsNone(feedback.source_judge_profile)
        self.assertEqual(feedback.source_display_name, "Neužil")
        with report.open(encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(
            rows[0]["problem"].split(":")[0], "nejednoznačný profil pre posudzovanie"
        )

    def test_known_assessor_alias_is_resolved(self):
        self.make_judge("Anna Nováková")
        assessor = self.make_judge("Sára Provazníková")
        path = build_workbook(
            [
                (
                    5,
                    {
                        "status": "Otvorený",
                        "name": "Anna Nováková",
                        "current": 0,
                        "start": 0,
                        "assessments": [(self.recent, "j", "Sára")],
                    },
                )
            ]
        )

        LegacyPosudkyImporter(path, now=self.now).run(commit=True)

        feedback = Feedback.objects.get()
        self.assertEqual(feedback.source_judge_profile, assessor)
        self.assertEqual(feedback.source_display_name, "Sára")

    def test_merged_inactive_profiles_resolve_to_canonical_profile(self):
        duplicate = self.make_judge("Kuba Neužil")
        canonical = self.make_judge("Jakub Neužil")
        duplicate.active = False
        duplicate.notes = f"Merged into {canonical.public_id} ({canonical.name})"
        duplicate.save(update_fields=["active", "notes", "updated_at"])
        path = build_workbook(
            [
                (
                    5,
                    {
                        "status": "Otvorený",
                        "name": "Kuba Neužil",
                        "current": 0,
                        "start": 0,
                        "assessments": [(self.recent, "j", "Neužil")],
                    },
                )
            ]
        )

        LegacyPosudkyImporter(path, now=self.now).run(commit=True)

        feedback = Feedback.objects.get()
        self.assertEqual(feedback.judge_profile, canonical)
        self.assertEqual(feedback.source_judge_profile, canonical)

    def test_known_target_name_alias_is_resolved(self):
        canonical = self.make_judge("Julianna Salonnová")
        assessor = self.make_judge("Peter Kováč")
        path = build_workbook(
            [
                (
                    5,
                    {
                        "status": "Otvorený",
                        "name": "Juliana Salonnová",
                        "current": 0,
                        "start": 0,
                        "assessments": [(self.recent, "j", "Peter Kováč")],
                    },
                )
            ]
        )

        LegacyPosudkyImporter(path, now=self.now).run(commit=True)

        feedback = Feedback.objects.get()
        self.assertEqual(feedback.judge_profile, canonical)
        self.assertEqual(feedback.source_judge_profile, assessor)

    def test_unparseable_date_is_imported_as_ignored(self):
        self.make_judge("Anna Nováková", level=1)
        self.make_judge("Peter Kováč")
        path = build_workbook(
            [
                (
                    5,
                    {
                        "status": "Otvorený",
                        "name": "Anna Nováková",
                        "current": 1,
                        "start": 1,
                        "assessments": [("??", "d", "Peter Kováč")],
                    },
                )
            ]
        )

        summary = LegacyPosudkyImporter(path, now=self.now).run(commit=True)

        feedback = Feedback.objects.get()
        self.assertEqual(summary.feedback_created, 1)
        self.assertTrue(feedback.ignored)
        self.assertFalse(feedback.assessment_counts_toward_accreditation)
        self.assertEqual(
            feedback.assessment_ineligibility_reason, "nečitateľný dátum"
        )

    def test_management_command_dry_run_writes_report_without_database_changes(self):
        self.make_judge("Anna Nováková")
        path = build_workbook(
            [
                (
                    5,
                    {
                        "status": "Otvorený",
                        "name": "Anna Nováková",
                        "current": 0,
                        "start": 0,
                        "assessments": [(self.recent, "", "")],
                    },
                )
            ]
        )
        report = Path(tempfile.NamedTemporaryFile(suffix=".csv", delete=False).name)

        call_command(
            "import_legacy_posudky",
            "--file",
            str(path),
            "--dry-run",
            "--report",
            str(report),
            verbosity=0,
        )

        self.assertEqual(Feedback.objects.count(), 0)
        with report.open(encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(rows[0]["problem"], "chýbajúci alebo neznámy kód posudku")
