"""The SDA accreditation rules, in one place.

Every number that decides whether a judge may or must be proposed for the
next stupeň, or whether complaints warrant a review, lives here. Views,
services and the candidate list all call these functions instead of
repeating the thresholds.
"""

from dataclasses import dataclass


MAX_ACCREDITATION_LEVEL = 3

# A posudok counts for 365 days after Tabbycat's created_at.
ASSESSMENT_VALIDITY_DAYS = 365


@dataclass(frozen=True)
class RecommendationThreshold:
    positive_count: int
    assessor_count: int
    ratio: float

    def is_met(self, positive_count, assessor_count, ratio):
        return (
            positive_count >= self.positive_count
            and assessor_count >= self.assessor_count
            and ratio >= self.ratio
        )


# The committee *may* propose an increase ...
CAN_RECOMMEND = RecommendationThreshold(positive_count=3, assessor_count=2, ratio=0.6)
# ... and *must* propose it.
MUST_RECOMMEND = RecommendationThreshold(positive_count=5, assessor_count=3, ratio=0.6)

RECOMMENDATION_NONE = ""
RECOMMENDATION_CAN = "can"
RECOMMENDATION_MUST = "must"

# Complaints in the last 365 days.
COMPLAINTS_SHOULD_REVIEW = 2
COMPLAINTS_MUST_REVIEW = 4
COMPLAINTS_MUST_REVIEW_MIN_CLUBS = 2

# A review case opened after a rejected increase needs this many new
# assessments before the committee decides it.
REVIEW_REQUIRED_ASSESSMENTS = 2


def positive_ratio(positive_count, negative_count):
    total = positive_count + negative_count
    return positive_count / total if total else 0


def recommendation(positive_count, assessor_count, ratio):
    """"must", "can" or "" for a judge's current assessment counts."""
    if MUST_RECOMMEND.is_met(positive_count, assessor_count, ratio):
        return RECOMMENDATION_MUST
    if CAN_RECOMMEND.is_met(positive_count, assessor_count, ratio):
        return RECOMMENDATION_CAN
    return RECOMMENDATION_NONE


def complaint_review(complaint_count, complaint_club_count):
    """(should_review, must_review) for recent complaints."""
    should = complaint_count >= COMPLAINTS_SHOULD_REVIEW
    must = (
        complaint_count >= COMPLAINTS_MUST_REVIEW
        and complaint_club_count >= COMPLAINTS_MUST_REVIEW_MIN_CLUBS
    )
    return should, must


def remaining_review_assessments(assessment_count):
    return max(0, REVIEW_REQUIRED_ASSESSMENTS - assessment_count)
