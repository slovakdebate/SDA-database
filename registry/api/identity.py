"""Resolve the judge profile a Tabbycat payload refers to.

One policy for every ingest endpoint:

1. A merge alias (profile was merged away) wins.
2. A known external ID (``judge_profile_id``) wins next. An unknown external
   ID falls back to the email so a fresh duplicate is not created next to the
   profile that carries the accreditation.
3. Then the email (primary or additional).
4. Then, only for rows without any ID, a unique accent-insensitive name
   match (active profiles first).
5. Otherwise a new profile is created.

Imports enrich a profile (missing email, external ID) but never replace a
name the committee has curated; the name is only filled when the profile has
none or still carries a placeholder.
"""

from ..models import JudgeProfile, JudgeProfileMergeAlias
from ..services import (
    find_profiles_by_emails,
    normalize_email,
    normalize_person_name,
    resolve_merged_judge_profile,
)
from .payload import clean_string


PLACEHOLDER_NAMES = {"unknown judge", "unknown adjudicator"}


def find_judge_by_email(email):
    key = normalize_email(email)
    if not key:
        return None
    judge = JudgeProfile.objects.filter(primary_email__iexact=key).first()
    if judge:
        return judge
    for candidate in JudgeProfile.objects.exclude(additional_emails=[]).only(
        "id", "public_id", "active", "notes", "additional_emails"
    ):
        if key in {normalize_email(value) for value in candidate.additional_emails or []}:
            return candidate
    return None


def judge_for_emails(emails):
    """The one judge all these emails lead to, or None if there is none or more than one.

    Stricter than find_judge_by_email: the caller shows this person's data, so
    a shared email must match nobody.
    """
    found = [judge for judge, _ in find_profiles_by_emails(emails)]
    found += [find_merge_alias_target(email=email) for email in emails]
    judges = {judge.pk for judge in map(resolve_merged_judge_profile, found) if judge}
    return JudgeProfile.objects.get(pk=judges.pop()) if len(judges) == 1 else None


def find_unique_judge_by_normalized_name(name):
    """Unique profile with this name, preferring active profiles."""
    normalized = normalize_person_name(name)
    if not normalized:
        return None
    matches = [
        judge
        for judge in JudgeProfile.objects.only("id", "public_id", "name", "active", "notes")
        if normalize_person_name(judge.name) == normalized
    ]
    active = [judge for judge in matches if judge.active]
    if len(active) == 1:
        return active[0]
    if not active and len(matches) == 1:
        return matches[0]
    return None


def find_merge_alias_target(external_id=None, email=None, public_id=None):
    aliases = JudgeProfileMergeAlias.objects.select_related("target_profile")
    public_id_value = str(public_id or "").strip()
    external_id_value = str(external_id or "").strip()
    email_key = normalize_email(email)
    if public_id_value:
        alias = aliases.filter(source_public_id=public_id_value).first()
        if alias:
            return resolve_merged_judge_profile(alias.target_profile)
    if external_id_value:
        alias = aliases.filter(source_external_id__iexact=external_id_value).first()
        if alias:
            return resolve_merged_judge_profile(alias.target_profile)
    if email_key:
        alias = aliases.filter(source_primary_email__iexact=email_key).first()
        if alias:
            return resolve_merged_judge_profile(alias.target_profile)
        for alias in aliases.exclude(source_email_keys=[]):
            if email_key in {normalize_email(value) for value in alias.source_email_keys or []}:
                return resolve_merged_judge_profile(alias.target_profile)
    return None


def _is_placeholder_name(judge):
    name = (judge.name or "").strip()
    if not name:
        return True
    lowered = name.casefold()
    if lowered in PLACEHOLDER_NAMES:
        return True
    return lowered in {
        normalize_email(judge.primary_email),
        str(judge.external_id or "").casefold(),
    }


