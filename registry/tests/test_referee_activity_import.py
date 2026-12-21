import tempfile
from datetime import date
from io import StringIO
from pathlib import Path

from django.core.management import CommandError, call_command
from django.db.models import Sum
from django.test import TestCase
from openpyxl import Workbook
from openpyxl.worksheet.table import Table, TableStyleInfo

from registry.models import (
    JudgeAccreditationMilestone,
    JudgeActivityRoundRecord,
    JudgeActivityStat,
    JudgeActivityTournament,
    JudgeProfile,
    Season,
    Tournament,
)
from registry.accreditation_date_import import MANUAL_ACCREDITATION_DATE_SOURCE_CODE
from registry.referee_activity_import import parse_referee_activity_workbook
from registry.referee_officials_import import parse_referee_officials_workbook


def save_workbook(workbook):
    handle = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    handle.close()
    workbook.save(handle.name)
    return Path(handle.name)


def add_modern_sheet(workbook, title, rows, codes=None):
    sheet = workbook.create_sheet(title)
    sheet.cell(row=2, column=22, value=f"Turnaje v sezóne {title.replace('-', '/')}")
    codes = codes or ["SN251", "SC241", "1Z", "FSDL", "RS"]
    for offset, code in enumerate(codes):
        sheet.cell(row=3, column=22 + offset, value=code)
    for row_number, name, counts in rows:
        sheet.cell(row=row_number, column=1, value=name)
        for code, count in counts.items():
            sheet.cell(row=row_number, column=22 + codes.index(code), value=count)
    return sheet


def save_text(content, suffix=".ics"):
    handle = tempfile.NamedTemporaryFile(suffix=suffix, delete=False, mode="w", encoding="utf-8")
    handle.write(content)
    handle.close()
    return Path(handle.name)


def add_officials_sheet(workbook):
    sheet = workbook.active
    sheet.title = "hlavná"
    headers = [
        "rozhodca",
        "deb 24_25",
        "SC241-1",
        "SC241-2",
        "SZ252-1",
        "SZ252-2",
        "FSDL25-1",
        "FSDL25-2",
    ]
    sheet.merge_cells("C18:D18")
    sheet["C18"] = "1 celoslovák"
    sheet.merge_cells("E18:F18")
    sheet["E18"] = "3 západ"
    sheet.merge_cells("G18:H18")
    sheet["G18"] = "finále"
    for column, header in enumerate(headers, start=1):
        sheet.cell(row=19, column=column, value=header)
    sheet["B20"] = '=COUNT(Roz_master[[#This Row],[SC241-1]:[SZ252-2]])'
    rows = [
        ("Anna Officials", [0, 0, 1, 1, 1, 1]),
        ("Beata Officials", [None, None, 1, 2, None, None]),
        ("Cyril Officials", ["x", None, None, None, None, None]),
    ]
    for row_number, (name, values) in enumerate(rows, start=20):
        sheet.cell(row=row_number, column=1, value=name)
        for offset, value in enumerate(values, start=3):
            sheet.cell(row=row_number, column=offset, value=value)
    table = Table(displayName="Roz_master", ref="A19:H22")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
    sheet.add_table(table)
    return sheet


def sample_calendar_ics():
    return """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20241004
DTEND;VALUE=DATE:20241006
SUMMARY:Celoslovenský debatný turnaj (SC241)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20250321
DTEND;VALUE=DATE:20250323
SUMMARY:3. západoslovenský regionálny turnaj (SZ252)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20250510
DTEND;VALUE=DATE:20250512
SUMMARY:Finále Slovenskej debatnej ligy 2024/2025 (FSDL25)
END:VEVENT
END:VCALENDAR
"""


