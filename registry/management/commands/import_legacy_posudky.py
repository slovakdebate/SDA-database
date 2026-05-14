from django.core.management.base import BaseCommand, CommandError

from registry.legacy_posudky import LegacyPosudkyImporter, issue_counts


SUMMARY_LABELS = {
    "processes_seen": "procesy_načítané",
    "processes_with_assessments": "procesy_s_posudkami",
    "feedback_seen": "posudky_načítané",
    "feedback_importable": "posudky_importovateľné",
    "feedback_created": "posudky_vytvorené",
    "feedback_updated": "posudky_aktualizované",
    "feedback_counting": "posudky_započítané",
    "cycles_created": "cykly_vytvorené",
    "cycles_updated": "cykly_aktualizované",
    "tournaments_created": "turnaje_vytvorené",
    "tournaments_updated": "turnaje_aktualizované",
    "issues": "nezrovnalosti",
}


class Command(BaseCommand):
    help = "Importuje staršie posudky zo sheetu 'posudky'."

    def add_arguments(self, parser):
        parser.add_argument(
            "--file", required=True, help="Cesta k staršiemu .xlsx súboru."
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Načíta a skontroluje dáta bez zápisu do databázy.",
        )
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Zapíše importované posudky do databázy.",
        )
        parser.add_argument(
            "--report",
            help="Voliteľná CSV cesta pre report nezrovnalostí.",
        )

    def handle(self, *args, **options):
        if options["dry_run"] and options["commit"]:
            raise CommandError("Použi buď --dry-run, alebo --commit, nie oba naraz.")
        commit = bool(options["commit"])
        importer = LegacyPosudkyImporter(options["file"])
        summary = importer.run(commit=commit, report_path=options.get("report"))

        mode = "COMMIT" if commit else "DRY-RUN"
        self.stdout.write(self.style.MIGRATE_HEADING(f"Import starších posudkov: {mode}"))
        for key, value in summary.as_dict().items():
            self.stdout.write(f"{SUMMARY_LABELS.get(key, key)}: {value}")

        counts = issue_counts(summary.issues)
        if counts:
            self.stdout.write("počty_nezrovnalostí:")
            for label, count in sorted(counts.items()):
                self.stdout.write(f"  {label}: {count}")

        if options.get("report"):
            self.stdout.write(f"report: {options['report']}")
        if not commit:
            self.stdout.write(
                self.style.WARNING(
                    "Do databázy sa nič nezapísalo. Na import použi --commit."
                )
            )
