"""Serializers mapping user, subscription, and quota domain records to API schemas."""

from __future__ import annotations

from sqlalchemy.orm import Session

from football_analytics.api.runtime import ApiRuntime
from football_analytics.api.schemas import (
    AuthSessionResponse,
    DailyUsageSchema,
    SubscriptionSummarySchema,
    UserProfileSchema,
)
from football_analytics.users import (
    DailyUsageSnapshot,
    get_user_daily_usage_snapshot,
    get_user_latest_subscription,
    has_pro_access,
    is_bachs_configured,
    is_google_auth_enabled,
    needs_payment_update,
)


def serialize_subscription(sub) -> SubscriptionSummarySchema | None:
    if sub is None:
        return None
    return SubscriptionSummarySchema(
        subscription_id=sub.bachs_subscription_id,
        plan_code=sub.plan_code,
        product_id=sub.bachs_product_id,
        status=sub.status,
        currency=sub.currency,
        amount=sub.amount,
        billing_interval=sub.billing_interval,
        billing_frequency=sub.billing_frequency,
        current_period_start=sub.current_period_start,
        current_period_end=sub.current_period_end,
        next_billed_at=sub.next_billed_at,
        trial_end=sub.trial_end,
        cancel_at_period_end=sub.cancel_at_period_end,
        canceled_at=sub.canceled_at,
        last_payment_failed_at=sub.last_payment_failed_at,
    )


def serialize_usage_snapshot(usage_snap: DailyUsageSnapshot) -> DailyUsageSchema:
    return DailyUsageSchema(
        usage_date=usage_snap.usage_date,
        resets_at=usage_snap.resets_at,
        unlimited=usage_snap.unlimited,
        predictions_used=usage_snap.predictions_used,
        predictions_limit=usage_snap.predictions_limit,
        predictions_remaining=usage_snap.predictions_remaining,
        evaluations_used=usage_snap.evaluations_used,
        evaluations_limit=usage_snap.evaluations_limit,
        evaluations_remaining=usage_snap.evaluations_remaining,
    )


def build_auth_session_response(
    session: Session,
    runtime: ApiRuntime,
    user,
) -> AuthSessionResponse:
    if user is None:
        return AuthSessionResponse(
            authenticated=False,
            user=None,
            subscription=None,
            usage=None,
            needs_payment_update=False,
            can_open_portal=False,
            auth_enforced=runtime.auth_enforced,
            google_auth_enabled=is_google_auth_enabled(),
            billing_configured=is_bachs_configured(),
            free_daily_predictions_limit=runtime.free_daily_predictions_limit,
            free_daily_evaluations_limit=runtime.free_daily_evaluations_limit,
        )

    sub = get_user_latest_subscription(session, user.id)
    pro = has_pro_access(sub)
    usage_snap = get_user_daily_usage_snapshot(
        session,
        user,
        has_pro_access=pro,
        predictions_limit=runtime.free_daily_predictions_limit,
        evaluations_limit=runtime.free_daily_evaluations_limit,
    )
    can_portal = bool(
        user.bachs_customer_id
        or (sub is not None and sub.bachs_customer_id)
    )
    return AuthSessionResponse(
        authenticated=True,
        user=UserProfileSchema(
            id=user.id,
            username=user.username,
            email=user.email,
            name=user.name,
            role=user.role,
            tier="pro" if pro else "free",
            has_pro_access=pro,
            has_google_linked=bool(user.google_sub),
            created_at=user.created_at,
        ),
        subscription=serialize_subscription(sub),
        usage=serialize_usage_snapshot(usage_snap),
        needs_payment_update=needs_payment_update(sub),
        can_open_portal=can_portal,
        auth_enforced=runtime.auth_enforced,
        google_auth_enabled=is_google_auth_enabled(),
        billing_configured=is_bachs_configured(),
        free_daily_predictions_limit=runtime.free_daily_predictions_limit,
        free_daily_evaluations_limit=runtime.free_daily_evaluations_limit,
    )
