"""Bachs SaaS subscription billing integration using the official bachs>=2.0 SDK."""

from __future__ import annotations

import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlparse

from bachs import (
    Bachs,
    BachsApiError,
    BachsConfigError,
    BachsError,
    BachsWebhookError,
    webhooks,
)
from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from football_analytics.core.config import is_production_env
from football_analytics.core.logging import get_logger
from football_analytics.core.time import as_utc as _as_utc
from football_analytics.core.time import parse_iso_datetime as _parse_iso_datetime
from football_analytics.db.models import (
    BachsWebhookEvent,
    BillingCheckoutOperation,
    Subscription,
    User,
)

logger = get_logger(__name__)

# Explicit access policy:
# - `trialing` and `active` grant Pro (unlimited) access.
# - `past_due`, `unpaid`, `canceled`, and `paused` immediately revert to Free limits
#   until payment succeeds.
# - When `cancel_at_period_end` is True while status is still `active`/`trialing`,
#   access continues until Bachs emits `customer.subscription.deleted`.
PRO_ACCESS_STATUSES = frozenset({"trialing", "active"})
PAYMENT_ISSUE_STATUSES = frozenset({"past_due", "unpaid"})

PlanKey = Literal["monthly", "yearly"]


class BillingError(RuntimeError):
    """Base billing error safe to expose to API callers without provider secrets."""


class BillingConfigError(BillingError):
    """Raised when Bachs billing keys or product IDs are not configured."""


class BillingUncertainError(BillingError):
    """Raised when a Bachs write returned outcome_unknown and needs reconciliation."""


class InvalidWebhookSignatureError(BillingError):
    """Raised when X-Bachs-Signature-V2 verification fails."""


@dataclass(frozen=True)
class PlanDefinition:
    plan_key: PlanKey
    product_id: str
    name: str
    description: str
    currency: str
    amount: str
    interval: Literal["month", "year"]
    frequency: int
    savings_badge: str | None = None


@dataclass(frozen=True)
class CheckoutResult:
    action: Literal["checkout", "portal"]
    url: str
    checkout_id: str | None = None
    idempotency_key: str | None = None
    reused: bool = False


@dataclass(frozen=True)
class WebhookResult:
    status: Literal["processed", "duplicate", "ignored"]
    event_id: str
    event_type: str


def is_bachs_configured() -> bool:
    return bool(os.getenv("BACHS_API_KEY", "").strip())


def validate_production_billing_settings() -> None:
    """Emit actionable startup warnings for Bachs production configuration."""
    if not is_production_env():
        return
    api_key = os.getenv("BACHS_API_KEY", "").strip()
    if not api_key:
        logger.info("BACHS_API_KEY is not set; billing endpoints are disabled.")
        return
    if api_key.startswith("sk_sandbox_"):
        logger.warning(
            "APP_ENV=production is running with a Bachs SANDBOX key (sk_sandbox_*). "
            "Switch BACHS_API_KEY to sk_live_* and update product IDs and "
            "BACHS_WEBHOOK_SECRET before accepting live payments."
        )
    if not os.getenv("BACHS_WEBHOOK_SECRET", "").strip():
        logger.warning(
            "BACHS_API_KEY is set in production but BACHS_WEBHOOK_SECRET is empty; "
            "POST /api/v1/webhooks/bachs will reject events with HTTP 503."
        )
    if not get_configured_plans():
        logger.warning(
            "BACHS_API_KEY is set in production but neither BACHS_PRO_PRODUCT_ID "
            "nor BACHS_PRO_YEARLY_PRODUCT_ID is configured."
        )
    if not _public_redirect_url("BACHS_CHECKOUT_SUCCESS_URL"):
        logger.warning(
            "BACHS_CHECKOUT_SUCCESS_URL is missing or non-public in production; "
            "users will not be automatically redirected back after checkout."
        )
    if not _public_redirect_url("BACHS_CHECKOUT_CANCEL_URL"):
        logger.warning(
            "BACHS_CHECKOUT_CANCEL_URL is missing or non-public in production."
        )


