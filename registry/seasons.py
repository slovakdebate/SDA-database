"""Canonical season arithmetic.

A season is a league-independent calendar window: it runs from 1 September to
31 August and is named after the two calendar years it spans. That rule used to
be spelled out separately in every importer; accreditations are anchored to the
date they were achieved, so the mapping from a date to a season has to be shared
by every writer and reader.
"""

import re
from datetime import date, timedelta


SEASON_START_MONTH = 9
SEASON_START_DAY = 1

SEASON_NAME_PATTERN = re.compile(r"\s*(\d{4})\s*/\s*(\d{4})\s*")


def season_name_for_date(value):
    """Return the season name ("2025/2026") that contains ``value``."""
    if value.month >= SEASON_START_MONTH:
        return f"{value.year}/{value.year + 1}"
    return f"{value.year - 1}/{value.year}"


def season_start_year(name):
    """Return the first calendar year of ``name`` or ``None`` when unparseable."""
    match = SEASON_NAME_PATTERN.fullmatch(name or "")
    if not match:
        return None
    start_year = int(match.group(1))
    if int(match.group(2)) != start_year + 1:
        return None
    return start_year


def season_bounds(name):
    """Return ``(starts_on, ends_on)`` for a season name, or ``None``."""
    start_year = season_start_year(name)
    if start_year is None:
        return None
    return (
        date(start_year, SEASON_START_MONTH, SEASON_START_DAY),
        date(start_year + 1, SEASON_START_MONTH, SEASON_START_DAY) - timedelta(days=1),
    )


def season_slug_for_name(name):
    """Return the canonical slug for a season name ("2025/2026" → "2025-2026")."""
    start_year = season_start_year(name)
    if start_year is None:
        return ""
    return f"{start_year}-{start_year + 1}"


def normalize_season_name(name):
    """Return the canonical spelling of a season name, or "" when unparseable."""
    start_year = season_start_year(name)
    if start_year is None:
        return ""
    return f"{start_year}/{start_year + 1}"
