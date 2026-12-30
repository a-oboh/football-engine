"""Bachs subscription billing and verified webhook routes (/api/v1)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from football_analytics.api.dependencies import (
    DbSessionDep,
    RuntimeDep,
    SessionCookieDep,
)
from football_analytics.api.schemas import (
    BillingPlanSchema,
    BillingPlansResponse,
    BillingStatusResponse,
    CheckoutSessionRequest,
    CheckoutSessionResponse,
    ErrorResponse,
    PortalSessionResponse,
    WebhookAckResponse,
)
from football_analytics.api.serializers import (
    serialize_subscription,
    serialize_usage_snapshot,
)
from football_analytics.users import (
    BillingConfigError,
    BillingError,
    BillingUncertainError,
    InvalidWebhookSignatureError,
    create_billing_portal_session,
    get_configured_plans,
    get_user_daily_usage_snapshot,
    get_user_latest_subscription,
    has_pro_access,
    is_bachs_configured,
    needs_payment_update,
    process_bachs_webhook,
    start_subscription_checkout,
)

router = APIRouter(prefix="/api/v1", tags=["Billing"])


@router.get(
    "/billing/plans",
    response_model=BillingPlansResponse,
    summary="List available Pro subscription plans and Free daily limits",
    response_description=(
        "Server-defined Monthly and Yearly Pro plans and free-tier quotas."
    ),
)
def list_billing_plans(runtime: RuntimeDep) -> BillingPlansResponse:
    """Return configured Pro plans without exposing internal product IDs."""
    plans = get_configured_plans()
    return BillingPlansResponse(
        billing_configured=is_bachs_configured(),
        free_daily_predictions_limit=runtime.free_daily_predictions_limit,
        free_daily_evaluations_limit=runtime.free_daily_evaluations_limit,
        plans=[
            BillingPlanSchema(
                plan_key=plan.plan_key,
                name=plan.name,
                description=plan.description,
                currency=plan.currency,
                amount=plan.amount,
                interval=plan.interval,
                frequency=plan.frequency,
                savings_badge=plan.savings_badge,
            )
            for plan in plans
        ],
    )


@router.get(
    "/billing/status",
    response_model=BillingStatusResponse,
    summary="Get the signed-in user's subscription access and daily usage",
    response_description=(
        "Authoritative database-backed subscription status and daily quota usage."
    ),
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required."}
    },
)
def get_billing_status(
    session: DbSessionDep,
    runtime: RuntimeDep,
    fq_session: SessionCookieDep = None,
) -> BillingStatusResponse:
    """Return the user's current tier, webhook-synced subscription, and daily usage."""
    user = runtime.require_user(session, fq_session)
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
    return BillingStatusResponse(
        tier="pro" if pro else "free",
        has_pro_access=pro,
        needs_payment_update=needs_payment_update(sub),
        can_open_portal=can_portal,
        subscription=serialize_subscription(sub),
        usage=serialize_usage_snapshot(usage_snap),
    )


@router.post(
    "/billing/checkout",
    response_model=CheckoutSessionResponse,
    summary="Create a Bachs hosted subscription checkout session",
    response_description=(
        "Bachs hosted checkout URL (or Customer Portal URL if already Pro)."
    ),
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required."},
        502: {"model": ErrorResponse, "description": "Upstream Bachs API error."},
        503: {
            "model": ErrorResponse,
            "description": "Billing unconfigured or uncertain write outcome.",
        },
    },
)
def create_billing_checkout(
    request: CheckoutSessionRequest,
    session: DbSessionDep,
    runtime: RuntimeDep,
    fq_session: SessionCookieDep = None,
) -> CheckoutSessionResponse:
    """Start a Bachs hosted checkout for the chosen Pro plan ('monthly' or 'yearly')."""
    user = runtime.require_user(session, fq_session)
    try:
        result = start_subscription_checkout(
            session,
            user,
            plan_key=request.plan,
            client=runtime.bachs_client,  # type: ignore[arg-type]
        )
    except BillingConfigError as err:
        raise HTTPException(status_code=503, detail=str(err)) from err
    except BillingUncertainError as err:
        raise HTTPException(status_code=503, detail=str(err)) from err
    except BillingError as err:
        raise HTTPException(status_code=502, detail=str(err)) from err

    return CheckoutSessionResponse(
        action=result.action,
        url=result.url,
        checkout_id=result.checkout_id,
        reused=result.reused,
    )


@router.post(
    "/billing/portal",
    response_model=PortalSessionResponse,
    summary="Create a Bachs Customer Portal session for the signed-in user",
    response_description="Fresh short-lived Bachs Customer Portal URL.",
    responses={
        400: {
            "model": ErrorResponse,
            "description": "User has no billing customer profile yet.",
        },
        401: {"model": ErrorResponse, "description": "Authentication required."},
        502: {"model": ErrorResponse, "description": "Upstream Bachs API error."},
        503: {"model": ErrorResponse, "description": "Billing not configured."},
    },
)
def create_billing_portal(
    session: DbSessionDep,
    runtime: RuntimeDep,
    fq_session: SessionCookieDep = None,
) -> PortalSessionResponse:
    """Generate a fresh Bachs Customer Portal session URL for the authenticated user."""
    user = runtime.require_user(session, fq_session)
    try:
        portal_url = create_billing_portal_session(
            session,
            user,
            client=runtime.bachs_client,  # type: ignore[arg-type]
        )
    except BillingConfigError as err:
        raise HTTPException(status_code=503, detail=str(err)) from err
    except BillingError as err:
        status_code = 400 if "No billing profile" in str(err) else 502
        raise HTTPException(status_code=status_code, detail=str(err)) from err

    return PortalSessionResponse(url=portal_url)


@router.post(
    "/webhooks/bachs",
    response_model=WebhookAckResponse,
    summary="Receive and verify Bachs subscription lifecycle webhooks",
    response_description=(
        "Acknowledgement after verifying signature and reconciling state."
    ),
    responses={
        400: {
            "model": ErrorResponse,
            "description": "Invalid X-Bachs-Signature-V2 signature.",
        },
        500: {
            "model": ErrorResponse,
            "description": "Transient processing error; Bachs will retry.",
        },
        503: {
            "model": ErrorResponse,
            "description": "Webhook signing secret not configured.",
        },
    },
)
async def receive_bachs_webhook(
    request: Request,
    session: DbSessionDep,
    runtime: RuntimeDep,
) -> WebhookAckResponse:
    """Verify X-Bachs-Signature-V2 on raw bytes and update subscription access."""
    raw_body = await request.body()
    headers = {k: v for k, v in request.headers.items()}
    try:
        result = process_bachs_webhook(
            session,
            raw_body=raw_body,
            headers=headers,
            webhook_secret=runtime.bachs_webhook_secret,
        )
    except InvalidWebhookSignatureError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err
    except BillingConfigError as err:
        raise HTTPException(status_code=503, detail=str(err)) from err
    except Exception as err:
        session.rollback()
        raise HTTPException(
            status_code=500,
            detail="Transient error while processing webhook event.",
        ) from err

    return WebhookAckResponse(
        status=result.status,
        event_id=result.event_id,
        event_type=result.event_type,
    )
