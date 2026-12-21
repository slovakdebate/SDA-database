"""What the committee's judges list knows about judges."""

from dataclasses import dataclass

from django.utils.translation import gettext, ngettext

from .domain import accreditation_policy as policy


@dataclass(frozen=True)
class AttentionState:
    key: str
    rank: int
    tone: str
    missing: int = 0
    target_level: int | None = None

    @property
    def label(self):
        n = self.target_level
        if self.key == "suspended":
            return gettext("Pozastavená")
        if self.key == "pending":
            return gettext("Čaká na rozhodnutie")
        if self.key == "review":
            return gettext("Kontrola otvorená")
        if self.key == "must":
            return gettext("Treba navrhnúť na %(n)s. stupeň") % {"n": n}
        if self.key == "can":
            return gettext("Spĺňa na %(n)s. stupeň") % {"n": n}
        if self.key == "missing":
            # Slovak's third form ("posudkov") comes with the translations.
            return ngettext(
                "Chýba %(n)s posudok", "Chýbajú %(n)s posudky", self.missing
            ) % {"n": self.missing}
        if self.key == "inactive":
            return gettext("Neaktívny")
        return ""


def attention_state(
    *, active, level, suspended, pending_proposal, open_review, positive, negative, assessors
):
    """The one "Na riešenie" state of a judge: the first that applies wins."""
    if not active:
        return AttentionState("inactive", 6, "off")
    if suspended:
        return AttentionState("suspended", 0, "suspended")
    if pending_proposal:
        return AttentionState("pending", 1, "wait")
    if open_review:
        return AttentionState("review", 2, "info")
    if level < policy.MAX_ACCREDITATION_LEVEL:
        rec = policy.recommendation(
            positive, assessors, policy.positive_ratio(positive, negative)
        )
        if rec == policy.RECOMMENDATION_MUST:
            return AttentionState("must", 3, "ok", target_level=level + 1)
        if rec == policy.RECOMMENDATION_CAN:
            return AttentionState("can", 4, "ok", target_level=level + 1)
        if (missing := policy.CAN_RECOMMEND.positive_count - positive) > 0:
            return AttentionState("missing", 5, "wait", missing=missing)
    return AttentionState("none", 7, "")
