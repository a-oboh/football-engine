"""Historical match explorer and upcoming fixture routes (/api/v1)."""

from __future__ import annotations

import math
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query

from football_analytics.api.dependencies import DbSessionDep
from football_analytics.api.schemas import (
    ErrorResponse,
    MatchDetailResponse,
    MatchSummaryResponse,
    PaginatedMatchesResponse,
    ScheduledFixtureResponse,
)
from football_analytics.db.repository import FootballRepository

router = APIRouter(prefix="/api/v1", tags=["Explorer"])


@router.get(
    "/matches",
    response_model=PaginatedMatchesResponse,
    summary="Search and paginate historical completed matches",
    response_description=(
        "Paginated list of completed historical matches matching the filters."
    ),
)
def list_matches(
    session: DbSessionDep,
    competition_code: Annotated[
        str | None,
        Query(
            description="Optional competition code filter (e.g. 'EPL').",
            examples=["EPL"],
        ),
    ] = None,
    season: Annotated[
        str | None,
        Query(
            description="Optional season name filter (e.g. '2024-25').",
            examples=["2024-25"],
        ),
    ] = None,
    team: Annotated[
        str | None,
        Query(
            description=(
                "Optional substring or canonical team name filter "
                "(matches either home or away team)."
            ),
            examples=["Arsenal"],
        ),
    ] = None,
    result: Annotated[
        Literal["H", "D", "A"] | None,
        Query(
            description=(
                "Optional full-time 1X2 outcome filter "
                "('H' = home win, 'D' = draw, 'A' = away win)."
            ),
        ),
    ] = None,
    date_from: Annotated[
        date | None,
        Query(description="Inclusive start date filter (YYYY-MM-DD)."),
    ] = None,
    date_to: Annotated[
        date | None,
        Query(description="Inclusive end date filter (YYYY-MM-DD)."),
    ] = None,
    page: Annotated[
        int,
        Query(ge=1, description="1-based page number."),
    ] = 1,
    page_size: Annotated[
        int,
        Query(ge=5, le=100, description="Number of matches per page (5 to 100)."),
    ] = 25,
) -> PaginatedMatchesResponse:
    """Search completed matches with optional filters for competition,
    season, team name, full-time outcome, and date range.
    """
    offset = (page - 1) * page_size
    rows, total = FootballRepository(session).search_matches(
        competition_code=competition_code,
        season_name=season,
        team_name=team,
        result=result,
        date_from=date_from,
        date_to=date_to,
        limit=page_size,
        offset=offset,
    )
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return PaginatedMatchesResponse(
        items=[
            MatchSummaryResponse(
                id=r.id,
                competition_code=r.competition_code,
                competition_name=r.competition_name,
                season_name=r.season_name,
                match_date=r.match_date,
                kickoff_time=(
                    r.kickoff_time.strftime("%H:%M") if r.kickoff_time else None
                ),
                home_team=r.home_team,
                away_team=r.away_team,
                home_goals=r.home_goals,
                away_goals=r.away_goals,
                result=r.result,  # type: ignore[arg-type]
                home_half_time_goals=r.home_half_time_goals,
                away_half_time_goals=r.away_half_time_goals,
                half_time_result=r.half_time_result,
                referee_name=r.referee_name,
                has_statistics=r.has_statistics,
                odds_count=r.odds_count,
            )
            for r in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get(
    "/matches/{match_id}",
    response_model=MatchDetailResponse,
    summary="Get full match details, team statistics, and bookmaker odds",
    response_description=(
        "Detailed match record with optional team statistics and bookmaker odds."
    ),
    responses={
        404: {
            "model": ErrorResponse,
            "description": "Match with the specified ID was not found.",
        }
    },
)
def get_match(
    match_id: Annotated[
        int,
        Path(
            description="Internal database ID of the completed match.",
            examples=[1],
        ),
    ],
    session: DbSessionDep,
) -> MatchDetailResponse:
    """Retrieve a single completed match by ID, including half-time and
    full-time scorelines, referee, match statistics, and bookmaker odds.
    """
    detail = FootballRepository(session).get_match_detail(match_id)
    if detail is None:
        raise HTTPException(
            status_code=404,
            detail=f"Match {match_id} not found",
        )
    kickoff = detail.get("kickoff_time")
    detail["kickoff_time"] = (
        kickoff.strftime("%H:%M") if hasattr(kickoff, "strftime") else None
    )
    return MatchDetailResponse.model_validate(detail)


@router.get(
    "/fixtures/upcoming",
    response_model=list[ScheduledFixtureResponse],
    summary="List upcoming scheduled fixtures",
    response_description="Chronological list of upcoming unplayed fixtures.",
)
def list_upcoming_fixtures(
    session: DbSessionDep,
    competition_code: Annotated[
        str | None,
        Query(
            description="Optional competition code filter (e.g. 'EPL').",
            examples=["EPL"],
        ),
    ] = None,
    season: Annotated[
        str | None,
        Query(
            description="Optional season identifier filter (e.g. '2025-26').",
            examples=["2025-26"],
        ),
    ] = None,
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=200,
            description=(
                "Maximum number of scheduled fixtures to return (1 to 200)."
            ),
        ),
    ] = 50,
) -> list[ScheduledFixtureResponse]:
    """List upcoming unplayed fixtures synchronized from live providers,
    ordered by scheduled kickoff date.
    """
    rows = FootballRepository(session).list_scheduled_fixtures(
        competition_code=competition_code,
        season_name=season,
        include_completed=False,
        limit=limit,
    )
    return [
        ScheduledFixtureResponse(
            id=r.id,
            api_football_fixture_id=r.api_football_fixture_id,
            football_data_match_id=r.football_data_match_id,
            competition_code=r.competition_code,
            competition_name=r.competition_name,
            season_name=r.season_name,
            home_team=r.home_team,
            away_team=r.away_team,
            home_team_logo=r.home_team_logo,
            away_team_logo=r.away_team_logo,
            match_date=r.match_date,
            kickoff_time=(
                r.kickoff_time.strftime("%H:%M") if r.kickoff_time else None
            ),
            venue_name=r.venue_name,
            round_name=r.round_name,
            referee_name=r.referee_name,
            status_short=r.status_short,
            completed_match_id=r.completed_match_id,
            last_synced_at=r.last_synced_at,
            odds_count=r.odds_count,
        )
        for r in rows
    ]
