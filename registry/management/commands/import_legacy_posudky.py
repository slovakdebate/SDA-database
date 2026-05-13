from django.core.management.base import BaseCommand, CommandError

from registry.legacy_posudky import LegacyPosudkyImporter, issue_counts


class Command(BaseCommand):
    help = "Import legacy adjudicator assessments from Referee Table sheet 'posudky'."

    def add_arguments(self, parser):
        parser.add_argument(
            "--file", required=True, help="Path to the legacy .xlsx file."
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Parse and validate without writing to the database.",
        )
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Write imported legacy assessments to the database.",
        )
        parser.add_argument(
            "--report",
            help="Optional CSV path for the abnormality report.",
        )

    def handle(self, *args, **options):
        if options["dry_run"] and options["commit"]:
            raise CommandError("Use either --dry-run or --commit, not both.")
        commit = bool(options["commit"])
        importer = LegacyPosudkyImporter(options["file"])
        summary = importer.run(commit=commit, report_path=options.get("report"))

        mode = "COMMIT" if commit else "DRY-RUN"
        self.stdout.write(self.style.MIGRATE_HEADING(f"Legacy posudky import {mode}"))
        for key, value in summary.as_dict().items():
            self.stdout.write(f"{key}: {value}")

        counts = issue_counts(summary.issues)
        if counts:
            self.stdout.write("abnormality_counts:")
            for label, count in sorted(counts.items()):
                self.stdout.write(f"  {label}: {count}")

        if options.get("report"):
            self.stdout.write(f"report: {options['report']}")
        if not commit:
            self.stdout.write(
                self.style.WARNING(
                    "No database changes were written. Use --commit to import."
                )
            )
