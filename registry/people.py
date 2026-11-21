"""People: one Person per human, whatever roles they have.

While the judges part of the app still edits identity on JudgeProfile, every
judge profile save mirrors name, emails and external ID onto its Person
(``sync_person_from_judge``). People who only debate are created by the
results import (``resolve_person``) and exist only as a Person.
"""

from django.db import transaction

from .models import JudgeProfile, Person, PersonEmail, PersonIdentifier
from .normalize import normalize_email, normalize_person_name


def _judge_emails(judge):
    seen = set()
    for email in [judge.primary_email, *(judge.additional_emails or [])]:
        key = normalize_email(email)
        if key and key not in seen:
            seen.add(key)
            yield email.strip()


def sync_person_from_judge(judge):
    """Create or update the Person mirroring this judge profile's identity."""
    with transaction.atomic():
        person = judge.person
        if person is None:
            person = Person.objects.filter(public_id=judge.public_id).first()
            if person is None:
                person = Person(public_id=judge.public_id)
        person.name = judge.name
        person.primary_email = judge.primary_email or ""
        person.save()
        if judge.person_id != person.pk:
            judge.person = person
            JudgeProfile.objects.filter(pk=judge.pk).update(person=person)

        # Emails that come from the judge profile follow it exactly; emails
        # learned elsewhere (API, registration, manual) are left alone.
        wanted = {normalize_email(email): email for email in _judge_emails(judge)}
        existing = {row.normalized_email: row for row in person.emails.all()}
        for key, email in wanted.items():
            if key not in existing:
                PersonEmail.objects.create(
                    person=person, email=email, origin=PersonEmail.ORIGIN_JUDGE_PROFILE
                )
        person.emails.filter(origin=PersonEmail.ORIGIN_JUDGE_PROFILE).exclude(
            normalized_email__in=list(wanted)
        ).delete()

        identifiers = person.identifiers.filter(kind=PersonIdentifier.KIND_JUDGE_EXTERNAL_ID)
        if judge.external_id:
            identifiers.exclude(value=judge.external_id).delete()
            other = PersonIdentifier.objects.filter(
                source_system="", kind=PersonIdentifier.KIND_JUDGE_EXTERNAL_ID,
                value=judge.external_id,
            ).exclude(person=person)
            other.delete()  # the external ID moved to this judge (e.g. after a merge)
            PersonIdentifier.objects.get_or_create(
                person=person,
                source_system="",
                kind=PersonIdentifier.KIND_JUDGE_EXTERNAL_ID,
                value=judge.external_id,
            )
        else:
            identifiers.delete()
    return person


def person_for_user(user):
    """The Person an account belongs to: a debater's claim or a judge's profile."""
    if not user or not user.is_authenticated:
        return None
    claim = getattr(user, "person_claim", None)
    if claim is not None:
        return claim.person
    judge_claim = getattr(user, "judge_profile_claim", None)
    if judge_claim is not None:
        return judge_claim.judge_profile.person
    return None


def merge_persons(source, target):
    """Fold ``source`` into ``target``: emails and identifiers move over."""
    if source is None or target is None or source.pk == target.pk:
        return target
    with transaction.atomic():
        target_emails = set(target.emails.values_list("normalized_email", flat=True))
        for row in list(source.emails.all()):
            if row.normalized_email in target_emails:
                row.delete()
            else:
                row.person = target
                row.save(update_fields=["person", "updated_at"])
        source.identifiers.update(person=target)
        if source.hide_name_publicly and not target.hide_name_publicly:
            target.hide_name_publicly = True
            target.save(update_fields=["hide_name_publicly", "updated_at"])
        source.merged_into = target
        source.save(update_fields=["merged_into", "updated_at"])
    return target


def resolve_merged_person(person):
    seen = set()
    while person is not None and person.merged_into_id and person.pk not in seen:
        seen.add(person.pk)
        person = person.merged_into
    return person


def find_person_by_identifier(source_system, kind, value):
    row = (
        PersonIdentifier.objects.select_related("person")
        .filter(source_system=source_system, kind=kind, value=str(value))
        .first()
    )
    return resolve_merged_person(row.person) if row else None


def find_person_by_email(email):
    """The single person using this email, or None when unknown or shared."""
    key = normalize_email(email)
    if not key:
        return None
    person_ids = set(
        PersonEmail.objects.filter(
            normalized_email=key, person__merged_into__isnull=True
        ).values_list("person_id", flat=True)
    )
    if len(person_ids) != 1:
        return None
    return Person.objects.get(pk=person_ids.pop())


def find_person_by_name(name):
    """The single not-merged person with this accent-insensitive name."""
    normalized = normalize_person_name(name)
    if not normalized:
        return None
    matches = list(
        Person.objects.filter(normalized_name=normalized, merged_into__isnull=True)[:2]
    )
    return matches[0] if len(matches) == 1 else None


