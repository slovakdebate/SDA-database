"""Pieces the committee's judge page and Môj profil share."""

import math
from datetime import timedelta

from django.utils.translation import gettext as _

from .domain import accreditation_policy as policy
from .services import feedback_counting_status

# Judges see a target of 4 positive posudky, a margin over CAN_RECOMMEND's 3
# (owner, 2026-12-21). The rules themselves stay in accreditation_policy.
JUDGE_POSITIVE_TARGET = 4

EXPIRY_SOON_DAYS = 30


def accreditation_percent(ratio):
    # Floor, so 59.5 % never shows as "60 %" beside an unmet 60 % row; the epsilon undoes float noise (0.58 * 100).
    return f"{math.floor(ratio * 100 + 1e-9)} %"


def accreditation_checklist(judge, summary, *, positive_target=policy.CAN_RECOMMEND.positive_count):
    """The three conditions for the next stupeň, or None at the top stupeň."""
    next_level = judge.next_accreditation_level
    if next_level is None:
        return None
    rule = policy.CAN_RECOMMEND
    positive, assessors, ratio = summary["positive_count"], summary["assessor_count"], summary["ratio"]
    rows = [
        {"key": "positive", "label": _("Platné pozitívne posudky"), "value": str(positive),
         "needed": str(positive_target), "met": positive >= positive_target},
        {"key": "assessors", "label": _("Rôzni hodnotitelia"), "value": str(assessors),
         "needed": str(rule.assessor_count), "met": assessors >= rule.assessor_count},
        {"key": "ratio", "label": _("Podiel pozitívnych"), "value": accreditation_percent(ratio),
         "needed": accreditation_percent(rule.ratio), "met": ratio >= rule.ratio},
    ]
    return {
        "next_level": next_level,
        "rows": rows,
        "met_count": sum(row["met"] for row in rows),
        "total": len(rows),
    }


def judge_since_season(judge):
    """The first season the judge has activity in ("Rozhodca od"), or ""."""
    return (
        judge.activity_stats.exclude(activity_tournament__tournament__season="")
        .order_by("activity_tournament__tournament__season")
        .values_list("activity_tournament__tournament__season", flat=True)
        .first()
        or ""
    )


def mark_validity(rows, now):
    """Mark each Feedback's validity for record_list.html. Never reads answers,
    so rows built without them (what a judge sees about themselves) stay comment-free.
    Callers must select_related('assessment_cycle')."""
    soon = now + timedelta(days=EXPIRY_SOON_DAYS)
    for feedback in rows:
        feedback.counts_now, feedback.counting_status_label = feedback_counting_status(feedback, now)
        expires = feedback.assessment_expires_at
        feedback.is_expired = bool(expires and expires <= now)
        feedback.is_archived = bool(feedback.assessment_cycle_id and feedback.assessment_cycle.ended_at)
        feedback.is_past = feedback.is_expired or feedback.is_archived
        feedback.expires_soon = bool(expires and not feedback.is_past and expires <= soon)
    return rows
