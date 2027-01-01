"""Per-user UTC daily allocation tracking and freemium limit enforcement."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from football_analytics.db.models import User, UserDailyUsage

ResourceType = Literal["prediction", "evaluation"]


class AllocationExceededError(RuntimeError):
    """Raised when a Free-tier user exceeds their daily prediction/evaluation limit."""

    def __init__(
        self,
        *,
        resource_type: ResourceType,
        used: int,
        limit: int,
        resets_at: datetime,
    ) -> None:
        self.resource_type = resource_type
        self.used = used
        self.limit = limit
        self.resets_at = resets_at
        label = "predictions" if resource_type == "prediction" else "evaluations"
        super().__init__(
            f"Daily free allocation reached ({used}/{limit} {label} used today). "
            "Upgrade to Football Engine Pro for unlimited daily access."
        )


@dataclass(frozen=True)
class DailyUsageSnapshot:
    usage_date: date
    resets_at: datetime
    unlimited: bool
    predictions_used: int
    predictions_limit: int | None
    predictions_remaining: int | None
    evaluations_used: int
    evaluations_limit: int | None
    evaluations_remaining: int | None


def get_free_daily_predictions_limit(override: int | None = None) -> int:
    if override is not None:
        return max(1, override)
    raw = os.getenv("FREE_DAILY_PREDICTIONS_LIMIT", "").strip()
    try:
        return max(1, int(raw)) if raw else 10
    except ValueError:
        return 10


def get_free_daily_evaluations_limit(override: int | None = None) -> int:
    if override is not None:
        return max(1, override)
    raw = os.getenv("FREE_DAILY_EVALUATIONS_LIMIT", "").strip()
    try:
        return max(1, int(raw)) if raw else 2
    except ValueError:
        return 2


def _utc_today_and_reset(now: datetime | None = None) -> tuple[date, datetime]:
    current = now or datetime.now(UTC)
    today = current.astimezone(UTC).date()
    next_midnight = datetime(
        today.year,
        today.month,
        today.day,
        tzinfo=UTC,
    ) + timedelta(days=1)
    return today, next_midnight


def get_user_daily_usage_snapshot(
    session: Session,
    user: User,
    *,
    has_pro_access: bool,
    predictions_limit: int | None = None,
    evaluations_limit: int | None = None,
    now: datetime | None = None,
) -> DailyUsageSnapshot:
    """Return today's UTC usage counts and remaining allocation for a user."""
    today, resets_at = _utc_today_and_reset(now)
    rows = session.scalars(
        select(UserDailyUsage).where(
            UserDailyUsage.user_id == user.id,
            UserDailyUsage.usage_date == today,
        )
    ).all()
    counts = {row.resource_type: row.count for row in rows}
    pred_used = counts.get("prediction", 0)
    eval_used = counts.get("evaluation", 0)

    unlimited = has_pro_access or user.role == "admin"
    if unlimited:
        return DailyUsageSnapshot(
            usage_date=today,
            resets_at=resets_at,
            unlimited=True,
            predictions_used=pred_used,
            predictions_limit=None,
            predictions_remaining=None,
            evaluations_used=eval_used,
            evaluations_limit=None,
            evaluations_remaining=None,
        )

    p_limit = get_free_daily_predictions_limit(predictions_limit)
    e_limit = get_free_daily_evaluations_limit(evaluations_limit)
    return DailyUsageSnapshot(
        usage_date=today,
        resets_at=resets_at,
        unlimited=False,
        predictions_used=pred_used,
        predictions_limit=p_limit,
        predictions_remaining=max(0, p_limit - pred_used),
        evaluations_used=eval_used,
        evaluations_limit=e_limit,
        evaluations_remaining=max(0, e_limit - eval_used),
    )


def consume_user_allocation(
    session: Session,
    user: User,
    *,
    resource_type: ResourceType,
    has_pro_access: bool,
    limit: int | None = None,
    now: datetime | None = None,
) -> int:
    """Check and atomically increment a user's daily allocation for a resource.

    Pro subscribers and admins bypass limits while still recording usage metrics.
    """
    current = now or datetime.now(UTC)
    today, resets_at = _utc_today_and_reset(current)
    unlimited = has_pro_access or user.role == "admin"

    resolved_limit = (
        get_free_daily_predictions_limit(limit)
        if resource_type == "prediction"
        else get_free_daily_evaluations_limit(limit)
    )

    stmt = select(UserDailyUsage).where(
        UserDailyUsage.user_id == user.id,
        UserDailyUsage.usage_date == today,
        UserDailyUsage.resource_type == resource_type,
    )
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()

    row = session.scalar(stmt)
    current_count = row.count if row is not None else 0

    if not unlimited and current_count >= resolved_limit:
        raise AllocationExceededError(
            resource_type=resource_type,
            used=current_count,
            limit=resolved_limit,
            resets_at=resets_at,
        )

    if row is None:
        row = UserDailyUsage(
            user_id=user.id,
            usage_date=today,
            resource_type=resource_type,
            count=1,
            updated_at=current,
        )
        session.add(row)
    else:
        row.count = current_count + 1
        row.updated_at = current

    session.flush()
    return row.count
