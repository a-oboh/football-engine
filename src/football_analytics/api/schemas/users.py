"""Authentication, user profile, quota, and Bachs billing schemas."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    """Create a new user account with username, email, and password."""

    username: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description=(
            "Unique username matching `^[a-z0-9](?:[a-z0-9_-]{1,28}[a-z0-9])$` "
            "(3–30 chars; letters, numbers, underscores, or hyphens; must start "
            "and end with a letter or number)."
        ),
        examples=["alex_quant"],
    )
    email: str = Field(
        ...,
        min_length=5,
        max_length=255,
        description="User email address.",
        examples=["analyst@example.com"],
    )
    name: str = Field(
        ...,
        min_length=2,
        max_length=120,
        description="Display name.",
        examples=["Alex Morgan"],
    )
    password: str = Field(
        ...,
        min_length=8,
        max_length=128,
        description="Account password (minimum 8 characters).",
    )


class LoginRequest(BaseModel):
    """Authenticate an existing account with email and password."""

    email: str = Field(
        ...,
        min_length=5,
        max_length=255,
        description="Registered email address.",
        examples=["analyst@example.com"],
    )
    password: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Account password.",
    )


class UsernameAvailabilityResponse(BaseModel):
    """Format validation and database availability result for a candidate username."""

    username: str
    valid: bool
    available: bool
    reason: str | None = None


class UserProfileSchema(BaseModel):
    """Public profile of the signed-in user."""

    id: int
    username: str
    email: str
    name: str
    role: str
    tier: Literal["free", "pro"]
    has_pro_access: bool
    has_google_linked: bool
    created_at: datetime


class SubscriptionSummarySchema(BaseModel):
    """Current Bachs subscription record linked to the signed-in user."""

    subscription_id: str
    plan_code: str
    product_id: str
    status: str
    currency: str
    amount: str | None = None
    billing_interval: str | None = None
    billing_frequency: int | None = None
    current_period_start: datetime | None = None
    current_period_end: datetime | None = None
    next_billed_at: datetime | None = None
    trial_end: datetime | None = None
    cancel_at_period_end: bool = False
    canceled_at: datetime | None = None
    last_payment_failed_at: datetime | None = None


class DailyUsageSchema(BaseModel):
    """Signed-in user's UTC daily allocation usage and limits."""

    usage_date: date
    resets_at: datetime
    unlimited: bool
    predictions_used: int
    predictions_limit: int | None = None
    predictions_remaining: int | None = None
    evaluations_used: int
    evaluations_limit: int | None = None
    evaluations_remaining: int | None = None


class AuthSessionResponse(BaseModel):
    """Authentication, quota, and feature flag state for the current session."""

    authenticated: bool
    user: UserProfileSchema | None = None
    subscription: SubscriptionSummarySchema | None = None
    usage: DailyUsageSchema | None = None
    needs_payment_update: bool = False
    can_open_portal: bool = False
    auth_enforced: bool = False
    google_auth_enabled: bool = False
    billing_configured: bool = False
    free_daily_predictions_limit: int = 10
    free_daily_evaluations_limit: int = 2


class LogoutResponse(BaseModel):
    """Confirmation returned after clearing the active session cookie."""

    status: Literal["logged_out"] = "logged_out"


class BillingPlanSchema(BaseModel):
    """Server-owned Pro subscription plan definition."""

    plan_key: Literal["monthly", "yearly"]
    name: str
    description: str
    currency: str
    amount: str
    interval: Literal["month", "year"]
    frequency: int
    savings_badge: str | None = None


class BillingPlansResponse(BaseModel):
    """Available subscription plans and free-tier daily allocation limits."""

    billing_configured: bool
    free_daily_predictions_limit: int
    free_daily_evaluations_limit: int
    plans: list[BillingPlanSchema]


class BillingStatusResponse(BaseModel):
    """Detailed subscription access and billing state for the signed-in user."""

    tier: Literal["free", "pro"]
    has_pro_access: bool
    needs_payment_update: bool
    can_open_portal: bool
    subscription: SubscriptionSummarySchema | None = None
    usage: DailyUsageSchema


class CheckoutSessionRequest(BaseModel):
    """Request to start a Bachs hosted checkout for a server-defined plan."""

    plan: Literal["monthly", "yearly"] = Field(
        ...,
        description="Selected Pro billing cadence ('monthly' or 'yearly').",
        examples=["monthly"],
    )


class CheckoutSessionResponse(BaseModel):
    """Hosted Bachs checkout or Customer Portal redirect URL."""

    action: Literal["checkout", "portal"]
    url: str
    checkout_id: str | None = None
    reused: bool = False


class PortalSessionResponse(BaseModel):
    """Short-lived Bachs Customer Portal URL for managing billing."""

    url: str


class WebhookAckResponse(BaseModel):
    """Acknowledgement returned to Bachs after processing a verified webhook."""

    status: Literal["processed", "duplicate", "ignored"]
    event_id: str
    event_type: str
