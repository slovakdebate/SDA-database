from django.core.management.base import BaseCommand, CommandError

from registry.services import deactivate_inactive_judges


class Command(BaseCommand):
    help = "Deaktivuje aktívne profily, ktoré sú neaktívne dlhšie ako limit SDA."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Zobrazí kandidátske profily bez zápisu zmien. Toto je predvolený režim.",
        )
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Zapíše zmeny. Bez tohto prepínača sa zobrazí iba kontrolný výpis.",
        )

    def handle(self, *args, **options):
        if options["dry_run"] and options["commit"]:
            raise CommandError("--dry-run a --commit sa nedajú použiť naraz.")
        commit = options["commit"]
        candidates = deactivate_inactive_judges(commit=commit)
        mode = "COMMIT" if commit else "DRY-RUN"
        self.stdout.write(f"Automatická deaktivácia profilov: {mode}")
        self.stdout.write(f"Kandidátske profily: {len(candidates)}")
        for candidate in candidates:
            self.stdout.write(
                " - "
                f"{candidate.judge.name} "
                f"({candidate.judge.accreditation_level}. Stupeň), "
                f"referencia={candidate.reference_at.date().isoformat()}, "
                f"termín={candidate.due_at.date().isoformat()}, "
                f"limit={candidate.limit_days}d"
            )
        if not commit:
            self.stdout.write("Do databázy sa nič nezapísalo. Na deaktiváciu použi --commit.")