def get_bachs_api_key(override: str | None = None) -> str:
    key = (override if override is not None else os.getenv("BACHS_API_KEY", "")).strip()
    if not key:
        raise BillingConfigError(
            "Billing is not configured on this server (missing BACHS_API_KEY)."
        )
    return key


def get_bachs_webhook_secret(override: str | None = None) -> str:
    secret = (
        override if override is not None else os.getenv("BACHS_WEBHOOK_SECRET", "")
    ).strip()
    if not secret:
        raise BillingConfigError(
            "Bachs webhook signing secret is not configured (BACHS_WEBHOOK_SECRET)."
        )
    return secret


def get_configured_plans() -> list[PlanDefinition]:
    """Return server-owned subscription plan definitions mapped to Bachs product IDs."""
    monthly_id = (
        os.getenv("BACHS_PRO_PRODUCT_ID", "").strip()
        or os.getenv("BACHS_PRO_MONTHLY_PRODUCT_ID", "").strip()
    )
    yearly_id = os.getenv("BACHS_PRO_YEARLY_PRODUCT_ID", "").strip()

    plans: list[PlanDefinition] = []
    if monthly_id:
        plans.append(
            PlanDefinition(
                plan_key="monthly",
                product_id=monthly_id,
                name="Football Engine Pro (Monthly)",
                description=(
                    "Unlimited daily match predictions and multi-season "
                    "walk-forward backtests."
                ),
                currency="USD",
                amount="10.00",
                interval="month",
                frequency=1,
            )
        )
    if yearly_id:
        plans.append(
            PlanDefinition(
                plan_key="yearly",
                product_id=yearly_id,
                name="Football Engine Pro (Yearly)",
                description=(
                    "Unlimited daily match predictions and multi-season "
                    "walk-forward backtests — billed annually."
                ),
                currency="USD",
                amount="100.00",
                interval="year",
                frequency=1,
                savings_badge="2 months free",
            )
        )
    return plans


def _resolve_plan(plan_key: PlanKey) -> PlanDefinition:
    for plan in get_configured_plans():
        if plan.plan_key == plan_key:
            return plan
    raise BillingConfigError(
        f"Subscription plan '{plan_key}' is not configured on this server."
    )


def _public_redirect_url(env_name: str) -> str | None:
    """Return a configured checkout redirect URL only if it is publicly reachable.

    Bachs rejects localhost and private loopback addresses, even in sandbox.
    """
    raw = os.getenv(env_name, "").strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        return None
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local"):
        return None
    return raw


def _build_bachs_client(api_key: str | None = None) -> Bachs:
    """Construct the official Bachs client using api_key only (key picks env)."""
    key = get_bachs_api_key(api_key)
    try:
        return Bachs(api_key=key)
    except BachsConfigError as err:
        raise BillingConfigError(str(err)) from err


def get_user_latest_subscription(
    session: Session,
    user_id: int,
) -> Subscription | None:
    """Return the user's most relevant subscription (active/trialing prioritized)."""
    rows = session.scalars(
        select(Subscription)
        .where(Subscription.user_id == user_id)
        .order_by(desc(Subscription.updated_at), desc(Subscription.id))
    ).all()
    if not rows:
        return None
    for row in rows:
        if row.status in PRO_ACCESS_STATUSES:
            return row
    return rows[0]


def has_pro_access(subscription: Subscription | None) -> bool:
    """Return True strictly for `trialing` or `active` subscriptions."""
    if subscription is None:
        return False
    return subscription.status in PRO_ACCESS_STATUSES


def needs_payment_update(subscription: Subscription | None) -> bool:
    """Return True when a user should be prompted to update their payment card."""
    if subscription is None:
        return False
    if subscription.status in PAYMENT_ISSUE_STATUSES:
        return True
    return (
        subscription.last_payment_failed_at is not None
        and subscription.status not in PRO_ACCESS_STATUSES
    )


