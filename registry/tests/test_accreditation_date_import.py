from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from registry.accreditation_date_import import (
    AccreditationDateEntry,
    EXPLICIT_ACCREDITATION_DATE_BATCH_2025_2026,
    derived_accreditation_date_entries,
    import_accreditation_date_batch,
)
from registry.models import (
    JudgeAccreditationMilestone,
    JudgeActivityRoundRecord,
    JudgeActivityStat,
    JudgeActivityTournament,
    JudgeProfile,
    Tournament,
)


class AccreditationDateImportTests(TestCase):
    def activity_tournament(self, identifier, *, days_ago, is_fsdl=False):
        return JudgeActivityTournament.objects.create(
            source_system="test",
            source_season_id=f"season-{identifier}",
            source_break_tournament_id=f"break-{identifier}",
            source_tournament_id=identifier,
            season_slug=f"season-{identifier}",
            season_name="Test season",
            tournament_slug=f"tournament-{identifier}",
            tournament_name=f"Tournament {identifier}",
            tournament_short_name=f"T{identifier}",
            tournament=Tournament.objects.create(
                source_system="test",
                tabbycat_id=identifier,
                slug=f"tournament-{identifier}",
                name=f"Tournament {identifier}",
                season="2025/2026",
                is_fsdl=is_fsdl,
            ),
            frozen_at=timezone.now() - timedelta(days=days_ago),
        )

    def test_dry_run_plans_and_commit_creates_manual_count_adjusted_milestone(self):
        judge = JudgeProfile.objects.create(name="Manual Import", accreditation_level=2)
        JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=1,
            achieved_on=timezone.localdate() - timedelta(days=30),
            debates_since_previous_level=3,
            cumulative_debates=3,
        )
        league = self.activity_tournament(1, days_ago=10)
        fsdl = self.activity_tournament(2, days_ago=1, is_fsdl=True)
        JudgeActivityStat.objects.create(
            activity_tournament=league,
            judge_profile=judge,
            unknown_count=5,
            total_count=5,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=fsdl,
            judge_profile=judge,
            fsdl_count=4,
        )
        entry = AccreditationDateEntry(
            "Manual Import",
            2,
            timezone.localdate(),
            exclude_post_accreditation_debates=1,
            note="Posledné kolo už bolo po zvýšení.",
        )

        summary = import_accreditation_date_batch([entry])

        self.assertEqual(len(summary.plans), 1)
        self.assertEqual(summary.plans[0].debates_since_previous_level, 8)
        self.assertEqual(summary.plans[0].cumulative_debates, 8)
        self.assertEqual(summary.plans[0].activity_tournament, fsdl)
        self.assertFalse(
            JudgeAccreditationMilestone.objects.filter(
                judge_profile=judge,
                level=2,
            ).exists()
        )

        summary = import_accreditation_date_batch([entry], commit=True)

        self.assertEqual(summary.created_count, 1)
        milestone = JudgeAccreditationMilestone.objects.get(judge_profile=judge, level=2)
        self.assertEqual(milestone.debates_since_previous_level, 8)
        self.assertEqual(milestone.cumulative_debates, 8)
        self.assertEqual(milestone.activity_tournament, fsdl)
        self.assertIn("Posledné kolo už bolo po zvýšení.", milestone.note)

        replay = import_accreditation_date_batch([entry], commit=True)
        self.assertEqual(replay.created_count, 0)
        self.assertEqual(replay.already_present, ["Manual Import"])

    def test_higher_level_without_previous_milestone_is_reported(self):
        JudgeProfile.objects.create(name="Missing Previous", accreditation_level=2)

        summary = import_accreditation_date_batch(
            [AccreditationDateEntry("Missing Previous", 2, timezone.localdate())],
            commit=True,
        )

        self.assertEqual(summary.created_count, 0)
        self.assertEqual(len(summary.issues), 1)
        self.assertIn("chýba predchádzajúci míľnik", summary.issues[0])
        self.assertFalse(JudgeAccreditationMilestone.objects.exists())

    def test_first_level_entry_is_derived_day_after_latest_shadow_tournament(self):
        judge = JudgeProfile.objects.create(name="Derived Shadow", accreditation_level=1)
        old_shadow = self.activity_tournament(3, days_ago=20)
        latest_shadow = self.activity_tournament(4, days_ago=4)
        JudgeActivityStat.objects.create(
            activity_tournament=old_shadow,
            judge_profile=judge,
            trainee_count=2,
        )
        JudgeActivityStat.objects.create(
            activity_tournament=latest_shadow,
            judge_profile=judge,
            trainee_count=1,
        )

        entries, skipped = derived_accreditation_date_entries(
            first_level_names=("Derived Shadow",),
            second_level_names=(),
        )
        summary = import_accreditation_date_batch(entries, commit=True)

        self.assertEqual(skipped, [])
        self.assertEqual(summary.created_count, 1)
        milestone = JudgeAccreditationMilestone.objects.get(judge_profile=judge, level=1)
        self.assertEqual(
            milestone.achieved_on,
            timezone.localdate(latest_shadow.frozen_at) + timedelta(days=1),
        )
        self.assertEqual(milestone.activity_tournament, latest_shadow)
        self.assertIn("shadow turnaji", milestone.note)

    def test_first_level_derivation_skips_missing_shadow_and_multi_level_gap(self):
        no_shadow = JudgeProfile.objects.create(
            name="Derived Without Shadow",
            accreditation_level=1,
        )
        multi_gap = JudgeProfile.objects.create(
            name="Derived Multi Gap",
            accreditation_level=2,
        )
        shadow = self.activity_tournament(5, days_ago=8)
        JudgeActivityStat.objects.create(
            activity_tournament=shadow,
            judge_profile=multi_gap,
            trainee_count=1,
        )

        entries, skipped = derived_accreditation_date_entries(
            first_level_names=(no_shadow.name, multi_gap.name),
            second_level_names=(),
        )

        self.assertEqual(entries, ())
        self.assertEqual(len(skipped), 2)
        self.assertTrue(any("bez shadow turnaja" in reason for reason in skipped))
        self.assertTrue(any("chýba viac" in reason for reason in skipped))

    def test_second_level_entry_uses_latest_round_level_one_tournament(self):
        judge = JudgeProfile.objects.create(name="Derived Level Two", accreditation_level=2)
        JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=1,
            achieved_on=timezone.localdate() - timedelta(days=40),
        )
        tournament = self.activity_tournament(6, days_ago=3)
        JudgeActivityStat.objects.create(
            activity_tournament=tournament,
            judge_profile=judge,
            unknown_count=1,
            total_count=1,
        )
        JudgeActivityRoundRecord.objects.create(
            activity_tournament=tournament,
            judge_profile=judge,
            source_system="test",
            source_name=judge.name,
            round_number=1,
            raw_value=JudgeActivityRoundRecord.VALUE_LEVEL_ONE,
            observed_level=1,
            source_row=1,
            source_column=1,
            source_column_header="T6-1",
        )

        entries, skipped = derived_accreditation_date_entries(
            first_level_names=(),
            second_level_names=(judge.name,),
        )
        summary = import_accreditation_date_batch(entries, commit=True)

        self.assertEqual(skipped, [])
        self.assertEqual(summary.created_count, 1)
        milestone = JudgeAccreditationMilestone.objects.get(judge_profile=judge, level=2)
        self.assertEqual(
            milestone.achieved_on,
            timezone.localdate(tournament.frozen_at) + timedelta(days=1),
        )
        self.assertEqual(milestone.activity_tournament, tournament)
        self.assertIn("round-level 1. stupňom", milestone.note)

    def test_barbora_horehajova_explicit_third_level_date_is_imported(self):
        judge = JudgeProfile.objects.create(
            name="Barbora Horehájová",
            accreditation_level=3,
        )
        JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=1,
            achieved_on=timezone.localdate() - timedelta(days=60),
        )
        JudgeAccreditationMilestone.objects.create(
            judge_profile=judge,
            level=2,
            achieved_on=timezone.localdate() - timedelta(days=30),
        )

        summary = import_accreditation_date_batch(
            EXPLICIT_ACCREDITATION_DATE_BATCH_2025_2026,
            commit=True,
        )

        self.assertEqual(summary.created_count, 1)
        milestone = JudgeAccreditationMilestone.objects.get(judge_profile=judge, level=3)
        self.assertEqual(milestone.achieved_on.isoformat(), "2025-05-13")
        self.assertIn("dodaného historického dátumu", milestone.note)
