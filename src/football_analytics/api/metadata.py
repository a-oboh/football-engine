"""OpenAPI metadata and model catalog sourced from the analytics ModelRegistry."""

from __future__ import annotations

from football_analytics.analytics.domain.types import ModelSpec
from football_analytics.analytics.models import (
    SEQUENTIAL_POISSON_ID,
    default_registry,
)
from football_analytics.api.schemas import ModelMetadataResponse

MODEL_ID = SEQUENTIAL_POISSON_ID

OPENAPI_TAGS = [
    {
        "name": "System",
        "description": (
            "Service health, database connectivity, and active model status."
        ),
    },
    {
        "name": "Catalogue",
        "description": (
            "Discover available forecasting models, dataset corpus summary, "
            "competitions, seasons, and canonical team lists."
        ),
    },
    {
        "name": "Explorer",
        "description": (
            "Browse and filter historical completed matches, full-time team "
            "statistics, bookmaker odds quotes, and upcoming scheduled fixtures."
        ),
    },
    {
        "name": "Predictions",
        "description": (
            "Generate and retrieve explainable Sequential Poisson match predictions "
            "across `hypothetical`, `historical` (walk-forward replay), and "
            "`upcoming` modes."
        ),
    },
    {
        "name": "Evaluations",
        "description": (
            "Run and retrieve chronological walk-forward backtest evaluations with "
            "log-loss, Brier score, 10-bin calibration curves, and bookmaker "
            "benchmarks."
        ),
    },
    {
        "name": "Live API Sync",
        "description": (
            "Inspect live synchronization status, supported league mappings, and "
            "trigger fixture ingestion from football-data.org (primary) with "
            "optional api-football.com fallback."
        ),
    },
    {
        "name": "Feedback",
        "description": (
            "Capture public beta league requests, feature ideas, and waitlist "
            "signups."
        ),
    },
    {
        "name": "Authentication",
        "description": (
            "User registration, email/password login, session management, and "
            "gated Google OAuth 2.0."
        ),
    },
    {
        "name": "Billing",
        "description": (
            "Subscription plans, Bachs hosted checkout, Customer Portal, and "
            "verified webhook fulfillment."
        ),
    },
]


def model_spec_to_schema(spec: ModelSpec) -> ModelMetadataResponse:
    """Convert an analytics ModelSpec into its API response DTO."""
    return ModelMetadataResponse(
        id=spec.id,
        name=spec.name,
        version=spec.version,
        family=spec.family,
        description=spec.description,
        parameters=dict(spec.parameters),
        assumptions=list(spec.assumptions),
        limitations=list(spec.limitations),
        data_leakage_policy=spec.data_leakage_policy,
    )


def get_active_model_metadata() -> ModelMetadataResponse:
    """Return metadata for the default registered forecasting model."""
    return model_spec_to_schema(default_registry.get_spec())


def list_registered_model_metadata() -> list[ModelMetadataResponse]:
    """Return metadata for every model registered in the analytics engine."""
    return [model_spec_to_schema(spec) for spec in default_registry.list_specs()]