def start_subscription_checkout(
    session: Session,
    user: User,
    *,
    plan_key: PlanKey,
    client: Bachs | None = None,
) -> CheckoutResult:
    """Create a Bachs hosted subscription checkout (or route active users to portal)."""
    existing_sub = get_user_latest_subscription(session, user.id)
    if has_pro_access(existing_sub):
        customer_id = user.bachs_customer_id or (
            existing_sub.bachs_customer_id if existing_sub else None
        )
        if customer_id:
            portal_url = create_billing_portal_session(
                session,
                user,
                customer_id_override=customer_id,
                client=client,
            )
            return CheckoutResult(action="portal", url=portal_url)
        raise BillingError("Your account already has an active Pro subscription.")

    plan = _resolve_plan(plan_key)
    now = datetime.now(UTC)

    # Reuse a recent, unexpired checkout session for the same user + plan, or
    # reuse the persisted Idempotency-Key of a recent uncertain write.
    recent_op = session.scalar(
        select(BillingCheckoutOperation)
        .where(
            BillingCheckoutOperation.user_id == user.id,
            BillingCheckoutOperation.plan_key == plan.plan_key,
            BillingCheckoutOperation.product_id == plan.product_id,
            BillingCheckoutOperation.status.in_(("created", "uncertain")),
        )
        .order_by(desc(BillingCheckoutOperation.created_at))
    )
    if (
        recent_op is not None
        and recent_op.status == "created"
        and recent_op.checkout_url
        and recent_op.expires_at is not None
        and _as_utc(recent_op.expires_at) is not None
        and _as_utc(recent_op.expires_at) > now + timedelta(minutes=2)  # type: ignore[operator]
    ):
        return CheckoutResult(
            action="checkout",
            url=recent_op.checkout_url,
            checkout_id=recent_op.bachs_checkout_id,
            idempotency_key=recent_op.idempotency_key,
            reused=True,
        )

    # Persist the Idempotency-Key BEFORE sending the write to Bachs.
    if (
        recent_op is not None
        and recent_op.status == "uncertain"
        and _as_utc(recent_op.created_at) is not None
        and _as_utc(recent_op.created_at) > now - timedelta(hours=23)  # type: ignore[operator]
    ):
        op_record = recent_op
        op_record.updated_at = now
    else:
        op_record = BillingCheckoutOperation(
            user_id=user.id,
            plan_key=plan.plan_key,
            product_id=plan.product_id,
            idempotency_key=(
                f"subchk_u{user.id}_{plan.plan_key}_{secrets.token_hex(8)}"
            ),
            status="pending",
            created_at=now,
            updated_at=now,
        )
        session.add(op_record)
    session.commit()

    customer_payload: dict[str, Any] = (
        {"customer_id": user.bachs_customer_id}
        if user.bachs_customer_id
        else {"email": user.email, "name": user.name}
    )
    create_kwargs: dict[str, Any] = {
        "product_cart": [{"product_id": plan.product_id, "quantity": 1}],
        "customer": customer_payload,
        "billing_currency": plan.currency,
        "metadata": {
            "user_id": str(user.id),
            "plan": plan.plan_key,
        },
        "idempotency_key": op_record.idempotency_key,
    }
    success_url = _public_redirect_url("BACHS_CHECKOUT_SUCCESS_URL")
    cancel_url = _public_redirect_url("BACHS_CHECKOUT_CANCEL_URL")
    if success_url:
        create_kwargs["success_url"] = success_url
    if cancel_url:
        create_kwargs["cancel_url"] = cancel_url

    owned_client = client is None
    bachs_client = client or _build_bachs_client()
    try:
        checkout = bachs_client.checkout_sessions.create(**create_kwargs)
    except BachsApiError as err:
        logger.warning(
            "Bachs checkout session API error: status_code=%s error_code=%s "
            "outcome_unknown=%s",
            err.status_code,
            err.error_code,
            err.outcome_unknown,
        )
        op_record.status = "uncertain" if err.outcome_unknown else "failed"
        op_record.updated_at = datetime.now(UTC)
        session.commit()
        if err.outcome_unknown:
            raise BillingUncertainError(
                "Checkout creation outcome is uncertain; please retry shortly "
                "using the same request."
            ) from err
        raise BillingError(
            "Could not create a Bachs checkout session. Please try again."
        ) from err
    except BachsError as err:
        is_unknown = bool(getattr(err, "outcome_unknown", False))
        logger.warning(
            "Bachs checkout session error: type=%s outcome_unknown=%s",
            type(err).__name__,
            is_unknown,
        )
        op_record.status = "uncertain" if is_unknown else "failed"
        op_record.updated_at = datetime.now(UTC)
        session.commit()
        if is_unknown:
            raise BillingUncertainError(
                "Checkout creation timed out with an uncertain outcome; "
                "please retry shortly."
            ) from err
        raise BillingError("Could not reach Bachs to start checkout.") from err
    finally:
        if owned_client:
            bachs_client.close()

    op_record.bachs_checkout_id = checkout.checkout_id
    op_record.checkout_url = checkout.checkout_url
    op_record.status = "created"
    op_record.expires_at = _parse_iso_datetime(getattr(checkout, "expires_at", None))
    op_record.updated_at = datetime.now(UTC)
    session.commit()

    return CheckoutResult(
        action="checkout",
        url=checkout.checkout_url,
        checkout_id=checkout.checkout_id,
        idempotency_key=op_record.idempotency_key,
        reused=False,
    )


