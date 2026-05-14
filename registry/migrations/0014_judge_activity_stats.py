from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("registry", "0013_backfill_ignored_assessment_activity"),
    ]

    operations = [
        migrations.CreateModel(
            name="JudgeActivityTournament",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("source_system", models.CharField(max_length=80)),
                ("source_season_id", models.CharField(max_length=128)),
                ("source_break_tournament_id", models.CharField(max_length=128)),
                ("source_tournament_id", models.BigIntegerField()),
                ("season_slug", models.SlugField(max_length=120)),
                ("season_name", models.CharField(max_length=120)),
                ("league", models.CharField(blank=True, max_length=40)),
                ("tournament_slug", models.SlugField(max_length=120)),
                ("tournament_name", models.CharField(max_length=255)),
                ("tournament_short_name", models.CharField(blank=True, max_length=80)),
                ("tournament_season", models.CharField(blank=True, max_length=40)),
                ("counts_for_break", models.BooleanField(default=True)),
                ("frozen_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "ordering": ["-frozen_at", "-updated_at"],
            },
        ),
        migrations.CreateModel(
            name="JudgeActivityImportEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("idempotency_key", models.CharField(max_length=255, unique=True)),
                ("source_system", models.CharField(blank=True, max_length=80)),
                ("source_activity_id", models.CharField(blank=True, max_length=255)),
                ("status", models.CharField(choices=[("received", "Prijaté"), ("imported", "Importované"), ("replayed", "Duplicitné"), ("failed", "Chyba")], default="received", max_length=20)),
                ("received_payload", models.JSONField(blank=True, default=dict)),
                ("payload_hash", models.CharField(blank=True, max_length=64)),
                ("error_message", models.TextField(blank=True)),
                ("activity_tournament", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="imports", to="registry.judgeactivitytournament")),
            ],
            options={
                "ordering": ["-updated_at"],
            },
        ),
        migrations.CreateModel(
            name="JudgeActivityStat",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("source_judge_profile_id", models.CharField(blank=True, max_length=128)),
                ("local_adjudicator_id", models.CharField(blank=True, max_length=128)),
                ("source_name", models.CharField(blank=True, max_length=255)),
                ("source_email", models.EmailField(blank=True, max_length=254)),
                ("chair_count", models.PositiveIntegerField(default=0)),
                ("panellist_count", models.PositiveIntegerField(default=0)),
                ("trainee_count", models.PositiveIntegerField(default=0)),
                ("total_count", models.PositiveIntegerField(default=0)),
                ("activity_tournament", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="stats", to="registry.judgeactivitytournament")),
                ("judge_profile", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="activity_stats", to="registry.judgeprofile")),
            ],
            options={
                "ordering": ["activity_tournament", "judge_profile__name"],
            },
        ),
        migrations.AddIndex(
            model_name="judgeactivitytournament",
            index=models.Index(fields=["source_system", "source_season_id"], name="registry_ju_source__14fd66_idx"),
        ),
        migrations.AddIndex(
            model_name="judgeactivitytournament",
            index=models.Index(fields=["season_slug", "tournament_slug"], name="registry_ju_season__30353f_idx"),
        ),
        migrations.AddConstraint(
            model_name="judgeactivitytournament",
            constraint=models.UniqueConstraint(fields=("source_system", "source_season_id", "source_break_tournament_id"), name="unique_activity_tournament_per_source"),
        ),
        migrations.AddIndex(
            model_name="judgeactivityimportevent",
            index=models.Index(fields=["status", "updated_at"], name="registry_ju_status_6aa0a2_idx"),
        ),
        migrations.AddIndex(
            model_name="judgeactivityimportevent",
            index=models.Index(fields=["source_system", "source_activity_id"], name="registry_ju_source__18baaf_idx"),
        ),
        migrations.AddIndex(
            model_name="judgeactivitystat",
            index=models.Index(fields=["judge_profile", "total_count"], name="registry_ju_judge_p_6e238b_idx"),
        ),
        migrations.AddConstraint(
            model_name="judgeactivitystat",
            constraint=models.UniqueConstraint(fields=("activity_tournament", "judge_profile"), name="unique_activity_stat_per_tournament_judge"),
        ),
    ]
