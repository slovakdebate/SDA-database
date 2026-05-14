from django.core.management.base import BaseCommand, CommandError

from registry.services import deactivate_inactive_judges


class Command(BaseCommand):
    help = "Deactivate active judge profiles that have been inactive past the SDA threshold."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview candidates without writing changes. This is the default.",
        )
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Write changes. Without this flag the command only prints a dry-run.",
        )

    def handle(self, *args, **options):
        if options["dry_run"] and options["commit"]:
            raise CommandError("--dry-run and --commit cannot be used together.")
        commit = options["commit"]
        candidates = deactivate_inactive_judges(commit=commit)
        mode = "COMMIT" if commit else "DRY-RUN"
        self.stdout.write(f"Automatic judge deactivation {mode}")
        self.stdout.write(f"candidates: {len(candidates)}")
        for candidate in candidates:
            self.stdout.write(
                " - "
                f"{candidate.judge.name} "
                f"({candidate.judge.accreditation_level}. Stupeň), "
                f"reference={candidate.reference_at.date().isoformat()}, "
                f"due={candidate.due_at.date().isoformat()}, "
                f"limit={candidate.limit_days}d"
            )
        if not commit:
            self.stdout.write("No database changes were written. Use --commit to deactivate.")