def create_billing_portal_session(
    session: Session,
    user: User,
    *,
    customer_id_override: str | None = None,
    client: Bachs | None = None,
) -> str:
    """Create a fresh Bachs Customer Portal session for the signed-in user."""
    latest_sub = get_user_latest_subscription(session, user.id)
    customer_id = (
        customer_id_override
        or user.bachs_customer_id
        or (latest_sub.bachs_customer_id if latest_sub is not None else None)
    )
    if not customer_id:
        raise BillingError(
            "No billing profile found for your account yet. "
            "Subscribe to Pro first to manage billing."
        )

    owned_client = client is None
    bachs_client = client or _build_bachs_client()
    try:
        portal = bachs_client.customer_portal.create_session(customer_id)
    except BachsApiError as err:
        logger.warning(
            "Bachs portal session API error: status_code=%s error_code=%s",
            err.status_code,
            err.error_code,
        )
        raise BillingError("Could not open the billing portal.") from err
    except BachsError as err:
        logger.warning("Bachs portal session error: type=%s", type(err).__name__)
        raise BillingError("Could not reach Bachs billing portal.") from err
    finally:
        if owned_client:
            bachs_client.close()

    # Never log portal.url (contains a short-lived signed session token).
    return portal.url


def _resolve_plan_code(product_id: str, billing_interval: str | None) -> str:
    for plan in get_configured_plans():
        if plan.product_id == product_id:
            return f"pro_{plan.plan_key}"
    if billing_interval == "year":
        return "pro_yearly"
    if billing_interval == "month":
        return "pro_monthly"
    return "pro"


def _extract_dict(obj: Any) -> dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "to_dict"):
        raw = obj.to_dict()
        if isinstance(raw, dict):
            return raw
    return {}


def _resolve_webhook_user(
    session: Session,
    *,
    metadata: dict[str, Any],
    subscription_id: str | None,
    customer_id: str | None,
    customer_email: str | None,
) -> User | None:
    raw_user_id = metadata.get("user_id")
    if raw_user_id is not None:
        try:
            user = session.get(User, int(str(raw_user_id)))
            if user is not None:
                return user
        except (TypeError, ValueError):
            pass

    if subscription_id:
        existing_sub = session.scalar(
            select(Subscription).where(
                Subscription.bachs_subscription_id == subscription_id
            )
        )
        if existing_sub is not None:
            return session.get(User, existing_sub.user_id)

    if customer_id:
        user = session.scalar(select(User).where(User.bachs_customer_id == customer_id))
        if user is not None:
            return user

    if customer_email:
        user = session.scalar(
            select(User).where(User.email == customer_email.strip().lower())
        )
        if user is not None:
            return user

    return None


