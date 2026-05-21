from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone

from .activity_counts import (
    activity_totals_for_judge_period,
    filter_activity_stats_by_date,
)
from .models import (
    JudgeAccreditationMilestone,
    JudgeActivityRoundRecord,
    JudgeActivityStat,
    JudgeActivityTournament,
    JudgeProfile,
)


MANUAL_ACCREDITATION_DATE_SOURCE_CODE = "manual-accreditation-dates-2025-2026"
DERIVED_ACCREDITATION_DATE_SOURCE_CODE = "derived-accreditation-dates-activity-2025-2026"


@dataclass(frozen=True)
class AccreditationDateEntry:
    judge_name: str
    expected_level: int
    achieved_on: date
    exclude_post_accreditation_debates: int = 0
    note: str = ""
    source_code: str = MANUAL_ACCREDITATION_DATE_SOURCE_CODE
    activity_tournament_pk: int | None = None


@dataclass
class AccreditationDateImportPlan:
    entry: AccreditationDateEntry
    judge: JudgeProfile
    activity_tournament: object
    debates_since_previous_level: int
    shadow_debates_since_previous_level: int
    cumulative_debates: int


@dataclass
class AccreditationDateImportSummary:
    commit: bool
    plans: list[AccreditationDateImportPlan] = field(default_factory=list)
    created_count: int = 0
    already_present: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)


ACCREDITATION_DATE_BATCH_2025_2026 = (
    AccreditationDateEntry("Igor Sabol", 2, date(2026, 2, 10)),
    AccreditationDateEntry("Matej Zajac", 1, date(2026, 2, 10)),
    AccreditationDateEntry("Samuel Torhány", 1, date(2026, 2, 10)),
    AccreditationDateEntry("Daniela Swales", 1, date(2025, 11, 17)),
    AccreditationDateEntry("Simona Krajčovicová", 1, date(2025, 11, 17)),
    AccreditationDateEntry("Martin Drdák", 1, date(2026, 1, 14)),
    AccreditationDateEntry("Petra Bujňáková", 1, date(2026, 1, 3)),
    AccreditationDateEntry("Olívia Lacková", 1, date(2026, 1, 3)),
    AccreditationDateEntry("Katarína Kšenzakovičová", 2, date(2025, 11, 29)),
    AccreditationDateEntry("Matúš Savka", 2, date(2025, 12, 12)),
    AccreditationDateEntry("Zina Marunová", 1, date(2026, 3, 9)),
    AccreditationDateEntry("Rebeka Kampošová", 2, date(2026, 5, 5)),
    AccreditationDateEntry(
        "Laura Hašanová",
        3,
        date(2026, 5, 3),
        exclude_post_accreditation_debates=4,
        note=(
            "Na FSDL26 mala pred zvýšením iba prvé kolo s 2. stupňom; "
            "ďalšie štyri FSDL debaty boli už po získaní 3. stupňa."
        ),
    ),
    AccreditationDateEntry(
        "Jakub Sebastian Barjak",
        2,
        date(2026, 5, 3),
        exclude_post_accreditation_debates=1,
        note=(
            "Na FSDL26 bolo posledné kolo už po získaní 2. stupňa; "
            "z FSDL debát sa do progresu pred zvýšením rátajú prvé tri."
        ),
    ),
    AccreditationDateEntry(
        "Martin Klimek",
        1,
        date(2026, 3, 29),
        note="Doplnený iba dátum míľnika; existujúce activity kolá sa nemenia.",
    ),
    AccreditationDateEntry("Žofia Kováčová", 2, date(2025, 11, 23)),
    AccreditationDateEntry("Martin Ponížil", 2, date(2025, 5, 13)),
    AccreditationDateEntry("Filip Chobor", 3, date(2025, 5, 13)),
    AccreditationDateEntry("Jakub Andrej Filčák", 3, date(2025, 5, 13)),
    AccreditationDateEntry("Júlia Savková", 2, date(2026, 3, 23)),
    AccreditationDateEntry("Jan Jaroslav Pozdník", 1, date(2025, 11, 23)),
    AccreditationDateEntry("Helena Slivenská", 1, date(2026, 4, 25)),
    AccreditationDateEntry("Lujza Michaláková", 1, date(2025, 11, 7)),
    AccreditationDateEntry("Alžbeta Nagyová", 1, date(2025, 11, 7)),
    AccreditationDateEntry("Julianna Salonnová", 1, date(2025, 11, 7)),
    AccreditationDateEntry("Lucia Šebová", 1, date(2025, 11, 7)),
    AccreditationDateEntry("Valentína Výrostková", 1, date(2025, 11, 7)),
    AccreditationDateEntry("Nina Holeštiaková", 1, date(2026, 1, 30)),
    AccreditationDateEntry("Samuel Lobodáš", 2, date(2025, 12, 2)),
    AccreditationDateEntry("Karolína Vidrová", 1, date(2026, 2, 21)),
    AccreditationDateEntry("Renáta Kotůlková", 2, date(2026, 2, 22)),
    AccreditationDateEntry("Tamara Rajnohová", 1, date(2026, 4, 17)),
    AccreditationDateEntry("Matěj Kopinec", 1, date(2026, 4, 14)),
    AccreditationDateEntry("Perla Liana Adameková", 1, date(2026, 3, 22)),
)

