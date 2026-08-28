from django.core.management.base import BaseCommand

from registry.models import ActivityLeagueSeason, JudgeAccreditationMilestone, Season
from registry.seasons import normalize_season_name, season_name_for_date


class Command(BaseCommand):
    help = (
        "Priradí každému akreditačnému míľniku sezónu podľa dátumu získania "
        "a prepojí ligové sezóny s globálnymi."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Zapíše zmeny. Bez tejto voľby sa spustí iba dry-run.",
        )

    def handle(self, *args, **options):
        commit = options["commit"]
        mode = "COMMIT" if commit else "DRY-RUN"
        self.stdout.write(f"{mode}: synchronizácia sezón")

        league_updates = 0
        unnamed_league_seasons = 0
        for league_season in ActivityLeagueSeason.objects.select_related("season"):
            name = normalize_season_name(league_season.name)
            if not name:
                unnamed_league_seasons += 1
                continue
            current = league_season.season.name if league_season.season_id else None
            if current == name:
                continue
            league_updates += 1
            if not commit:
                self.stdout.write(
                    f"  liga {league_season.league}: {league_season.name} → {name}"
                )
                continue
            league_season.season = Season.objects.for_name(name)
            league_season.save(update_fields=["season"])

        milestone_updates = 0
        unparseable = 0
        for milestone in JudgeAccreditationMilestone.objects.select_related(
            "judge_profile", "season"
        ).iterator():
            name = season_name_for_date(milestone.achieved_on)
            season = Season.objects.for_name(name) if commit else None
            if not commit:
                current = milestone.season.name if milestone.season_id else None
                if current != name:
                    milestone_updates += 1
                    self.stdout.write(
                        f"  {milestone.judge_profile.name} / {milestone.level}. stupeň / "
                        f"{milestone.achieved_on}: {current or 'bez sezóny'} → {name}"
                    )
                continue
            if season is None:
                unparseable += 1
                continue
            if season.pk != milestone.season_id:
                milestone.season = season
                milestone.save(update_fields=["season"])
                milestone_updates += 1

        self.stdout.write(f"ligové sezóny: {league_updates}")
        self.stdout.write(f"míľniky: {milestone_updates}")
        if unnamed_league_seasons:
            self.stdout.write(
                f"ligové sezóny bez rozpoznaného názvu: {unnamed_league_seasons}"
            )
        if unparseable:
            self.stdout.write(f"míľniky bez rozpoznanej sezóny: {unparseable}")