def process_bachs_webhook(
    session: Session,
    *,
    raw_body: bytes,
    headers: Mapping[str, str],
    webhook_secret: str | None = None,
) -> WebhookResult:
    """Verify X-Bachs-Signature-V2 and atomically reconcile subscription state."""
    secret = get_bachs_webhook_secret(webhook_secret)
    try:
        event = webhooks.construct_event(raw_body, headers, secret)
    except BachsWebhookError as err:
        raise InvalidWebhookSignatureError("Invalid Bachs webhook signature.") from err

    event_id = str(event.id)
    event_type = str(event.type)
    event_created_at = _parse_iso_datetime(getattr(event, "created_at", None))
    organization_id = getattr(event, "organization_id", None)
    data = _extract_dict(getattr(event, "data", None))

    # Durable deduplication check inside the transaction.
    existing_evt = session.scalar(
        select(BachsWebhookEvent).where(BachsWebhookEvent.event_id == event_id)
    )
    if existing_evt is not None:
        return WebhookResult(
            status="duplicate",
            event_id=event_id,
            event_type=event_type,
        )

    now = datetime.now(UTC)

    if event_type in {
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
    }:
        _apply_subscription_event(
            session,
            data=data,
            event_created_at=event_created_at,
            now=now,
        )
    elif event_type == "invoice.payment_failed":
        _apply_invoice_event(
            session,
            data=data,
            failed=True,
            event_created_at=event_created_at,
            now=now,
        )
    elif event_type == "invoice.paid":
        _apply_invoice_event(
            session,
            data=data,
            failed=False,
            event_created_at=event_created_at,
            now=now,
        )

    session.add(
        BachsWebhookEvent(
            event_id=event_id,
            event_type=event_type,
            organization_id=str(organization_id) if organization_id else None,
            event_created_at=event_created_at,
            processed_at=now,
        )
    )
    try:
        session.commit()
    except IntegrityError:
        # Handle concurrent duplicate deliveries cleanly without returning 5xx.
        session.rollback()
        existing_after_conflict = session.scalar(
            select(BachsWebhookEvent).where(BachsWebhookEvent.event_id == event_id)
        )
        if existing_after_conflict is not None:
            return WebhookResult(
                status="duplicate",
                event_id=event_id,
                event_type=event_type,
            )
        raise

    return WebhookResult(
        status="processed",
        event_id=event_id,
        event_type=event_type,
    )


