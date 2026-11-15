"""Repair profiles duplicated by the Tabbycat feedback import.

Before the fix in ``find_or_update_judge`` an unknown Tabbycat ID (or the
assessor's per-instance ``local_id``) took precedence over the email, so the
import created a fresh profile for people who already had one. Those fresh
profiles have no assessor authorizations, so every assessment they wrote was
stored as "assessor is not authorized for target level".

Same logic as the "Opraviť a prepočítať" button on the duplicate profiles
page. Dry-run by default.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from registry.services import repair_import_duplicates


class Command(BaseCommand):
    help = (
        "Zlúči profily zduplikované Tabbycat importom (rovnaký email) do pôvodných "
        "profilov a prepočíta započítanie posudkov v otvorených cykloch."
    )

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Predvolený režim.")
        parser.add_argument("--commit", action="store_true", help="Zapíše zmeny.")

    def handle(self, *args, **options):
        if options["dry_run"] and options["commit"]:
            raise CommandError("--dry-run a --commit sa nedajú použiť naraz.")
        commit = options["commit"]
        self.stdout.write(f"Oprava duplicitných profilov: {'COMMIT' if commit else 'DRY-RUN'}")

        with transaction.atomic():
            result = repair_import_duplicates()
            self.stdout.write(f"Duplikáty na zlúčenie: {len(result.merged)}")
            for duplicate, original, email in result.merged:
                self.stdout.write(
                    f" - {duplicate.name} [{duplicate.public_id}, vytvorený "
                    f"{duplicate.created_at:%Y-%m-%d}] -> {original.name} "
                    f"[{original.public_id}, {original.accreditation_level}. st.] ({email})"
                )
            if result.skipped:
                self.stdout.write(
                    "Preskočené (duplikát má ručne nastavené údaje, zlúč ručne): "
                    f"{len(result.skipped)}"
                )
                for duplicate, original, email in result.skipped:
                    self.stdout.write(
                        f" - {duplicate.name} [{duplicate.public_id}] / "
                        f"{original.name} [{original.public_id}] ({email})"
                    )
            self.stdout.write(f"Posudky prepočítané pri zlúčení: {result.recalculated_on_merge}")
            self.stdout.write(
                f"Ďalšie posudky so zmeneným stavom: {len(result.recalculated_changes)} "
                f"(teraz sa započítava: {result.now_counting})"
            )
            for feedback, before, after in result.recalculated_changes:
                self.stdout.write(
                    f" - #{feedback.pk} {feedback.source_judge_profile} -> {feedback.judge_profile}: "
                    f"{before[1] or 'započítaný'} -> {after[1] or 'započítaný'}"
                )

            if not commit:
                transaction.set_rollback(True)
                self.stdout.write("Do databázy sa nič nezapísalo. Na opravu použi --commit.")