def sample_current_calendar_ics():
    return """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20251017
DTEND;VALUE=DATE:20251019
SUMMARY:Začiatočnícky seminár (SN251)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20251003
DTEND;VALUE=DATE:20251005
SUMMARY:Celoslovenský debatný turnaj (SC251)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20251107
DTEND;VALUE=DATE:20251109
SUMMARY:Začiatočnícky turnaj (SN252)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20251212
DTEND;VALUE=DATE:20251214
SUMMARY:1. západoslovenský turnaj SDL (SZ253)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20251128
DTEND;VALUE=DATE:20251130
SUMMARY:1. stredoslovenský turnaj SDL (SS253)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20251121
DTEND;VALUE=DATE:20251123
SUMMARY:1. východoslovenský turnaj SDL (SV253)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260130
DTEND;VALUE=DATE:20260201
SUMMARY:2. západoslovenský turnaj (SZ261)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260213
DTEND;VALUE=DATE:20260215
SUMMARY:2. stredoslovenský turnaj (SS261)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260220
DTEND;VALUE=DATE:20260222
SUMMARY:2. východoslovenský turnaj (SV261)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260307
DTEND;VALUE=DATE:20260309
SUMMARY:3. západoslovenský turnaj (SZ262)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260321
DTEND;VALUE=DATE:20260323
SUMMARY:3. stredoslovenský turnaj (SS262)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260328
DTEND;VALUE=DATE:20260330
SUMMARY:3. východoslovenský turnaj (SV262)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260502
DTEND;VALUE=DATE:20260505
SUMMARY:Finále Slovenskej debatnej ligy 2026
END:VEVENT
END:VCALENDAR
"""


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

    def test_parser_maps_current_season_columns_to_calendar_codes(self):
        workbook = Workbook()
        workbook.remove(workbook.active)
        add_modern_sheet(
            workbook,
            "2025-2026",
            [
                (
                    5,
                    "Anna Nováková",
                    {
                        "SN251": 2,
                        "CELOSLOVÁK": 3,
                        "SN252": 1,
                        "1Z": 4,
                        "1S": 5,
                        "1V": 6,
                        "2Z": 7,
                        "2S": 8,
                        "2V": 9,
                        "3Z": 10,
                        "3S": 11,
                        "3V": 12,
                        "FSDL": 13,
                        "RS": 99,
                    },
                )
            ],
            codes=[
                "SN251",
                "CELOSLOVÁK",
                "SN252",
                "1Z",
                "1S",
                "1V",
                "2Z",
                "2S",
                "2V",
                "3Z",
                "3S",
                "3V",
                "FSDL",
                "RS",
            ],
        )
        path = save_workbook(workbook)
        calendar_path = save_text(sample_current_calendar_ics())

        tournaments = parse_referee_activity_workbook(
            path,
            calendar_ics_path=calendar_path,
            only_season="2025/2026",
        )

        self.assertEqual(
            [tournament.code for tournament in tournaments],
            [
                "SN251",
                "SC251",
                "SN252",
                "SZ253",
                "SS253",
                "SV253",
                "SZ261",
                "SS261",
                "SV261",
                "SZ262",
                "SS262",
                "SV262",
                "FSDL26",
            ],
        )
        self.assertEqual(tournaments[1].source_code, "CELOSLOVÁK")
        self.assertEqual(tournaments[1].tournament_short_name, "SC251 · celoslovák")
        self.assertEqual(tournaments[9].tournament_short_name, "SZ262 · 3. západ")
        self.assertEqual(tournaments[12].tournament_short_name, "FSDL26 · finále")
        self.assertEqual(tournaments[0].starts_on.isoformat(), "2025-10-17")
        self.assertEqual(tournaments[1].starts_on.isoformat(), "2025-10-03")
        self.assertEqual(tournaments[9].starts_on.isoformat(), "2026-03-07")
        self.assertEqual(tournaments[12].starts_on.isoformat(), "2026-05-02")
        self.assertEqual(sum(tournament.debate_count for tournament in tournaments), 91)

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
        old_current = JudgeActivityTournament.objects.create(
            source_system="legacy-referee-table",
            source_season_id="2025-2026",
            source_break_tournament_id="1z",
            source_tournament_id=123,
            tournament=Tournament.objects.create(
                source_system="legacy-referee-table", tabbycat_id=123, slug="old-1z", name="Old 1Z", season="2025/2026"
            ),
            season_slug="2025-2026",
            season_name="Old 2025/2026",
            tournament_slug="old-1z",
            tournament_name="Old 1Z",
            tournament_short_name="1Z",
            tournament_season="2025/2026",
        )
        workbook = Workbook()
        workbook.remove(workbook.active)
        add_modern_sheet(
            workbook,
            "2025-2026",
            [
                (5, "Anna Current", {"3Z": 2, "FSDL": 3, "RS": 9}),
                (6, "Fresh Current", {"3Z": 1}),
            ],
            codes=["3Z", "FSDL", "RS"],
        )
        add_modern_sheet(
            workbook,
            "2024-2025",
            [
                (5, "Old Person", {"SC241": 4}),
            ],
        )
        path = save_workbook(workbook)
        calendar_path = save_text(sample_current_calendar_ics())

        call_command(
            "import_referee_activity_xlsx",
            str(path),
            "--calendar-ics",
            str(calendar_path),
            "--commit",
            stdout=StringIO(),
        )
        call_command(
            "import_referee_activity_xlsx",
            str(path),
            "--calendar-ics",
            str(calendar_path),
            "--commit",
            stdout=StringIO(),
        )

        self.assertEqual(JudgeActivityTournament.objects.count(), 3)
        self.assertFalse(JudgeActivityTournament.objects.filter(pk=old_current.pk).exists())
        self.assertEqual(JudgeActivityStat.objects.count(), 4)
        stats = JudgeActivityStat.objects.order_by(
            "activity_tournament__tournament__season", "activity_tournament__tournament_short_name", "judge_profile__name"
        )
        self.assertTrue(all(stat.chair_count == 0 for stat in stats))
        self.assertTrue(all(stat.trainee_count == 0 for stat in stats))
        self.assertTrue(all(stat.panellist_count == 0 for stat in stats))
        self.assertTrue(all(stat.unknown_count == stat.total_count for stat in stats))
        self.assertEqual(sum(stat.total_count for stat in stats), 7)
        self.assertEqual(sum(stat.fsdl_count for stat in stats), 3)
        current_tournament = JudgeActivityTournament.objects.get(
            tournament_short_name="SZ262 · 3. západ"
        )
        self.assertEqual(current_tournament.source_break_tournament_id, "sz262")
        self.assertEqual(current_tournament.frozen_at.date().isoformat(), "2026-03-07")
        self.assertTrue(
            JudgeActivityTournament.objects.get(tournament_short_name="FSDL26 · finále").tournament.is_fsdl
        )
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