def resolve_judge(*, external_id=None, email="", name=""):
    """Find or create the profile for one person mentioned in a payload."""
    external_id = external_id or None
    display_name = name or email or external_id or "Unknown judge"

    judge = find_merge_alias_target(external_id=external_id, email=email)
    created = False
    if judge is None and external_id:
        judge = JudgeProfile.objects.filter(external_id=external_id).first()
    if judge is None and email:
        judge = find_judge_by_email(email)
    if judge is None and name and not external_id:
        # With an (unknown) external ID a same-named profile may be a
        # different person; only ID-less rows fall back to the name.
        judge = find_unique_judge_by_normalized_name(name)
    if judge is None:
        judge = JudgeProfile.objects.create(
            name=display_name,
            primary_email=email,
            external_id=external_id,
        )
        created = True

    judge = resolve_merged_judge_profile(judge)
    if created:
        return judge

    changed_fields = []
    if name and judge.name != name and _is_placeholder_name(judge):
        judge.name = name
        changed_fields.append("name")
    if email and not judge.primary_email:
        judge.primary_email = email
        changed_fields.append("primary_email")
    elif email and normalize_email(judge.primary_email) != normalize_email(email):
        additional = list(judge.additional_emails or [])
        if normalize_email(email) not in {normalize_email(value) for value in additional}:
            additional.append(email)
            judge.additional_emails = additional
            changed_fields.append("additional_emails")
    if external_id and not judge.external_id:
        # external_id is unique; never steal it from another profile.
        if not JudgeProfile.objects.filter(external_id=external_id).exclude(pk=judge.pk).exists():
            judge.external_id = external_id
            changed_fields.append("external_id")
    if changed_fields:
        changed_fields.append("updated_at")
        judge.save(update_fields=changed_fields)
    return judge


def _local_id_fallback(source_system, local_id):
    if local_id in ("", None) or not source_system:
        return None
    return f"{source_system}:adjudicator:{local_id}"


def resolve_target_judge(target, source_system):
    """The judge a feedback record is about (payload ``target``)."""
    external_id = clean_string(target.get("judge_profile_id"), "target.judge_profile_id", 128)
    email = clean_string(target.get("email"), "target.email", 254)
    name = clean_string(target.get("name"), "target.name", 255)
    if not external_id and not email:
        external_id = clean_string(
            _local_id_fallback(source_system, target.get("local_adjudicator_id")),
            "target.local_adjudicator_id",
            128,
        )
    return resolve_judge(external_id=external_id, email=email, name=name)


def resolve_source_judge(source, source_system, source_type):
    """The adjudicator who wrote an assessment (payload ``source``)."""
    from ..models import Feedback

    if source_type != Feedback.SOURCE_ADJUDICATOR:
        return None
    email = clean_string(source.get("email"), "source.email", 254)
    name = clean_string(source.get("display_name"), "source.display_name", 255) or clean_string(
        source.get("name"), "source.name", 255
    )
    external_id = clean_string(
        source.get("judge_profile_id"), "source.judge_profile_id", 128
    ) or clean_string(source.get("external_id"), "source.external_id", 128)
    if not external_id and not email:
        external_id = clean_string(
            _local_id_fallback(source_system, source.get("local_id")),
            "source.local_id",
            128,
        )
    if not any([external_id, email, name]):
        return None
    return resolve_judge(external_id=external_id, email=email, name=name)


def resolve_activity_judge(row, source_system):
    """The judge one row of an adjudicator activity snapshot refers to."""
    external_id = clean_string(row.get("judge_profile_id"), "adjudicators.judge_profile_id", 128)
    email = clean_string(row.get("email"), "adjudicators.email", 254)
    name = clean_string(row.get("name"), "adjudicators.name", 255)
    if not external_id and not email:
        external_id = clean_string(
            _local_id_fallback(source_system, row.get("local_adjudicator_id")),
            "adjudicators.local_adjudicator_id",
            128,
        )
    return resolve_judge(external_id=external_id, email=email, name=name)
