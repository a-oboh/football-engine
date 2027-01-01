"""FastAPI application factory for the Football Engine Lab API (/api/v1)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from football_analytics.api.dependencies import DbSessionDep
from football_analytics.api.metadata import (
    MODEL_ID,
    OPENAPI_TAGS,
    get_active_model_metadata,
)
from football_analytics.api.middleware import request_context_and_logging_middleware
from football_analytics.api.routers import ALL_ROUTERS
from football_analytics.api.runtime import ApiRuntime
from football_analytics.core.config import env_csv
from football_analytics.core.logging import configure_logging, get_logger
from football_analytics.ingestion.scheduler import BackgroundSyncScheduler

logger = get_logger(__name__)

_DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
)


def create_app(
    *,
    show_internal_details: bool | None = None,
    admin_api_key: str | None = None,
    evaluation_rate_limit: int | None = None,
    prediction_rate_limit: int | None = None,
    feedback_rate_limit: int | None = None,
    auth_enforced: bool | None = None,
    auth_secret_key: str | None = None,
    auth_cookie_secure: bool | None = None,
    auth_cookie_samesite: Literal["lax", "strict", "none"] | None = None,
    auth_cookie_domain: str | None = None,
    free_daily_predictions_limit: int | None = None,
    free_daily_evaluations_limit: int | None = None,
    auth_rate_limit: int | None = None,
    bachs_client: object | None = None,
    bachs_webhook_secret: str | None = None,
    enable_background_scheduler: bool | None = None,
) -> FastAPI:
    """Create and configure the Football Engine Lab FastAPI application."""
    configure_logging()

    runtime = ApiRuntime.from_settings(
        show_internal_details=show_internal_details,
        admin_api_key=admin_api_key,
        evaluation_rate_limit=evaluation_rate_limit,
        prediction_rate_limit=prediction_rate_limit,
        feedback_rate_limit=feedback_rate_limit,
        auth_enforced=auth_enforced,
        auth_secret_key=auth_secret_key,
        auth_cookie_secure=auth_cookie_secure,
        auth_cookie_samesite=auth_cookie_samesite,
        auth_cookie_domain=auth_cookie_domain,
        free_daily_predictions_limit=free_daily_predictions_limit,
        free_daily_evaluations_limit=free_daily_evaluations_limit,
        auth_rate_limit=auth_rate_limit,
        bachs_client=bachs_client,
        bachs_webhook_secret=bachs_webhook_secret,
    )

    scheduler = BackgroundSyncScheduler(
        api_sync_enabled=False if enable_background_scheduler is False else None,
        csv_sync_enabled=False if enable_background_scheduler is False else None,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        logger.info(
            "Starting Football Engine Lab API (model=%s, internal_docs=%s)",
            MODEL_ID,
            runtime.internal_details_enabled,
        )
        await scheduler.start()
        try:
            yield
        finally:
            await scheduler.stop()
            logger.info("Stopped Football Engine Lab API")

    app = FastAPI(
        title="Football Engine Lab API",
        version="1.0.0",
        lifespan=lifespan,
        summary=(
            "Quantitative football match analytics, explainable Poisson "
            "forecasting, and walk-forward backtesting API."
        ),
        description=(
            "REST API (`/api/v1`) for exploring historical football match data, "
            "generating explainable **Sequential Independent Poisson** predictions, "
            "running chronological walk-forward backtests against bookmaker "
            "benchmarks, and synchronizing live fixtures."
        ),
        openapi_tags=OPENAPI_TAGS,
        docs_url="/docs" if runtime.internal_details_enabled else None,
        redoc_url="/redoc" if runtime.internal_details_enabled else None,
        openapi_url="/openapi.json" if runtime.internal_details_enabled else None,
    )

    app.state.runtime = runtime

    allowed_origins = env_csv("CORS_ORIGINS", default=_DEFAULT_CORS_ORIGINS)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.middleware("http")(request_context_and_logging_middleware)

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


__all__ = [
    "DbSessionDep",
    "MODEL_ID",
    "OPENAPI_TAGS",
    "create_app",
    "get_active_model_metadata",
]
