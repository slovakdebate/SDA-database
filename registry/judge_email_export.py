"""Profile selection and a single, validated snapshot for email exports."""

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from .services import normalize_email


PROFILE_STATUSES = {"active", "inactive", "all"}


def filter_judge_profiles(queryset, *, query="", active="active"):
    query = query.strip()
    if query:
        queryset = queryset.filter(
            Q(name__icontains=query)
            | Q(primary_email__icontains=query)
            | Q(external_id__icontains=query)
        )
    if active != "all":
        queryset = queryset.filter(active=active != "inactive")
    return queryset


def build_judge_email_export(queryset, *, active, query, include_additional):
    emails = []
    seen = set()
    issues = []
    profile_count = missing_count = invalid_count = duplicate_count = 0
    profiles = queryset.only(
        "pk", "public_id", "name", "primary_email", "additional_emails"
    ).order_by("name", "primary_email", "pk")

    for profile in profiles.iterator():
        profile_count += 1
        candidates = [profile.primary_email]
        if include_additional:
            candidates.extend(profile.additional_emails or [])
        invalid_emails = []
        profile_duplicates = 0
        has_valid_email = False
        for candidate in candidates:
            email = str(candidate or "").strip()
            if not email:
                continue
            try:
                validate_email(email)
                if "\r" in email or "\n" in email:
                    raise ValidationError("Invalid recipient")
            except ValidationError:
                invalid_emails.append(email)
                continue
            has_valid_email = True
            key = normalize_email(email)
            if key in seen:
                profile_duplicates += 1
                continue
            seen.add(key)
            emails.append(email)

        missing_email = not has_valid_email
        missing_count += int(missing_email)
        invalid_count += len(invalid_emails)
        duplicate_count += profile_duplicates
        if missing_email or invalid_emails or profile_duplicates:
            issues.append({
                "name": profile.name,
                "profile_url": reverse("judge_detail", args=[profile.public_id]),
                "missing_email": missing_email,
                "invalid_emails": invalid_emails,
                "duplicate_count": profile_duplicates,
            })

    status_slug = {"active": "aktivni", "inactive": "neaktivni", "all": "vsetci"}[active]
    return {
        "active": active,
        "query": query,
        "include_additional": include_additional,
        "emails": emails,
        "profile_count": profile_count,
        "email_count": len(emails),
        "missing_profile_count": missing_count,
        "invalid_email_count": invalid_count,
        "duplicate_email_count": duplicate_count,
        "issues": issues,
        "filename": f"sda-emaily-{status_slug}-{timezone.localdate().isoformat()}",
    }