def resolve_person(*, source_system, kind, source_id, name, email=""):
    """Find or create the Person behind a participant of an imported tournament.

    Order: a known source ID (keeps re-exports and manual corrections stable),
    then a unique email, then a unique name, else a new Person. The source ID
    is recorded on the result so the next import finds the same person.
    """
    person = None
    if source_id not in (None, ""):
        person = find_person_by_identifier(source_system, kind, source_id)
    if person is None and email:
        person = find_person_by_email(email)
    if person is None and name:
        person = find_person_by_name(name)
    if person is None:
        person = Person.objects.create(name=name or email or "Neznáma osoba", primary_email=email or "")
    if email and not person.emails.filter(normalized_email=normalize_email(email)).exists():
        PersonEmail.objects.create(person=person, email=email, origin=PersonEmail.ORIGIN_API)
    if source_id not in (None, ""):
        PersonIdentifier.objects.update_or_create(
            source_system=source_system,
            kind=kind,
            value=str(source_id),
            defaults={"person": person},
        )
    return person


def resolve_people_bulk(*, source_system, kind, rows):
    """``resolve_person`` for many participants at once, with a handful of queries.

    ``rows`` is a list of ``(source_id, name, email)``. Returns
    ``{source_id: Person}``. The rules are the same as ``resolve_person``, applied
    in order: a known source ID, then a unique email, then a unique
    accent-insensitive name, else a new Person; people created earlier in the
    same batch count as known (so a repeated name or email maps to one person).
    """
    rows = [(str(sid), name or "", email or "") for sid, name, email in rows]
    if not rows:
        return {}

    by_identifier = {
        row.value: row
        for row in PersonIdentifier.objects.select_related("person").filter(
            source_system=source_system, kind=kind, value__in=[sid for sid, _n, _e in rows]
        )
    }
    email_keys = {normalize_email(email) for _sid, _name, email in rows if email}
    email_keys.discard("")
    people_by_email = {}
    for key, person_id in PersonEmail.objects.filter(
        normalized_email__in=email_keys, person__merged_into__isnull=True
    ).values_list("normalized_email", "person_id"):
        people_by_email.setdefault(key, set()).add(person_id)
    name_keys = {normalize_person_name(name) for _sid, name, _email in rows if name}
    name_keys.discard("")
    people_by_name = {}
    for person in Person.objects.filter(normalized_name__in=name_keys, merged_into__isnull=True):
        people_by_name.setdefault(person.normalized_name, []).append(person)
    loaded = {person.pk: person for people in people_by_name.values() for person in people}
    missing = {pid for ids in people_by_email.values() for pid in ids} - set(loaded)
    loaded.update({person.pk: person for person in Person.objects.filter(pk__in=missing)})

    resolved, new_people = {}, []
    for sid, name, email in rows:
        email_key = normalize_email(email) if email else ""
        name_key = normalize_person_name(name) if name else ""
        person = None
        identifier = by_identifier.get(sid)
        if identifier is not None:
            person = resolve_merged_person(identifier.person)
        if person is None and email_key:
            ids = people_by_email.get(email_key, set())
            if len(ids) == 1:
                person = loaded.get(next(iter(ids)))
        if person is None and name_key:
            matches = people_by_name.get(name_key, [])
            if len(matches) == 1:
                person = matches[0]
        if person is None:
            person = Person(name=name or email or "Neznáma osoba", primary_email=email)
            person.normalized_name = normalize_person_name(person.name)
            new_people.append(person)
            if name_key:
                people_by_name.setdefault(name_key, []).append(person)
            if email_key:
                people_by_email.setdefault(email_key, set()).add(id(person))
                loaded[id(person)] = person
        resolved[sid] = person

    # bulk_create sets primary keys on PostgreSQL and SQLite.
    Person.objects.bulk_create(new_people)

    known_emails = set(
        PersonEmail.objects.filter(
            person__in=[p for p in resolved.values() if p.pk], normalized_email__in=email_keys
        ).values_list("person_id", "normalized_email")
    )
    new_emails, seen = [], set()
    for sid, _name, email in rows:
        if not email:
            continue
        person = resolved[sid]
        key = (person.pk, normalize_email(email))
        if key in known_emails or key in seen:
            continue
        seen.add(key)
        row = PersonEmail(person=person, email=email, origin=PersonEmail.ORIGIN_API)
        row.normalized_email = key[1]
        new_emails.append(row)
    PersonEmail.objects.bulk_create(new_emails)

    new_identifiers, moved = [], []
    for sid, _name, _email in rows:
        person = resolved[sid]
        identifier = by_identifier.get(sid)
        if identifier is None:
            new_identifiers.append(
                PersonIdentifier(source_system=source_system, kind=kind, value=sid, person=person)
            )
            by_identifier[sid] = new_identifiers[-1]
        elif identifier.person_id != person.pk:
            identifier.person = person
            moved.append(identifier)
    PersonIdentifier.objects.bulk_create(new_identifiers)
    if moved:
        PersonIdentifier.objects.bulk_update(moved, ["person"])
    return resolved