EXPLICIT_ACCREDITATION_DATE_BATCH_2025_2026 = (
    AccreditationDateEntry(
        "Barbora Horehájová",
        3,
        date(2025, 5, 13),
        note="Chýbajúci 3. stupeň doplnený z dodaného historického dátumu.",
    ),
)

DERIVED_FIRST_LEVEL_NAMES_2025_2026 = (
    "Barbora Mekyňová",
    "Dominika Vilkovičová",
    "Jakub Šatný",
    "Jozef Domonkoš",
    "Lukáš Lyčka",
    "Lukáš Sabol",
    "Noel Kuba",
    "Oliver Kohuth",
    "Petra Porubčanová",
    "Radka Pavelková",
    "Rebeka Offerman",
    "Sabína Telepčáková",
    "Samuel Godál",
    "Sebastián Muráň",
    "Šimon Choma",
    "Tatiana Bianka Lörinčíková",
    "Tereza Balogová",
    "Viktor Veselý",
)

DERIVED_SECOND_LEVEL_NAMES_2025_2026 = (
    "Miro Gyenes",
    "Rebecca Miková",
)


def accreditation_date_entries_2025_2026():
    derived_entries, skipped = derived_accreditation_date_entries()
    return (
        ACCREDITATION_DATE_BATCH_2025_2026
        + EXPLICIT_ACCREDITATION_DATE_BATCH_2025_2026
        + derived_entries,
        skipped,
    )


def derived_accreditation_date_entries(
    *,
    first_level_names=DERIVED_FIRST_LEVEL_NAMES_2025_2026,
    second_level_names=DERIVED_SECOND_LEVEL_NAMES_2025_2026,
):
    entries = []
    skipped = []
    for judge_name in first_level_names:
        entry, skip_reason = _derive_first_level_entry(judge_name)
        if entry:
            entries.append(entry)
        else:
            skipped.append(skip_reason)
    for judge_name in second_level_names:
        entry, skip_reason = _derive_second_level_entry(judge_name)
        if entry:
            entries.append(entry)
        else:
            skipped.append(skip_reason)
    return tuple(entries), skipped


def _derive_first_level_entry(judge_name):
    judge, skip_reason = _judge_for_derived_level(judge_name, 1)
    if judge is None:
        return None, skip_reason
    tournament = _latest_shadow_tournament(judge)
    if tournament is None:
        return None, f"{judge_name}: bez shadow turnaja pre odvodenie 1. stupňa."
    return (
        _derived_entry(
            judge,
            1,
            tournament,
            "1. stupeň odvodený deň po poslednom shadow turnaji.",
        ),
        None,
    )


def _derive_second_level_entry(judge_name):
    judge, skip_reason = _judge_for_derived_level(judge_name, 2)
    if judge is None:
        return None, skip_reason
    round_record = (
        JudgeActivityRoundRecord.objects.filter(
            judge_profile=judge,
            observed_level=1,
        )
        .select_related("activity_tournament")
        .order_by(
            "-activity_tournament__frozen_at",
            "-activity_tournament__created_at",
            "-round_number",
            "-pk",
        )
        .first()
    )
    if round_record is None:
        return None, f"{judge_name}: bez round-level 1. stupňa pre odvodenie 2. stupňa."
    return (
        _derived_entry(
            judge,
            2,
            round_record.activity_tournament,
            "2. stupeň odvodený deň po poslednom turnaji s round-level 1. stupňom.",
        ),
        None,
    )


def _judge_for_derived_level(judge_name, level):
    matches = list(JudgeProfile.objects.filter(name=judge_name)[:2])
    if len(matches) != 1:
        return None, f"{judge_name}: odvodenie preskočené, profilov nájdených {len(matches)}."
    judge = matches[0]
    requested_level_exists = JudgeAccreditationMilestone.objects.filter(
        judge_profile=judge,
        level=level,
    ).exists()
    if not requested_level_exists and _missing_historical_levels(judge) != [level]:
        return (
            None,
            f"{judge_name}: odvodenie {level}. stupňa preskočené, "
            "chýba viac alebo iný historický stupeň.",
        )
    return judge, None


def _missing_historical_levels(judge):
    imported_levels = set(
        JudgeAccreditationMilestone.objects.filter(judge_profile=judge).values_list(
            "level", flat=True
        )
    )
    return [
        level
        for level in range(1, judge.accreditation_level + 1)
        if level not in imported_levels
    ]


def _latest_shadow_tournament(judge):
    stat = (
        JudgeActivityStat.objects.filter(judge_profile=judge, trainee_count__gt=0)
        .select_related("activity_tournament")
        .order_by(
            "-activity_tournament__frozen_at",
            "-activity_tournament__created_at",
            "-pk",
        )
        .first()
    )
    if stat:
        return stat.activity_tournament

    round_record = (
        JudgeActivityRoundRecord.objects.filter(
            judge_profile=judge,
            observed_level=0,
        )
        .select_related("activity_tournament")
        .order_by(
            "-activity_tournament__frozen_at",
            "-activity_tournament__created_at",
            "-round_number",
            "-pk",
        )
        .first()
    )
    return round_record.activity_tournament if round_record else None


