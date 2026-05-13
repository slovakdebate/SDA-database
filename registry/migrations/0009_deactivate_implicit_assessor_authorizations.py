from django.db import migrations, models


def deactivate_implicit_authorizations(apps, schema_editor):
    AssessorAuthorization = apps.get_model("registry", "AssessorAuthorization")
    AssessorAuthorization.objects.filter(active=True).filter(
        models.Q(judge_profile__accreditation_level=2, target_level=1)
        | models.Q(judge_profile__accreditation_level=3, target_level__in=[1, 2, 3])
    ).update(active=False)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("registry", "0008_accreditationproposal"),
    ]

    operations = [
        migrations.RunPython(deactivate_implicit_authorizations, noop_reverse),
    ]