class RefereeOfficialsImportTests(TestCase):
    def test_parser_reads_round_level_values_and_calendar_dates(self):
        workbook = Workbook()
        add_officials_sheet(workbook)
        path = save_workbook(workbook)
        calendar_path = save_text(sample_calendar_ics())

        tournaments, invalid_values = parse_referee_officials_workbook(
            path, calendar_ics_path=calendar_path
        )

        self.assertEqual(invalid_values, [])
        self.assertEqual([tournament.code for tournament in tournaments], ["SC241", "SZ252", "FSDL25"])
        self.assertEqual(tournaments[0].starts_on.isoformat(), "2024-10-04")
        self.assertEqual(tournaments[1].tournament_short_name, "SZ252 · 3. západ")
        self.assertEqual(tournaments[2].tournament_short_name, "FSDL25 · finále")
        self.assertEqual(tournaments[0].judged_round_count, 2)
        self.assertEqual(tournaments[0].attendance_count, 1)

    def test_parser_reports_formula_cells_in_round_data(self):
        workbook = Workbook()
        sheet = add_officials_sheet(workbook)
        sheet["C20"] = "=1+1"
        path = save_workbook(workbook)
        calendar_path = save_text(sample_calendar_ics())

        tournaments, invalid_values = parse_referee_officials_workbook(
            path, calendar_ics_path=calendar_path
        )

        self.assertEqual(invalid_values[0]["header"], "SC241-1")
        self.assertEqual(invalid_values[0]["value"], "=1+1")
        self.assertEqual(tournaments[0].judged_round_count, 1)

    def test_calendar_matches_sc_national_tournament_without_code(self):
        workbook = Workbook()
        add_officials_sheet(workbook)
        path = save_workbook(workbook)
        calendar_path = save_text(
            """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20241004
DTEND;VALUE=DATE:20241006
SUMMARY:SDP Prvý turnaj sezóny 2024/2025
END:VEVENT
END:VCALENDAR
"""
        )

        tournaments, invalid_values = parse_referee_officials_workbook(
            path, calendar_ics_path=calendar_path
        )

        self.assertEqual(invalid_values, [])
        self.assertEqual(tournaments[0].code, "SC241")
        self.assertEqual(tournaments[0].starts_on.isoformat(), "2024-10-04")
        self.assertEqual(tournaments[0].calendar_summary, "SDP Prvý turnaj sezóny 2024/2025")

    def test_import_keeps_curated_milestones_and_assigns_seasons(self):
        curated_judge = JudgeProfile.objects.create(name="Kurátorka Dát")
        curated = JudgeAccreditationMilestone.objects.create(
            judge_profile=curated_judge,
            level=1,
            achieved_on=date(2026, 4, 17),
            source_system=JudgeAccreditationMilestone.SOURCE_REFEREE_OFFICIALS,
            source_code=MANUAL_ACCREDITATION_DATE_SOURCE_CODE,
        )

        workbook = Workbook()
        add_officials_sheet(workbook)
        path = save_workbook(workbook)

        call_command(
            "import_referee_officials_xlsx",
            str(path),
            "--commit",
            stdout=StringIO(),
        )

        curated.refresh_from_db()
        self.assertEqual(curated.season.name, "2025/2026")
        derived = JudgeAccreditationMilestone.objects.exclude(pk=curated.pk)
        self.assertTrue(derived.exists())
        self.assertFalse(derived.filter(season__isnull=True).exists())

    def test_milestones_count_unmatched_shadow_tournaments_by_sheet_order(self):
        workbook = Workbook()
        add_officials_sheet(workbook)
        path = save_workbook(workbook)
        calendar_path = save_text(
            """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20250321
DTEND;VALUE=DATE:20250323
SUMMARY:3. západoslovenský regionálny turnaj (SZ252)
END:VEVENT
END:VCALENDAR
"""
        )

        call_command(
            "import_referee_officials_xlsx",
            str(path),
            "--calendar-ics",
            str(calendar_path),
            "--commit",
            stdout=StringIO(),
        )

        anna = JudgeProfile.objects.get(name="Anna Officials")
        anna_milestone = JudgeAccreditationMilestone.objects.get(
            judge_profile=anna,
            level=1,
        )
        self.assertEqual(anna_milestone.achieved_on.isoformat(), "2025-03-20")
        self.assertEqual(anna_milestone.debates_since_previous_level, 2)
        self.assertEqual(anna_milestone.shadow_debates_since_previous_level, 2)
        self.assertEqual(anna_milestone.cumulative_debates, 2)

    def test_milestones_prefer_calendar_dates_over_sheet_order(self):
        workbook = Workbook()
        sheet = add_officials_sheet(workbook)
        sheet["C20"] = 1
        sheet["D20"] = 1
        sheet["E20"] = 0
        sheet["F20"] = 0
        sheet["G20"] = None
        sheet["H20"] = None
        path = save_workbook(workbook)
        calendar_path = save_text(
            """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20250321
DTEND;VALUE=DATE:20250323
SUMMARY:Celoslovenský debatný turnaj (SC241)
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20241004
DTEND;VALUE=DATE:20241006
SUMMARY:3. západoslovenský regionálny turnaj (SZ252)
END:VEVENT
END:VCALENDAR
"""
        )

        call_command(
            "import_referee_officials_xlsx",
            str(path),
            "--calendar-ics",
            str(calendar_path),
            "--commit",
            stdout=StringIO(),
        )

        anna = JudgeProfile.objects.get(name="Anna Officials")
        anna_milestone = JudgeAccreditationMilestone.objects.get(
            judge_profile=anna,
            level=1,
        )
        self.assertEqual(anna_milestone.achieved_on.isoformat(), "2025-03-20")
        self.assertEqual(anna_milestone.debates_since_previous_level, 2)
        self.assertEqual(anna_milestone.shadow_debates_since_previous_level, 2)
        self.assertEqual(anna_milestone.cumulative_debates, 2)

    def test_rerun_keeps_tournament_assignment(self):
        workbook = Workbook()
        add_officials_sheet(workbook)
        path = save_workbook(workbook)
        calendar_path = save_text(sample_calendar_ics())

        def run_import():
            call_command(
                "import_referee_officials_xlsx",
                str(path),
                "--calendar-ics",
                str(calendar_path),
                "--commit",
                stdout=StringIO(),
            )

        run_import()
        staff_season, _ = Season.objects.get_or_create(
            name="2019/2020",
            defaults={"slug": "2019-2020", "starts_on": date(2019, 9, 1), "ends_on": date(2020, 8, 31)},
        )
        tournament = Tournament.objects.filter(
            source_system="legacy-referee-table"
        ).first()
        tournament.season_ref = staff_season
        tournament.save()
        activity_ids = set(
            JudgeActivityTournament.objects.filter(tournament=tournament).values_list("pk", flat=True)
        )
        self.assertTrue(activity_ids)

        run_import()

        tournament.refresh_from_db()
        self.assertEqual(tournament.season_ref, staff_season)
        new_activity = JudgeActivityTournament.objects.filter(tournament=tournament)
        self.assertTrue(new_activity.exists())
        self.assertFalse(activity_ids & set(new_activity.values_list("pk", flat=True)))

    def test_command_imports_rounds_stats_milestones_and_preserves_newer_season(self):
        workbook = Workbook()
        add_officials_sheet(workbook)
        path = save_workbook(workbook)
        calendar_path = save_text(sample_calendar_ics())
        old_overlap = JudgeActivityTournament.objects.create(
            source_system="legacy-referee-table",
            source_season_id="2024-2025",
            source_break_tournament_id="old",
            source_tournament_id=1,
            tournament=Tournament.objects.create(
                source_system="legacy-referee-table", tabbycat_id=1, slug="old-2024", name="Old overlap", season="2024/2025"
            ),
            season_slug="2024-2025",
            season_name="Old 2024/2025",
            tournament_slug="old-2024",
            tournament_name="Old overlap",
            tournament_short_name="OLD",
            tournament_season="2024/2025",
        )
        keep_newer = JudgeActivityTournament.objects.create(
            source_system="legacy-referee-table",
            source_season_id="2025-2026",
            source_break_tournament_id="newer",
            source_tournament_id=2,
            tournament=Tournament.objects.create(
                source_system="legacy-referee-table", tabbycat_id=2, slug="newer-2025", name="Newer season", season="2025/2026"
            ),
            season_slug="2025-2026",
            season_name="Kept 2025/2026",
            tournament_slug="newer-2025",
            tournament_name="Newer season",
            tournament_short_name="NEW",
            tournament_season="2025/2026",
        )

        call_command(
            "import_referee_officials_xlsx",
            str(path),
            "--calendar-ics",
            str(calendar_path),
            "--commit",
            stdout=StringIO(),
        )

        self.assertFalse(JudgeActivityTournament.objects.filter(pk=old_overlap.pk).exists())
        self.assertTrue(JudgeActivityTournament.objects.filter(pk=keep_newer.pk).exists())
        self.assertEqual(JudgeActivityTournament.objects.filter(tournament__season="2024/2025").count(), 3)
        anna = JudgeProfile.objects.get(name="Anna Officials")
        beata = JudgeProfile.objects.get(name="Beata Officials")
        cyril = JudgeProfile.objects.get(name="Cyril Officials")
        anna_stats = JudgeActivityStat.objects.filter(judge_profile=anna).aggregate(
            unknown=Sum("unknown_count"),
            fsdl=Sum("fsdl_count"),
            trainee=Sum("trainee_count"),
            attendance=Sum("attendance_count"),
            total=Sum("total_count"),
        )
        self.assertEqual(anna_stats["unknown"], 2)
        self.assertEqual(anna_stats["fsdl"], 2)
        self.assertEqual(anna_stats["trainee"], 2)
        self.assertEqual(anna_stats["attendance"], 0)
        self.assertEqual(anna_stats["total"], 2)
        fsdl_tournament = JudgeActivityTournament.objects.get(source_break_tournament_id="fsdl25")
        self.assertTrue(fsdl_tournament.tournament.is_fsdl)
        cyril_stat = JudgeActivityStat.objects.get(judge_profile=cyril)
        self.assertEqual(cyril_stat.attendance_count, 1)
        self.assertEqual(cyril_stat.total_count, 0)
        self.assertEqual(JudgeActivityRoundRecord.objects.filter(judge_profile=anna).count(), 6)
        anna_milestone = JudgeAccreditationMilestone.objects.get(
            judge_profile=anna,
            level=1,
        )
        self.assertEqual(anna_milestone.achieved_on.isoformat(), "2025-03-20")
        self.assertEqual(anna_milestone.debates_since_previous_level, 2)
        self.assertEqual(anna_milestone.shadow_debates_since_previous_level, 2)
        level_two = JudgeAccreditationMilestone.objects.get(judge_profile=beata, level=2)
        self.assertEqual(level_two.achieved_on.isoformat(), "2025-03-21")
        self.assertEqual(level_two.debates_since_previous_level, 1)
        counts_after_first_import = {
            "profiles": JudgeProfile.objects.count(),
            "tournaments": JudgeActivityTournament.objects.count(),
            "stats": JudgeActivityStat.objects.count(),
            "rounds": JudgeActivityRoundRecord.objects.count(),
            "milestones": JudgeAccreditationMilestone.objects.count(),
        }

        call_command(
            "import_referee_officials_xlsx",
            str(path),
            "--calendar-ics",
            str(calendar_path),
            "--commit",
            stdout=StringIO(),
        )

        self.assertEqual(
            counts_after_first_import,
            {
                "profiles": JudgeProfile.objects.count(),
                "tournaments": JudgeActivityTournament.objects.count(),
                "stats": JudgeActivityStat.objects.count(),
                "rounds": JudgeActivityRoundRecord.objects.count(),
                "milestones": JudgeAccreditationMilestone.objects.count(),
            },
        )