def _derived_entry(judge, level, tournament, note):
    return AccreditationDateEntry(
        judge.name,
        level,
        _activity_tournament_date(tournament) + timedelta(days=1),
        note=note,
        source_code=DERIVED_ACCREDITATION_DATE_SOURCE_CODE,
        activity_tournament_pk=tournament.pk,
    )


def _activity_tournament_date(tournament):
    timestamp = tournament.frozen_at or tournament.created_at
    if timezone.is_aware(timestamp):
        return timezone.localdate(timestamp)
    return timestamp.date()


def import_accreditation_date_batch(entries, *, commit=False):
    summary = AccreditationDateImportSummary(commit=commit)
    for entry in entries:
        matches = list(JudgeProfile.objects.filter(name=entry.judge_name)[:2])
        if len(matches) != 1:
            summary.issues.append(
                f"{entry.judge_name}: očakávaný jeden profil, nájdených {len(matches)}."
            )
            continue
        judge = matches[0]
        if judge.accreditation_level != entry.expected_level:
            summary.issues.append(
                f"{entry.judge_name}: profil má {judge.accreditation_level}. stupeň, "
                f"dávka očakáva {entry.expected_level}. stupeň."
            )
            continue
        if JudgeAccreditationMilestone.objects.filter(
            judge_profile=judge,
            level=entry.expected_level,
        ).exists():
            summary.already_present.append(entry.judge_name)
            continue

        previous_milestone = _previous_milestone(judge, entry.expected_level)
        if entry.expected_level > 1 and previous_milestone is None:
            summary.issues.append(
                f"{entry.judge_name}: chýba predchádzajúci míľnik "
                f"{entry.expected_level - 1}. stupňa."
            )
            continue

        period_totals = activity_totals_for_judge_period(
            judge,
            entry.achieved_on,
            start_date=previous_milestone.achieved_on if previous_milestone else None,
        )
        cumulative_totals = activity_totals_for_judge_period(judge, entry.achieved_on)
        if entry.exclude_post_accreditation_debates > period_totals["total_count"]:
            summary.issues.append(
                f"{entry.judge_name}: manuálna korekcia {entry.exclude_post_accreditation_debates} "
                f"je väčšia než vypočítaný progres {period_totals['total_count']}."
            )
            continue

        summary.plans.append(
            AccreditationDateImportPlan(
                entry=entry,
                judge=judge,
                activity_tournament=_activity_tournament_for_entry(judge, entry),
                debates_since_previous_level=(
                    period_totals["total_count"]
                    - entry.exclude_post_accreditation_debates
                ),
                shadow_debates_since_previous_level=period_totals["trainee_count"],
                cumulative_debates=(
                    cumulative_totals["total_count"]
                    - entry.exclude_post_accreditation_debates
                ),
            )
        )

    if commit and not summary.issues:
        with transaction.atomic():
            for plan in summary.plans:
                JudgeAccreditationMilestone.objects.create(
                    judge_profile=plan.judge,
                    level=plan.entry.expected_level,
                    achieved_on=plan.entry.achieved_on,
                    activity_tournament=plan.activity_tournament,
                    source_system=JudgeAccreditationMilestone.SOURCE_REFEREE_OFFICIALS,
                    source_code=plan.entry.source_code,
                    debates_since_previous_level=plan.debates_since_previous_level,
                    shadow_debates_since_previous_level=(
                        plan.shadow_debates_since_previous_level
                    ),
                    cumulative_debates=plan.cumulative_debates,
                    note=_milestone_note(plan.entry),
                )
                summary.created_count += 1
    return summary


def _previous_milestone(judge, level):
    if level <= 1:
        return None
    return (
        JudgeAccreditationMilestone.objects.filter(judge_profile=judge, level=level - 1)
        .order_by("achieved_on", "created_at")
        .first()
    )


def _latest_activity_tournament(judge, achieved_on):
    stats = filter_activity_stats_by_date(
        JudgeActivityStat.objects.filter(judge_profile=judge).select_related(
            "activity_tournament"
        ),
        end_date=achieved_on,
    )
    stat = stats.order_by(
        "-activity_tournament__frozen_at",
        "-activity_tournament__created_at",
    ).first()
    return stat.activity_tournament if stat else None


def _activity_tournament_for_entry(judge, entry):
    if entry.activity_tournament_pk:
        return JudgeActivityTournament.objects.filter(pk=entry.activity_tournament_pk).first()
    return _latest_activity_tournament(judge, entry.achieved_on)


def _milestone_note(entry):
    if entry.source_code == DERIVED_ACCREDITATION_DATE_SOURCE_CODE:
        note = "Dátum odvodený z historických activity dát."
    else:
        note = (
            "Dátum doplnený z manuálneho zoznamu akreditačných dátumov "
            "pre sezónu 2025/2026."
        )
    return f"{note} {entry.note}".strip()
