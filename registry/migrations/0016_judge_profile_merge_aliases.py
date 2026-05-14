from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("registry", "0015_judgeactivitytournament_season"),
    ]

    operations = [
        migrations.CreateModel(
            name="JudgeProfileMergeIgnore",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("pair_key", models.CharField(max_length=80, unique=True)),
                ("profile_a_public_id", models.UUIDField()),
                ("profile_b_public_id", models.UUIDField()),
                ("profile_a_name", models.CharField(max_length=255)),
                ("profile_b_name", models.CharField(max_length=255)),
                ("note", models.TextField(blank=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="judge_profile_merge_ignores_created", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["profile_a_name", "profile_b_name"],
            },
        ),
        migrations.CreateModel(
            name="JudgeProfileMergeAlias",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("source_public_id", models.UUIDField(unique=True)),
                ("source_name", models.CharField(max_length=255)),
                ("source_primary_email", models.EmailField(blank=True, max_length=254)),
                ("source_additional_emails", models.JSONField(blank=True, default=list)),
                ("source_email_keys", models.JSONField(blank=True, default=list)),
                ("source_external_id", models.CharField(blank=True, db_index=True, max_length=128)),
                ("reason", models.TextField(blank=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="judge_profile_merge_aliases_created", to=settings.AUTH_USER_MODEL)),
                ("target_profile", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="merge_aliases", to="registry.judgeprofile")),
            ],
            options={
                "ordering": ["source_name", "source_primary_email"],
            },
        ),
        migrations.AddIndex(
            model_name="judgeprofilemergealias",
            index=models.Index(fields=["source_primary_email"], name="registry_ju_source__38ca25_idx"),
        ),
        migrations.AddIndex(
            model_name="judgeprofilemergealias",
            index=models.Index(fields=["target_profile", "source_name"], name="registry_ju_target__cc8173_idx"),
        ),
    ]
