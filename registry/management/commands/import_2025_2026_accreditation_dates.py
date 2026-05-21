from django.core.management.base import BaseCommand, CommandError

from registry.accreditation_date_import import (
    accreditation_date_entries_2025_2026,
    import_accreditation_date_batch,
)


class Command(BaseCommand):
    help = "Doplní manuálne akreditačné dátumy z dávky 2025/2026."

    def add_arguments(self, parser):
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Zapíše míľniky do databázy. Bez tejto voľby sa spustí iba dry-run.",
        )

    def handle(self, *args, **options):
        entries, skipped = accreditation_date_entries_2025_2026()
        summary = import_accreditation_date_batch(
            entries,
            commit=options["commit"],
        )
        summary.skipped.extend(skipped)
        mode = "COMMIT" if summary.commit else "DRY-RUN"
        self.stdout.write(f"{mode}: akreditačné dátumy 2025/2026")
        self.stdout.write(f"planned: {len(summary.plans)}")
        self.stdout.write(f"already_present: {len(summary.already_present)}")
        self.stdout.write(f"skipped: {len(summary.skipped)}")
        if summary.already_present:
            self.stdout.write("already_present_names: " + ", ".join(summary.already_present))
        for skip_reason in summary.skipped:
            self.stdout.write(f"skipped_reason: {skip_reason}")

        for plan in summary.plans:
            tournament_label = (
                plan.activity_tournament.tournament_short_name
                or plan.activity_tournament.tournament_name
                if plan.activity_tournament
                else "bez turnaja"
            )
            self.stdout.write(
                f"{plan.entry.judge_name}: {plan.entry.expected_level}. stupeň "
                f"{plan.entry.achieved_on.isoformat()} | progres "
                f"{plan.debates_since_previous_level} | shadow "
                f"{plan.shadow_debates_since_previous_level} | celkom "
                f"{plan.cumulative_debates} | {tournament_label}"
            )

        if summary.issues:
            for issue in summary.issues:
                self.stderr.write(self.style.ERROR(issue))
            raise CommandError("Dávka má problémy; nič sa nezapísalo.")

        if summary.commit:
            self.stdout.write(self.style.SUCCESS(f"created: {summary.created_count}"))
        else:
            self.stdout.write(self.style.WARNING("Dry-run only. Použi --commit pre zápis."))
