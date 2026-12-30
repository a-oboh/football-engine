"""Application runtime container holding API settings, limiters, caches, and helpers."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Literal

from fastapi import HTTPException, Response
from sqlalchemy.orm import Session

from football_analytics.api.schemas import ApiFootballAccountStatusSchema
from football_analytics.api.security import (
    SlidingWindowRateLimiter,
    current_client_ip,
    verify_admin_access,
)
from football_analytics.core.cache import BoundedLRUCache, TTLCache
from football_analytics.core.config import env_bool, env_int
from football_analytics.core.errors import error_detail
from football_analytics.ingestion.api_football import (
    ApiFootballClient,
    ApiFootballError,
)
from football_analytics.users import (
    AUTH_COOKIE_NAME,
    GOOGLE_STATE_COOKIE_NAME,
    AllocationExceededError,
    consume_user_allocation,
    get_auth_cookie_domain,
    get_auth_cookie_samesite,
    get_auth_cookie_secure,
    get_auth_secret_key,
    get_free_daily_evaluations_limit,
    get_free_daily_predictions_limit,
    get_user_latest_subscription,
    has_pro_access,
    is_auth_enforced,
    resolve_session_user,
    validate_production_auth_settings,
    validate_production_billing_settings,
)

CookieSameSite = Literal["lax", "strict", "none"]


def is_internal_details_enabled(override: bool | None = None) -> bool:
    if override is not None:
        return override
    return env_bool("SHOW_INTERNAL_DETAILS", default=False)


@dataclass
class ApiRuntime:
    """Explicit dependency container attached to `app.state.runtime`."""

    show_internal_details_override: bool | None
    internal_details_enabled: bool
    admin_api_key: str | None
    auth_enforced: bool
    auth_secret_key: str
    cookie_secure: bool
    cookie_samesite: CookieSameSite
    cookie_domain: str | None
    free_daily_predictions_limit: int
    free_daily_evaluations_limit: int
    evaluation_limiter: SlidingWindowRateLimiter
    prediction_limiter: SlidingWindowRateLimiter
    feedback_limiter: SlidingWindowRateLimiter
    auth_limiter: SlidingWindowRateLimiter
    bachs_client: object | None = None
    bachs_webhook_secret: str | None = None
    evaluation_cache: BoundedLRUCache[tuple[object, ...], dict[str, object]] = field(
        default_factory=lambda: BoundedLRUCache(max_size=64)
    )
    account_status_cache: TTLCache[str, ApiFootballAccountStatusSchema | None] = field(
        default_factory=lambda: TTLCache(ttl_seconds=60.0)
    )

    @classmethod
    def from_settings(
        cls,
        *,
        show_internal_details: bool | None = None,
        admin_api_key: str | None = None,
        evaluation_rate_limit: int | None = None,
        prediction_rate_limit: int | None = None,
        feedback_rate_limit: int | None = None,
        auth_enforced: bool | None = None,
        auth_secret_key: str | None = None,
        auth_cookie_secure: bool | None = None,
        auth_cookie_samesite: CookieSameSite | None = None,
        auth_cookie_domain: str | None = None,
        free_daily_predictions_limit: int | None = None,
        free_daily_evaluations_limit: int | None = None,
        auth_rate_limit: int | None = None,
        bachs_client: object | None = None,
        bachs_webhook_secret: str | None = None,
    ) -> ApiRuntime:
        internal_enabled = is_internal_details_enabled(show_internal_details)
        enforced = is_auth_enforced(auth_enforced)
        secret = get_auth_secret_key(auth_secret_key)
        cookie_secure = get_auth_cookie_secure(auth_cookie_secure)
        cookie_samesite = get_auth_cookie_samesite(auth_cookie_samesite)
        cookie_domain = get_auth_cookie_domain(auth_cookie_domain)

        validate_production_auth_settings(
            secret,
            cookie_secure=cookie_secure,
            cookie_samesite=cookie_samesite,
        )
        validate_production_billing_settings()

        return cls(
            show_internal_details_override=show_internal_details,
            internal_details_enabled=internal_enabled,
            admin_api_key=admin_api_key,
            auth_enforced=enforced,
            auth_secret_key=secret,
            cookie_secure=cookie_secure,
            cookie_samesite=cookie_samesite,
            cookie_domain=cookie_domain,
            free_daily_predictions_limit=get_free_daily_predictions_limit(
                free_daily_predictions_limit
            ),
            free_daily_evaluations_limit=get_free_daily_evaluations_limit(
                free_daily_evaluations_limit
            ),
            evaluation_limiter=SlidingWindowRateLimiter(
                max_requests=(
                    evaluation_rate_limit
                    if evaluation_rate_limit is not None
                    else env_int("EVALUATION_RATE_LIMIT_PER_MIN", 6, minimum=1)
                ),
                window_seconds=60.0,
            ),
            prediction_limiter=SlidingWindowRateLimiter(
                max_requests=(
                    prediction_rate_limit
                    if prediction_rate_limit is not None
                    else env_int("PREDICTION_RATE_LIMIT_PER_MIN", 60, minimum=1)
                ),
                window_seconds=60.0,
            ),
            feedback_limiter=SlidingWindowRateLimiter(
                max_requests=(
                    feedback_rate_limit
                    if feedback_rate_limit is not None
                    else env_int("FEEDBACK_RATE_LIMIT_PER_MIN", 5, minimum=1)
                ),
                window_seconds=60.0,
            ),
            auth_limiter=SlidingWindowRateLimiter(
                max_requests=(
                    auth_rate_limit
                    if auth_rate_limit is not None
                    else env_int("AUTH_RATE_LIMIT_PER_MIN", 20, minimum=1)
                ),
                window_seconds=60.0,
            ),
            bachs_client=bachs_client,
            bachs_webhook_secret=bachs_webhook_secret,
        )

    # ------------------------------------------------------------------
    # Cookie helpers
    # ------------------------------------------------------------------

    def set_session_cookie(self, response: Response, raw_token: str) -> None:
        response.set_cookie(
            key=AUTH_COOKIE_NAME,
            value=raw_token,
            httponly=True,
            secure=self.cookie_secure,
            samesite=self.cookie_samesite,
            domain=self.cookie_domain,
            max_age=30 * 24 * 60 * 60,
            path="/",
        )

    def clear_session_cookie(self, response: Response) -> None:
        response.delete_cookie(
            key=AUTH_COOKIE_NAME,
            path="/",
            domain=self.cookie_domain,
            httponly=True,
            secure=self.cookie_secure,
            samesite=self.cookie_samesite,
        )

    def set_google_state_cookie(self, response: Response, state: str) -> None:
        response.set_cookie(
            key=GOOGLE_STATE_COOKIE_NAME,
            value=state,
            httponly=True,
            secure=self.cookie_secure,
            samesite="lax",
            domain=self.cookie_domain,
            max_age=600,
            path="/",
        )

    def clear_google_state_cookie(self, response: Response) -> None:
        response.delete_cookie(
            key=GOOGLE_STATE_COOKIE_NAME,
            path="/",
            domain=self.cookie_domain,
            httponly=True,
            secure=self.cookie_secure,
            samesite="lax",
        )

    # ------------------------------------------------------------------
    # Auth, quota, admin & rate-limit guards
    # ------------------------------------------------------------------

    def resolve_user(self, session: Session, session_token: str | None):
        return resolve_session_user(
            session,
            session_token,
            secret_key=self.auth_secret_key,
        )

    def require_user(self, session: Session, session_token: str | None):
        user = self.resolve_user(session, session_token)
        if user is None:
            raise HTTPException(
                status_code=401,
                detail=error_detail(
                    "AUTH_REQUIRED",
                    "Please sign in to continue.",
                ),
            )
        return user

    def enforce_user_allocation(
        self,
        session: Session,
        session_token: str | None,
        *,
        resource_type: Literal["prediction", "evaluation"],
    ) -> bool:
        """Enforce login + daily free allocation when AUTH_ENFORCED=true."""
        user = self.resolve_user(session, session_token)
        if user is None:
            if not self.auth_enforced:
                return False
            raise HTTPException(
                status_code=401,
                detail=error_detail(
                    "AUTH_REQUIRED",
                    "Sign in to run predictions and walk-forward evaluations.",
                ),
            )

        sub = get_user_latest_subscription(session, user.id)
        pro = has_pro_access(sub)
        limit = (
            self.free_daily_predictions_limit
            if resource_type == "prediction"
            else self.free_daily_evaluations_limit
        )
        try:
            consume_user_allocation(
                session,
                user,
                resource_type=resource_type,
                has_pro_access=pro,
                limit=limit,
            )
        except AllocationExceededError as err:
            raise HTTPException(
                status_code=402,
                detail=error_detail(
                    "QUOTA_EXCEEDED",
                    str(err),
                    resource=err.resource_type,
                    used=err.used,
                    limit=err.limit,
                    resets_at=err.resets_at.isoformat(),
                ),
            ) from err
        return True

    def enforce_rate_limit(
        self,
        limiter: SlidingWindowRateLimiter,
        action_label: str,
    ) -> None:
        allowed, retry_after = limiter.allow(current_client_ip.get())
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Too many {action_label} requests. "
                    f"Please wait {retry_after}s and try again."
                ),
                headers={"Retry-After": str(retry_after)},
            )

    def require_admin_access(
        self,
        *,
        x_admin_key: str | None = None,
        authorization: str | None = None,
    ) -> None:
        verify_admin_access(
            internal_details_enabled=is_internal_details_enabled(
                self.show_internal_details_override
            ),
            x_admin_key=x_admin_key,
            authorization=authorization,
            configured_admin_key=self.admin_api_key,
        )

    # ------------------------------------------------------------------
    # Cached provider quota helper
    # ------------------------------------------------------------------

    def get_cached_account_status(
        self,
        *,
        force_refresh: bool = False,
    ) -> ApiFootballAccountStatusSchema | None:
        if not os.getenv("API_FOOTBALL_KEY", "").strip():
            return None
        cache_key = "api_football_status"
        if not force_refresh:
            hit, cached = self.account_status_cache.get(cache_key)
            if hit:
                return cached
        try:
            live_status = ApiFootballClient().fetch_status()
            parsed: ApiFootballAccountStatusSchema | None = (
                ApiFootballAccountStatusSchema(
                    plan=live_status.plan,
                    active=live_status.active,
                    end=live_status.end,
                    requests_current=live_status.requests_current,
                    requests_limit_day=live_status.requests_limit_day,
                    requests_remaining=live_status.requests_remaining,
                )
            )
        except ApiFootballError:
            parsed = None
        self.account_status_cache.set(cache_key, parsed)
        return parsed

    def invalidate_account_status_cache(self) -> None:
        self.account_status_cache.invalidate("api_football_status")
