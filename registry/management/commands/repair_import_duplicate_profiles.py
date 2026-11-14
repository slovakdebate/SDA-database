"""Repair profiles duplicated by the Tabbycat feedback import.

Before the fix in ``find_or_update_judge`` an unknown Tabbycat ID (or the
assessor's per-instance ``local_id``) took precedence over the email, so the
import created a fresh profile for people who already had one. Those fresh
profiles have no assessor authorizations, so every assessment they wrote was
stored as "assessor is not authorized for target level".

The command merges each such duplicate into the original profile with the same
email and then recalculates the accreditation metadata of assessments in open
cycles. Dry-run by default.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from registry.models import JudgeProfile, UserJudgeProfileClaim
from registry.services import (
    judge_email_keys,
    merge_judge_profiles,
    recalculate_open_assessments,
)

UNAUTHORIZED_REASON = "assessor is not authorized for target level"


def is_fresh_import_duplicate(judge):
    """True for a profile that carries nothing an admin set by hand."""
    return (
        judge.accreditation_level == 0
        and not judge.assessor_authorizations.exists()
        and not judge.historical_accreditation_milestones.exists()
        and not UserJudgeProfileClaim.objects.filter(judge_profile=judge).exists()
    )


def find_duplicate_pairs():
    """Yield (duplicate, original, email) for same-email groups."""
    groups = {}
    for judge in JudgeProfile.objects.filter(active=True).order_by("created_at", "pk"):
        for key in judge_email_keys(judge):
            groups.setdefault(key, []).append(judge)

    seen = set()
    pairs = []
    skipped = []
    for email, members in groups.items():
        members = [m for m in members if m.pk not in seen]
        if len(members) < 2:
            continue
        original, *newer = members  # oldest profile is the original
        for duplicate in newer:
            if is_fresh_import_duplicate(duplicate):
                pairs.append((duplicate, original, email))
                seen.add(duplicate.pk)
            else:
                skipped.append((duplicate, original, email))
    return pairs, skipped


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
            pairs, skipped = find_duplicate_pairs()
            self.stdout.write(f"Duplikáty na zlúčenie: {len(pairs)}")
            for duplicate, original, email in pairs:
                self.stdout.write(
                    f" - {duplicate.name} [{duplicate.public_id}, vytvorený "
                    f"{duplicate.created_at:%Y-%m-%d}] -> {original.name} "
                    f"[{original.public_id}, {original.accreditation_level}. st.] ({email})"
                )
            if skipped:
                self.stdout.write(
                    f"Preskočené (duplikát má ručne nastavené údaje, zlúč ručne): {len(skipped)}"
                )
                for duplicate, original, email in skipped:
                    self.stdout.write(
                        f" - {duplicate.name} [{duplicate.public_id}] / "
                        f"{original.name} [{original.public_id}] ({email})"
                    )

            recalculated = 0
            for duplicate, original, _ in pairs:
                # merge_judge_profiles recalculates the merged profile itself.
                recalculated += merge_judge_profiles(duplicate, original).recalculated_assessments
            self.stdout.write(f"Posudky prepočítané pri zlúčení: {recalculated}")

            # Also catch profiles that were already merged by hand before the
            # merge started recalculating.
            changes = recalculate_open_assessments(
                [], extra_filter=Q(assessment_ineligibility_reason=UNAUTHORIZED_REASON)
            )
            fixed = sum(1 for _, _, after in changes if after[0])
            self.stdout.write(f"Ďalšie posudky so zmeneným stavom: {len(changes)} (teraz sa započítava: {fixed})")
            for feedback, before, after in changes:
                self.stdout.write(
                    f" - #{feedback.pk} {feedback.source_judge_profile} -> {feedback.judge_profile}: "
                    f"{before[1] or 'započítaný'} -> {after[1] or 'započítaný'}"
                )

            if not commit:
                transaction.set_rollback(True)
                self.stdout.write("Do databázy sa nič nezapísalo. Na opravu použi --commit.")
