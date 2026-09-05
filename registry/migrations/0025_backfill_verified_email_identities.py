from django.db import migrations


def backfill_verified_email_identities(apps, schema_editor):
    """Doplní overený prihlasovací email účtom, ktoré vznikli pred migráciou 0022.

    Bez tohto záznamu im nefunguje prihlásenie emailom ani reset hesla, lebo
    VerifiedEmailPasswordResetForm.get_users() hľadá výlučne vo VerifiedEmailIdentity.
    """
    user_model = apps.get_model("auth", "User")
    identity_model = apps.get_model("registry", "VerifiedEmailIdentity")

    taken = set(identity_model.objects.values_list("normalized_email", flat=True))
    for user in user_model.objects.filter(
        is_active=True, verified_email_identity__isnull=True
    ).order_by("pk"):
        email = (user.email or "").strip()
        if not email:
            continue
        normalized = email.casefold()
        if normalized in taken:
            continue
        identity_model.objects.create(
            user=user,
            email=email,
            normalized_email=normalized,
        )
        taken.add(normalized)


class Migration(migrations.Migration):

    dependencies = [
        ("registry", "0024_activity_leagues_and_regions"),
    ]

    operations = [
        migrations.RunPython(
            backfill_verified_email_identities,
            migrations.RunPython.noop,
        ),
    ]
