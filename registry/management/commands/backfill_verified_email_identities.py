from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from registry.models import VerifiedEmailIdentity
from registry.services import normalize_email


class Command(BaseCommand):
    help = (
        "Doplní overený prihlasovací email účtom, ktoré ho nemajú. "
        "Bez neho im nefunguje prihlásenie emailom ani reset hesla."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "usernames",
            nargs="*",
            help="Používateľské mená. Bez nich sa spracujú všetky aktívne účty bez identity.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Zobrazí kandidátov bez zápisu zmien. Toto je predvolený režim.",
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
        user_model = get_user_model()

        users = user_model.objects.filter(verified_email_identity__isnull=True)
        usernames = options["usernames"]
        if usernames:
            users = users.filter(username__in=usernames)
            missing = set(usernames) - set(
                user_model.objects.filter(username__in=usernames).values_list(
                    "username", flat=True
                )
            )
            if missing:
                raise CommandError(
                    "Tieto účty neexistujú: " + ", ".join(sorted(missing))
                )
        else:
            users = users.filter(is_active=True)

        mode = "COMMIT" if commit else "DRY-RUN"
        self.stdout.write(f"Doplnenie overených prihlasovacích emailov: {mode}")

        created = 0
        skipped = 0
        for user in users.order_by("username"):
            email = (user.email or "").strip()
            if not email:
                self.stdout.write(f" - {user.username}: preskočené, účet nemá email")
                skipped += 1
                continue
            normalized = normalize_email(email)
            clash = VerifiedEmailIdentity.objects.filter(
                normalized_email=normalized
            ).first()
            if clash:
                self.stdout.write(
                    f" - {user.username}: preskočené, {email} už patrí účtu "
                    f"{clash.user.username}"
                )
                skipped += 1
                continue
            self.stdout.write(f" - {user.username}: {email}")
            if commit:
                VerifiedEmailIdentity.objects.create(user=user, email=email)
            created += 1

        self.stdout.write(f"Kandidáti: {created}, preskočené: {skipped}")
        if not commit:
            self.stdout.write(
                "Do databázy sa nič nezapísalo. Na zápis použi --commit."
            )