def _apply_subscription_event(
    session: Session,
    *,
    data: dict[str, Any],
    event_created_at: datetime | None,
    now: datetime,
) -> None:
    subscription_id = str(data.get("subscription_id") or data.get("id") or "").strip()
    if not subscription_id:
        return

    customer_obj = _extract_dict(data.get("customer"))
    customer_id = str(
        customer_obj.get("customer_id") or data.get("customer_id") or ""
    ).strip()
    customer_email = str(customer_obj.get("email") or "").strip() or None
    metadata = _extract_dict(data.get("metadata"))

    user = _resolve_webhook_user(
        session,
        metadata=metadata,
        subscription_id=subscription_id,
        customer_id=customer_id or None,
        customer_email=customer_email,
    )
    if user is None:
        logger.warning(
            "Bachs webhook subscription_id=%s could not be matched to a local user",
            subscription_id,
        )
        return

    if customer_id and not user.bachs_customer_id:
        user.bachs_customer_id = customer_id
        user.updated_at = now

    existing_stmt = select(Subscription).where(
        Subscription.bachs_subscription_id == subscription_id
    )
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        existing_stmt = existing_stmt.with_for_update()
    record = session.scalar(existing_stmt)

    # Guard against out-of-order deliveries: never overwrite newer state with older.
    if (
        record is not None
        and record.last_event_created_at is not None
        and event_created_at is not None
        and _as_utc(record.last_event_created_at) is not None
        and _as_utc(record.last_event_created_at) > event_created_at  # type: ignore[operator]
    ):
        return

    product_id = str(data.get("product_id") or "").strip()
    status = str(data.get("status") or "").strip().lower()
    currency = str(data.get("currency") or "USD").strip().upper()
    amount = str(data["amount"]) if data.get("amount") is not None else None
    billing_cycle = _extract_dict(data.get("billing_cycle"))
    billing_interval = (
        str(billing_cycle["interval"]) if billing_cycle.get("interval") else None
    )
    billing_frequency = (
        int(billing_cycle["frequency"])
        if billing_cycle.get("frequency") is not None
        else None
    )
    plan_code = _resolve_plan_code(product_id, billing_interval)

    current_period_start = _parse_iso_datetime(data.get("current_period_start"))
    current_period_end = _parse_iso_datetime(data.get("current_period_end"))
    next_billed_at = _parse_iso_datetime(data.get("next_billed_at"))
    trial_end = _parse_iso_datetime(data.get("trial_end"))
    cancel_at_period_end = bool(data.get("cancel_at_period_end", False))
    canceled_at = _parse_iso_datetime(data.get("canceled_at"))

    if record is None:
        record = Subscription(
            user_id=user.id,
            bachs_subscription_id=subscription_id,
            bachs_customer_id=customer_id or (user.bachs_customer_id or ""),
            bachs_product_id=product_id,
            plan_code=plan_code,
            status=status,
            currency=currency,
            amount=amount,
            billing_interval=billing_interval,
            billing_frequency=billing_frequency,
            current_period_start=current_period_start,
            current_period_end=current_period_end,
            next_billed_at=next_billed_at,
            trial_end=trial_end,
            cancel_at_period_end=cancel_at_period_end,
            canceled_at=canceled_at,
            last_payment_failed_at=None,
            last_event_created_at=event_created_at or now,
            created_at=now,
            updated_at=now,
        )
        session.add(record)
    else:
        record.bachs_customer_id = customer_id or record.bachs_customer_id
        record.bachs_product_id = product_id or record.bachs_product_id
        record.plan_code = plan_code
        record.status = status
        record.currency = currency
        record.amount = amount
        record.billing_interval = billing_interval
        record.billing_frequency = billing_frequency
        record.current_period_start = current_period_start
        record.current_period_end = current_period_end
        record.next_billed_at = next_billed_at
        record.trial_end = trial_end
        record.cancel_at_period_end = cancel_at_period_end
        record.canceled_at = canceled_at
        if status == "active":
            record.last_payment_failed_at = None
        record.last_event_created_at = event_created_at or now
        record.updated_at = now


def _apply_invoice_event(
    session: Session,
    *,
    data: dict[str, Any],
    failed: bool,
    event_created_at: datetime | None,
    now: datetime,
) -> None:
    subscription_id = str(data.get("subscription_id") or "").strip()
    customer_obj = _extract_dict(data.get("customer"))
    customer_id = str(
        customer_obj.get("customer_id") or data.get("customer_id") or ""
    ).strip()

    record: Subscription | None = None
    if subscription_id:
        record = session.scalar(
            select(Subscription).where(
                Subscription.bachs_subscription_id == subscription_id
            )
        )
    if record is None and customer_id:
        record = session.scalar(
            select(Subscription)
            .where(Subscription.bachs_customer_id == customer_id)
            .order_by(desc(Subscription.updated_at))
        )
    if record is None:
        return

    if failed:
        record.last_payment_failed_at = event_created_at or now
    else:
        record.last_payment_failed_at = None
    record.updated_at = now
