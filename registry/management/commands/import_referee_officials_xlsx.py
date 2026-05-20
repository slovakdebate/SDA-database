from django.core.management.base import BaseCommand, CommandError

from registry.referee_officials_import import (
    RefereeOfficialsImportError,
    import_referee_officials_workbook,
)


class Command(BaseCommand):
    help = "Importuje historické round-level rozhodcovské dáta a odvodené akreditačné míľniky."

    def add_arguments(self, parser):
        parser.add_argument("xlsx_path")
        parser.add_argument(
            "--calendar-ics",
            dest="calendar_ics_path",
            default=None,
            help="Cesta k verejnému Google Calendar .ics exportu.",
        )
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Zapíše zmeny do databázy. Bez tejto voľby sa spustí iba dry-run.",
        )
        parser.add_argument(
            "--report",
            dest="report_path",
            default=None,
            help="Voliteľná cesta k CSV reportu importu.",
        )

    def handle(self, *args, **options):
        try:
            summary = import_referee_officials_workbook(
                options["xlsx_path"],
                calendar_ics_path=options["calendar_ics_path"],
                commit=options["commit"],
                report_path=options["report_path"],
            )
        except RefereeOfficialsImportError as exc:
            raise CommandError(str(exc)) from exc

        mode = "COMMIT" if summary.commit else "DRY-RUN"
        self.stdout.write(f"{mode}: historické akreditačné štatistiky")
        self.stdout.write(f"seasons: {', '.join(sorted(summary.seasons))}")
        self.stdout.write(f"tournaments: {summary.tournament_count}")
        self.stdout.write(f"round_records: {summary.round_record_count}")
        self.stdout.write(f"judged_rounds: {summary.judged_round_count}")
        self.stdout.write(f"attendance_only: {summary.attendance_count}")
        self.stdout.write(f"calendar_matched: {summary.calendar_matched_count}")
        self.stdout.write(f"calendar_unmatched: {len(summary.calendar_unmatched_codes)}")
        if summary.calendar_unmatched_codes:
            self.stdout.write(
                "calendar_unmatched_codes: "
                + ", ".join(summary.calendar_unmatched_codes[:30])
                + (" ..." if len(summary.calendar_unmatched_codes) > 30 else "")
            )
        self.stdout.write(f"invalid_values: {len(summary.invalid_values)}")
        self.stdout.write(f"matched_profiles: {summary.matched_profile_count}")
        self.stdout.write(f"created_profiles: {len(summary.created_profile_names)}")
        if summary.created_profile_names:
            self.stdout.write(
                "created_profile_names: "
                + ", ".join(summary.created_profile_names[:30])
                + (" ..." if len(summary.created_profile_names) > 30 else "")
            )
        self.stdout.write(f"milestones: {summary.milestone_count}")
        if summary.commit:
            self.stdout.write(f"created_tournaments: {summary.created_tournament_count}")
            self.stdout.write(f"updated_tournaments: {summary.updated_tournament_count}")
            self.stdout.write(f"written_stats: {summary.written_stat_count}")
            self.stdout.write(f"written_round_records: {summary.written_round_record_count}")
            self.stdout.write(f"written_milestones: {summary.written_milestone_count}")
        else:
            self.stdout.write(self.style.WARNING("Dry-run only. Použi --commit pre zápis."))
