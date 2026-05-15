import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import CommandError, call_command
from django.test import TestCase
from openpyxl import Workbook

from registry.models import JudgeActivityStat, JudgeActivityTournament, JudgeProfile
from registry.referee_activity_import import parse_referee_activity_workbook


def save_workbook(workbook):
    handle = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    handle.close()
    workbook.save(handle.name)
    return Path(handle.name)


def add_modern_sheet(workbook, title, rows):
    sheet = workbook.create_sheet(title)
    sheet.cell(row=2, column=22, value=f"Turnaje v sezóne {title.replace('-', '/')}")
    codes = ["SN251", "SC241", "1Z", "FSDL", "RS"]
    for offset, code in enumerate(codes):
        sheet.cell(row=3, column=22 + offset, value=code)
    for row_number, name, counts in rows:
        sheet.cell(row=row_number, column=1, value=name)
        for code, count in counts.items():
            sheet.cell(row=row_number, column=22 + codes.index(code), value=count)
    return sheet


class RefereeActivityImportTests(TestCase):
    def test_parser_reads_modern_sheet_and_skips_rs(self):
        workbook = Workbook()
        workbook.remove(workbook.active)
        add_modern_sheet(
            workbook,
            "2025-2026",
            [
                (5, "Anna Nováková", {"SN251": 2, "1Z": 3, "FSDL": 1, "RS": 9}),
                (6, "Beata Kováčová", {"1Z": 1}),
            ],
        )
        path = save_workbook(workbook)

        tournaments = parse_referee_activity_workbook(path)

        self.assertEqual([tournament.code for tournament in tournaments], ["SN251", "1Z", "FSDL"])
        self.assertEqual([tournament.debate_count for tournament in tournaments], [2, 4, 1])
        self.assertEqual(tournaments[0].season, "2025/2026")
        self.assertEqual(tournaments[1].tournament_name, "1. západoslovenský turnaj 2025/2026")

    def test_parser_reads_old_2018_layout(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "2018-2019"
        sheet.cell(row=1, column=30, value="T  u  r  n  a  j          v          s  e  z  ó  n  e")
        for offset, code in enumerate(["1V", "1Z", "BSDC", "FSDL"]):
            sheet.cell(row=2, column=30 + offset, value=code)
        sheet.cell(row=4, column=1, value="Dávid Birošík")
        sheet.cell(row=4, column=30, value=4)
        sheet.cell(row=4, column=31, value=2)
        sheet.cell(row=4, column=32, value=5)
        path = save_workbook(workbook)

        tournaments = parse_referee_activity_workbook(path)

        self.assertEqual([tournament.code for tournament in tournaments], ["1V", "1Z"])
        self.assertEqual([tournament.debate_count for tournament in tournaments], [4, 2])
        self.assertEqual(tournaments[0].tournament_name, "1. východoslovenský turnaj 2018/2019")

    def test_command_imports_each_tournament_column_and_is_idempotent(self):
        JudgeProfile.objects.create(name="Anna Current")
        workbook = Workbook()
        workbook.remove(workbook.active)
        add_modern_sheet(
            workbook,
            "2025-2026",
            [
                (5, "Anna Current", {"1Z": 2, "FSDL": 3, "RS": 9}),
                (6, "Fresh Current", {"1Z": 1}),
            ],
        )
        add_modern_sheet(
            workbook,
            "2024-2025",
            [
                (5, "Old Person", {"SC241": 4}),
            ],
        )
        path = save_workbook(workbook)

        call_command("import_referee_activity_xlsx", str(path), "--commit", stdout=StringIO())
        call_command("import_referee_activity_xlsx", str(path), "--commit", stdout=StringIO())

        self.assertEqual(JudgeActivityTournament.objects.count(), 3)
        self.assertEqual(JudgeActivityStat.objects.count(), 4)
        stats = JudgeActivityStat.objects.order_by(
            "activity_tournament__season", "activity_tournament__tournament_short_name", "judge_profile__name"
        )
        self.assertTrue(all(stat.chair_count == 0 for stat in stats))
        self.assertTrue(all(stat.trainee_count == 0 for stat in stats))
        self.assertTrue(all(stat.panellist_count == 0 for stat in stats))
        self.assertTrue(all(stat.unknown_count == stat.total_count for stat in stats))
        self.assertEqual(sum(stat.total_count for stat in stats), 10)
        self.assertTrue(JudgeProfile.objects.get(name="Fresh Current").active)
        self.assertFalse(JudgeProfile.objects.get(name="Old Person").active)

    def test_command_dry_run_does_not_write(self):
        workbook = Workbook()
        workbook.remove(workbook.active)
        add_modern_sheet(
            workbook,
            "2025-2026",
            [(5, "Anna Dry Run", {"1Z": 2})],
        )
        path = save_workbook(workbook)

        call_command("import_referee_activity_xlsx", str(path), stdout=StringIO())

        self.assertEqual(JudgeActivityTournament.objects.count(), 0)
        self.assertEqual(JudgeActivityStat.objects.count(), 0)
        self.assertEqual(JudgeProfile.objects.count(), 0)

    def test_command_stops_on_ambiguous_exact_name(self):
        JudgeProfile.objects.create(name="Ambiguous Person")
        JudgeProfile.objects.create(name="Ambiguous   Person")
        workbook = Workbook()
        workbook.remove(workbook.active)
        add_modern_sheet(
            workbook,
            "2025-2026",
            [(5, "Ambiguous Person", {"1Z": 2})],
        )
        path = save_workbook(workbook)

        with self.assertRaises(CommandError):
            call_command("import_referee_activity_xlsx", str(path), "--commit", stdout=StringIO())

        self.assertEqual(JudgeActivityTournament.objects.count(), 0)
        self.assertEqual(JudgeActivityStat.objects.count(), 0)
