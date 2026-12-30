"""System, health, catalogue, and error API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ErrorResponse(BaseModel):
    """Standard error payload returned by FastAPI HTTPExceptions."""

    detail: str = Field(
        ...,
        description="Human-readable explanation of the error.",
        examples=["Historical match 99999 not found"],
    )


class HealthResponse(BaseModel):
    """Service health, database connectivity, and external provider status."""

    status: Literal["ok", "degraded"] = Field(
        ...,
        description=(
            "Overall service health ('ok' when database is reachable, "
            "'degraded' otherwise)."
        ),
        examples=["ok"],
    )
    database: Literal["connected", "unavailable"] = Field(
        ...,
        description="Connectivity status of the primary SQL database.",
        examples=["connected"],
    )
    model_version: str = Field(
        ...,
        description="Identifier of the active forecasting model.",
        examples=["sequential-poisson-v1"],
    )
    api_football_configured: bool = Field(
        ...,
        description=(
            "Whether an API_FOOTBALL_KEY environment variable is configured "
            "for live sync fallback."
        ),
        examples=[True],
    )
    football_data_configured: bool = Field(
        default=False,
        description=(
            "Whether a FOOTBALL_DATA_API_KEY environment variable is configured "
            "for primary live sync via football-data.org (v4)."
        ),
        examples=[True],
    )
    primary_sync_provider: Literal["football-data", "api-football", "none"] = Field(
        default="none",
        description="Active primary live synchronization provider.",
        examples=["football-data"],
    )
    timestamp: datetime = Field(
        ...,
        description="UTC timestamp when the health check was evaluated.",
    )


class CompetitionItemResponse(BaseModel):
    """Summary of an ingested football competition and its available seasons."""

    code: str = Field(
        ...,
        description=(
            "Short competition code used across API requests (e.g. 'EPL' or 'E0')."
        ),
        examples=["EPL"],
    )
    name: str = Field(
        ...,
        description="Display name of the competition.",
        examples=["Premier League"],
    )
    seasons: list[str] = Field(
        ...,
        description="Chronologically ordered list of available season identifiers.",
        examples=[["2023-24", "2024-25", "2025-26"]],
    )
    match_count: int = Field(
        default=0,
        description="Total number of completed matches stored for this competition.",
        examples=[1140],
    )
    api_football_id: int | None = Field(
        default=None,
        description="Corresponding league ID on api-football.com (v3), if mapped.",
        examples=[39],
    )
    football_data_code: str | None = Field(
        default=None,
        description="Corresponding competition code on football-data.org (v4), if mapped.",
        examples=["PL"],
    )
    country: str | None = Field(
        default=None,
        description="Country or confederation hosting the competition.",
        examples=["England"],
    )
    logo_url: str | None = Field(
        default=None,
        description="Optional URL to the competition crest or logo.",
    )


class ModelMetadataResponse(BaseModel):
    """Specification, parameters, assumptions, and leakage policy of a model."""

    id: str = Field(
        ...,
        description="Unique slug identifying the model version.",
        examples=["sequential-poisson-v1"],
    )
    name: str = Field(
        ...,
        description="Human-readable model name.",
        examples=["Sequential Independent Poisson Baseline"],
    )
    version: str = Field(
        ...,
        description="Semantic version string of the model implementation.",
        examples=["1.0.0"],
    )
    family: str = Field(
        ...,
        description="Statistical model family.",
        examples=["Poisson / Venue-Conditioned Rate Multiplier"],
    )
    description: str = Field(
        ...,
        description=(
            "High-level summary of how the model estimates goal expectations."
        ),
    )
    parameters: dict[str, float | int] = Field(
        ...,
        description="Default model hyperparameters and prior baseline values.",
        examples=[
            {
                "initial_home_goals": 1.5,
                "initial_away_goals": 1.2,
                "default_max_goals": 10,
                "neutral_strength_multiplier": 1.0,
            }
        ],
    )
    assumptions: list[str] = Field(
        ...,
        description="Key statistical and structural assumptions made by the model.",
    )
    limitations: list[str] = Field(
        ...,
        description="Known modeling limitations and out-of-scope factors.",
    )
    data_leakage_policy: str = Field(
        ...,
        description=(
            "Guarantee describing how future data leakage is prevented "
            "during backtests."
        ),
    )


class OverviewResponse(BaseModel):
    """High-level summary of the ingested dataset corpus and active model."""

    total_matches: int = Field(
        ...,
        description=(
            "Total completed matches stored across all competitions and seasons."
        ),
        examples=[1140],
    )
    total_competitions: int = Field(
        ...,
        description="Number of distinct competitions in the database.",
        examples=[1],
    )
    total_seasons: int = Field(
        ...,
        description="Number of distinct competition-seasons in the database.",
        examples=[3],
    )
    total_teams: int = Field(
        ...,
        description="Number of canonical teams stored in the database.",
        examples=[24],
    )
    total_odds: int = Field(
        ...,
        description=(
            "Total bookmaker odds records stored across completed and "
            "scheduled matches."
        ),
        examples=[3420],
    )
    upcoming_fixtures: int = Field(
        ...,
        description=(
            "Number of scheduled unplayed fixtures synced from api-football.com."
        ),
        examples=[10],
    )
    earliest_match_date: str | None = Field(
        default=None,
        description=(
            "ISO date (YYYY-MM-DD) of the oldest completed match in the corpus."
        ),
        examples=["2023-08-11"],
    )
    latest_match_date: str | None = Field(
        default=None,
        description=(
            "ISO date (YYYY-MM-DD) of the most recent completed match in the corpus."
        ),
        examples=["2025-05-25"],
    )
    competitions: list[CompetitionItemResponse] = Field(
        ...,
        description=(
            "Per-competition breakdown of available seasons and match counts."
        ),
    )
    active_model: ModelMetadataResponse = Field(
        ...,
        description="Metadata for the default forecasting model.",
    )
    api_football_configured: bool = Field(
        ...,
        description=(
            "Whether live fixture/odds sync via api-football.com is configured."
        ),
        examples=[True],
    )
    football_data_configured: bool = Field(
        default=False,
        description=(
            "Whether primary live fixture sync via football-data.org is configured."
        ),
        examples=[True],
    )
    primary_sync_provider: Literal["football-data", "api-football", "none"] = Field(
        default="none",
        description="Active primary live synchronization provider.",
        examples=["football-data"],
    )


class TeamsResponse(BaseModel):
    """Canonical team names participating in the selected competition and seasons."""

    competition_code: str = Field(
        ...,
        description="Competition code queried.",
        examples=["EPL"],
    )
    seasons: list[str] = Field(
        ...,
        description="Season names included in the lookup.",
        examples=[["2024-25", "2025-26"]],
    )
    teams: list[str] = Field(
        ...,
        description="Alphabetically sorted list of canonical team names.",
        examples=[["Arsenal", "Chelsea", "Liverpool"]],
    )
