"""Create one Person per existing judge profile.

The Person reuses the judge's public_id so existing links stay valid.
Emails and the external ID are copied as they are; nothing on the judge
profile changes except the new link.
"""

import re
import unicodedata

from django.db import migrations


def normalize_person_name(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = re.sub(r"[^0-9A-Za-z]+", " ", text.casefold())
    return " ".join(text.split())


def normalize_email(value):
    return str(value or "").strip().casefold()


def backfill(apps, schema_editor):
    JudgeProfile = apps.get_model("registry", "JudgeProfile")
    Person = apps.get_model("registry", "Person")
    PersonEmail = apps.get_model("registry", "PersonEmail")
    PersonIdentifier = apps.get_model("registry", "PersonIdentifier")

    for judge in JudgeProfile.objects.filter(person__isnull=True).iterator():
        person = Person.objects.create(
            public_id=judge.public_id,
            name=judge.name,
            normalized_name=normalize_person_name(judge.name),
            primary_email=judge.primary_email or "",
        )
        seen = set()
        for email in [judge.primary_email, *(judge.additional_emails or [])]:
            key = normalize_email(email)
            if key and key not in seen:
                seen.add(key)
                PersonEmail.objects.create(
                    person=person,
                    email=email.strip(),
                    normalized_email=key,
                    origin="judge_profile",
                )
        if judge.external_id:
            PersonIdentifier.objects.create(
                person=person,
                source_system="",
                kind="judge_external_id",
                value=judge.external_id,
            )
        JudgeProfile.objects.filter(pk=judge.pk).update(person=person)


def unlink(apps, schema_editor):
    JudgeProfile = apps.get_model("registry", "JudgeProfile")
    Person = apps.get_model("registry", "Person")
    JudgeProfile.objects.update(person=None)
    Person.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ("registry", "0028_person"),
    ]

    operations = [
        migrations.RunPython(backfill, unlink),
    ]
