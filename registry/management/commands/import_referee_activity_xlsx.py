from django.core.management.base import BaseCommand, CommandError

from registry.referee_activity_import import (
    DEFAULT_CURRENT_REFEREE_SEASON,
    RefereeActivityImportError,
    import_referee_activity_workbook,
)


class Command(BaseCommand):
    help = "Importuje historické odrozhodované debaty z Referee Table XLSX."

    def add_arguments(self, parser):
        parser.add_argument("file", help="Cesta k Referee Table .xlsx súboru.")
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Zapíše import do databázy. Bez tejto voľby sa spustí iba dry-run.",
        )
        parser.add_argument(
            "--current-season",
            default=DEFAULT_CURRENT_REFEREE_SEASON,
            help=(
                "Sezóna, podľa ktorej sa novo vytvorené profily označia ako aktívne. "
                f"Predvolené: {DEFAULT_CURRENT_REFEREE_SEASON}."
            ),
        )
        parser.add_argument(
            "--calendar-ics",
            help="Voliteľná cesta k verejnému iCal súboru na mapovanie turnajových kódov a dátumov.",
        )
        parser.add_argument(
            "--season",
            dest="only_season",
            help="Voliteľne importuje iba jednu sezónu, napr. 2025/2026.",
        )
        parser.add_argument(
            "--report",
            help="Voliteľná cesta k CSV reportu s importovanými turnajmi a novými profilmi.",
        )

    def handle(self, *args, **options):
        try:
            summary = import_referee_activity_workbook(
                options["file"],
                commit=options["commit"],
                current_season=options["current_season"],
                report_path=options.get("report"),
                calendar_ics_path=options.get("calendar_ics"),
                only_season=options.get("only_season"),
            )
        except RefereeActivityImportError as exc:
            raise CommandError(str(exc)) from exc

        mode = "COMMIT" if summary.commit else "DRY-RUN"
        self.stdout.write(f"{mode}: historické debaty z Referee Table")
        self.stdout.write(f"Sezóny: {len(summary.seasons)}")
        self.stdout.write(f"Turnaje: {summary.tournament_count}")
        self.stdout.write(f"Riadky štatistík: {summary.stat_count}")
        self.stdout.write(f"Debaty spolu: {summary.debate_count}")
        self.stdout.write(f"Existujúce profily: {summary.matched_profile_count}")
        self.stdout.write(f"Nové profily: {len(summary.created_profile_names)}")
        if summary.created_profile_names:
            preview = ", ".join(summary.created_profile_names[:20])
            suffix = "" if len(summary.created_profile_names) <= 20 else "…"
            self.stdout.write(f"Nové profily náhľad: {preview}{suffix}")
        if summary.commit:
            self.stdout.write(f"Vytvorené turnaje: {summary.created_tournament_count}")
            self.stdout.write(f"Aktualizované turnaje: {summary.updated_tournament_count}")
            self.stdout.write(f"Zapísané štatistiky: {summary.written_stat_count}")
        else:
            self.stdout.write(
                self.style.WARNING("Do databázy sa nič nezapísalo. Na import použi --commit.")
            )
