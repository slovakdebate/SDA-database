from datetime import datetime, time

from django.db.models import (
    Case,
    ExpressionWrapper,
    F,
    IntegerField,
    OuterRef,
    Q,
    Sum,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import JudgeActivityStat


def accredited_activity_count_expr(prefix=""):
    return Case(
        When(**{f"{prefix}activity_tournament__tournament__is_fsdl": True}, then=Value(0)),
        default=F(f"{prefix}total_count") + F(f"{prefix}fsdl_count"),
        output_field=IntegerField(),
    )


def fsdl_activity_count_expr(prefix=""):
    return Case(
        When(
            Q(**{f"{prefix}activity_tournament__tournament__is_fsdl": True}),
            then=F(f"{prefix}total_count") + F(f"{prefix}fsdl_count"),
        ),
        default=Value(0),
        output_field=IntegerField(),
    )


def overall_activity_count_expr(prefix="", include_shadow=True):
    """Total judged debates, optionally leaving shadow judging out entirely."""
    total = accredited_activity_count_expr(prefix) + fsdl_activity_count_expr(prefix)
    if include_shadow:
        total = total + F(f"{prefix}trainee_count")
    return ExpressionWrapper(total, output_field=IntegerField())


def trainee_activity_count_expr(prefix="", include_shadow=True):
    """Shadow judging, or a constant zero when shadow is excluded."""
    if not include_shadow:
        return Value(0, output_field=IntegerField())
    return F(f"{prefix}trainee_count")


def aggregate_activity_stats(queryset, include_shadow=True):
    totals = queryset.aggregate(
        accredited_count=Coalesce(Sum(accredited_activity_count_expr()), 0),
        separate_fsdl_count=Coalesce(Sum(fsdl_activity_count_expr()), 0),
        separate_trainee_count=Coalesce(
            Sum(trainee_activity_count_expr(include_shadow=include_shadow)), 0
        ),
        overall_total_count=Coalesce(
            Sum(overall_activity_count_expr(include_shadow=include_shadow)), 0
        ),
    )
    return {
        "accredited_count": totals["accredited_count"],
        "fsdl_count": totals["separate_fsdl_count"],
        "trainee_count": totals["separate_trainee_count"],
        "total_count": totals["overall_total_count"],
    }


def activity_stat_sum_subquery(expression):
    queryset = (
        JudgeActivityStat.objects.filter(judge_profile=OuterRef("pk"))
        .order_by()
        .values("judge_profile")
        .annotate(total=Sum(expression))
        .values("total")
    )
    return Coalesce(
        Subquery(queryset, output_field=IntegerField()),
        Value(0),
        output_field=IntegerField(),
    )


def normalize_activity_row(row):
    row["fsdl_count"] = row.pop("separate_fsdl_count")
    row["trainee_count"] = row.pop("separate_trainee_count")
    row["total_count"] = row.pop("overall_total_count")
    return row


def _date_boundary(value, end=False):
    local_time = time.max if end else time.min
    local_datetime = datetime.combine(value, local_time)
    return timezone.make_aware(local_datetime, timezone.get_default_timezone())


def filter_activity_stats_by_date(queryset, start_date=None, end_date=None):
    if start_date:
        start_at = _date_boundary(start_date, end=True)
        queryset = queryset.filter(
            Q(activity_tournament__frozen_at__gt=start_at)
            | Q(
                activity_tournament__frozen_at__isnull=True,
                activity_tournament__created_at__gt=start_at,
            )
        )
    if end_date:
        end_at = _date_boundary(end_date, end=True)
        queryset = queryset.filter(
            Q(activity_tournament__frozen_at__lte=end_at)
            | Q(
                activity_tournament__frozen_at__isnull=True,
                activity_tournament__created_at__lte=end_at,
            )
        )
    return queryset


def activity_totals_for_judge_period(judge, end_date, start_date=None):
    queryset = filter_activity_stats_by_date(
        JudgeActivityStat.objects.filter(judge_profile=judge),
        start_date=start_date,
        end_date=end_date,
    )
    return aggregate_activity_stats(queryset)
