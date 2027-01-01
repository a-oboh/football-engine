"""System health and dataset catalogue routes (/api/v1)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from football_analytics.api.dependencies import DbSessionDep
from football_analytics.api.metadata import (
    MODEL_ID,
    get_active_model_metadata,
    list_registered_model_metadata,
)
from football_analytics.api.schemas import (
    CompetitionItemResponse,
    ErrorResponse,
    HealthResponse,
    ModelMetadataResponse,
    OverviewResponse,
    TeamsResponse,
)
from football_analytics.core.time import utc_now
from football_analytics.db.repository import FootballRepository
from football_analytics.ingestion.live_sync import (
    get_primary_sync_provider,
    is_api_football_configured,
    is_football_data_configured,
)

router = APIRouter(prefix="/api/v1")


@router.get(
    "/health",
    response_model=HealthResponse,
    tags=["System"],
    summary="Check service and database health",
    response_description=(
        "Current health status of the API server and database connection."
    ),
)
def health(session: DbSessionDep) -> HealthResponse:
    """Verify API liveness, SQL database connectivity, and provider setup."""
    db_status: Literal["connected", "unavailable"] = "connected"
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        db_status = "unavailable"
    return HealthResponse(
        status="ok" if db_status == "connected" else "degraded",
        database=db_status,
        model_version=MODEL_ID,
        api_football_configured=is_api_football_configured(),
        football_data_configured=is_football_data_configured(),
        primary_sync_provider=get_primary_sync_provider(),
        timestamp=utc_now(),
    )


@router.get(
    "/models",
    response_model=list[ModelMetadataResponse],
    tags=["Catalogue"],
    summary="List available forecasting models",
    response_description=(
        "List of registered forecasting models and their specifications."
    ),
)
def list_models() -> list[ModelMetadataResponse]:
    """Return metadata, hyperparameters, assumptions, limitations, and
    data-leakage policy for all registered forecasting models.
    """
    return list_registered_model_metadata()


@router.get(
    "/overview",
    response_model=OverviewResponse,
    tags=["Catalogue"],
    summary="Get dataset corpus overview and active model metadata",
    response_description=(
        "Aggregate counts across matches, competitions, seasons, teams, and odds."
    ),
    responses={
        503: {
            "model": ErrorResponse,
            "description": "Database is temporarily unavailable.",
        }
    },
)
def overview(session: DbSessionDep) -> OverviewResponse:
    """Return summary statistics of the ingested match database,
    available competitions/seasons, and active model specification.
    """
    try:
        stats = FootballRepository(session).get_overview_stats()
    except SQLAlchemyError as error:
        raise HTTPException(
            status_code=503,
            detail="Database is temporarily unavailable",
        ) from error

    return OverviewResponse(
        total_matches=int(stats["total_matches"]),  # type: ignore[arg-type]
        total_competitions=int(stats["total_competitions"]),  # type: ignore[arg-type]
        total_seasons=int(stats["total_seasons"]),  # type: ignore[arg-type]
        total_teams=int(stats["total_teams"]),  # type: ignore[arg-type]
        total_odds=int(stats["total_odds"]),  # type: ignore[arg-type]
        upcoming_fixtures=int(stats["upcoming_fixtures"]),  # type: ignore[arg-type]
        earliest_match_date=stats["earliest_match_date"],  # type: ignore[arg-type]
        latest_match_date=stats["latest_match_date"],  # type: ignore[arg-type]
        competitions=[
            CompetitionItemResponse.model_validate(comp)
            for comp in stats["competitions"]  # type: ignore[union-attr]
        ],
        active_model=get_active_model_metadata(),
        api_football_configured=is_api_football_configured(),
        football_data_configured=is_football_data_configured(),
        primary_sync_provider=get_primary_sync_provider(),
    )


@router.get(
    "/competitions",
    response_model=list[CompetitionItemResponse],
    tags=["Catalogue"],
    summary="List competitions and seasons available for prediction",
    response_description=(
        "Catalogue of competitions with their ingested seasons and match counts."
    ),
    responses={
        503: {
            "model": ErrorResponse,
            "description": "Prediction catalogue is temporarily unavailable.",
        }
    },
)
def list_competitions(
    session: DbSessionDep,
) -> list[CompetitionItemResponse]:
    """List all competitions in the database along with their available
    season identifiers, completed match counts, and league mappings.
    """
    try:
        catalogue = FootballRepository(session).get_prediction_competitions()
    except SQLAlchemyError as error:
        raise HTTPException(
            status_code=503,
            detail="Prediction catalogue is temporarily unavailable",
        ) from error

    return [
        CompetitionItemResponse(
            code=item.code,
            name=item.name,
            seasons=list(item.seasons),
            match_count=item.match_count,
            api_football_id=item.api_football_id,
            football_data_code=item.football_data_code,
            country=item.country,
            logo_url=item.logo_url,
        )
        for item in catalogue
    ]


@router.get(
    "/teams",
    response_model=TeamsResponse,
    tags=["Catalogue"],
    summary="List teams in a competition and season window",
    response_description="Alphabetically sorted list of canonical team names.",
    responses={
        400: {
            "model": ErrorResponse,
            "description": "Invalid competition code or season names.",
        }
    },
)
def list_teams(
    competition_code: Annotated[
        str,
        Query(
            min_length=1,
            description="Competition code to query (e.g. 'EPL').",
            examples=["EPL"],
        ),
    ],
    season: Annotated[
        list[str],
        Query(
            min_length=1,
            description=(
                "One or more season identifiers to collect teams from "
                "(repeat `season=...` for multiple seasons)."
            ),
            examples=[["2024-25", "2025-26"]],
        ),
    ],
    session: DbSessionDep,
) -> TeamsResponse:
    """Return all canonical team names that have appeared in completed
    matches for the given `competition_code` and `season` window.
    """
    try:
        teams = FootballRepository(session).get_team_names(
            competition_code=competition_code,
            season_names=season,
        )
    except (SQLAlchemyError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    return TeamsResponse(
        competition_code=competition_code,
        seasons=season,
        teams=teams,
    )
