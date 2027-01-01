"""Historical match explorer and upcoming fixture schemas."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class MatchSummaryResponse(BaseModel):
    """Compact summary of a completed historical match for paginated table views."""

    id: int = Field(
        ...,
        description="Internal database ID of the match.",
        examples=[42],
    )
    competition_code: str = Field(
        ...,
        description="Competition code.",
        examples=["EPL"],
    )
    competition_name: str = Field(
        ...,
        description="Competition display name.",
        examples=["Premier League"],
    )
    season_name: str = Field(
        ...,
        description="Season identifier.",
        examples=["2024-25"],
    )
    match_date: date = Field(
        ...,
        description="Match date (YYYY-MM-DD).",
        examples=["2024-09-01"],
    )
    kickoff_time: str | None = Field(
        default=None,
        description="Kickoff time formatted as HH:MM (24-hour), if available.",
        examples=["16:30"],
    )
    home_team: str = Field(
        ...,
        description="Canonical name of the home team.",
        examples=["Arsenal"],
    )
    away_team: str = Field(
        ...,
        description="Canonical name of the away team.",
        examples=["Chelsea"],
    )
    home_goals: int = Field(
        ...,
        description="Full-time goals scored by the home team (FTHG).",
        examples=[3],
    )
    away_goals: int = Field(
        ...,
        description="Full-time goals scored by the away team (FTAG).",
        examples=[1],
    )
    result: Literal["H", "D", "A"] = Field(
        ...,
        description=(
            "Full-time 1X2 outcome ('H' = home win, 'D' = draw, 'A' = away win)."
        ),
        examples=["H"],
    )
    home_half_time_goals: int | None = Field(
        default=None,
        description="Half-time goals scored by the home team (HTHG), if recorded.",
        examples=[2],
    )
    away_half_time_goals: int | None = Field(
        default=None,
        description="Half-time goals scored by the away team (HTAG), if recorded.",
        examples=[0],
    )
    half_time_result: str | None = Field(
        default=None,
        description="Half-time outcome ('H', 'D', or 'A'), if recorded.",
        examples=["H"],
    )
    referee_name: str | None = Field(
        default=None,
        description="Match referee name, if recorded.",
        examples=["Michael Oliver"],
    )
    has_statistics: bool = Field(
        ...,
        description=(
            "Whether team match statistics (shots, corners, cards) are available."
        ),
        examples=[True],
    )
    odds_count: int = Field(
        ...,
        description="Number of bookmaker odds entries stored for this match.",
        examples=[3],
    )


class PaginatedMatchesResponse(BaseModel):
    """Paginated list of completed historical matches."""

    items: list[MatchSummaryResponse] = Field(
        ...,
        description="Matches on the current page.",
    )
    total: int = Field(
        ...,
        description="Total matches matching the filter criteria.",
        examples=[380],
    )
    page: int = Field(
        ...,
        description="Current 1-based page number.",
        examples=[1],
    )
    page_size: int = Field(
        ...,
        description="Maximum number of items per page.",
        examples=[25],
    )
    total_pages: int = Field(
        ...,
        description="Total number of pages available.",
        examples=[16],
    )


class MatchStatisticsResponse(BaseModel):
    """Full-time team statistics for a completed match."""

    home_shots: int | None = Field(
        default=None,
        description="Total shots by the home team.",
    )
    away_shots: int | None = Field(
        default=None,
        description="Total shots by the away team.",
    )
    home_shots_on_target: int | None = Field(
        default=None,
        description="Shots on target by the home team.",
    )
    away_shots_on_target: int | None = Field(
        default=None,
        description="Shots on target by the away team.",
    )
    home_fouls: int | None = Field(
        default=None,
        description="Fouls committed by the home team.",
    )
    away_fouls: int | None = Field(
        default=None,
        description="Fouls committed by the away team.",
    )
    home_corners: int | None = Field(
        default=None,
        description="Corner kicks won by the home team.",
    )
    away_corners: int | None = Field(
        default=None,
        description="Corner kicks won by the away team.",
    )
    home_yellow_cards: int | None = Field(
        default=None,
        description="Yellow cards shown to the home team.",
    )
    away_yellow_cards: int | None = Field(
        default=None,
        description="Yellow cards shown to the away team.",
    )
    home_red_cards: int | None = Field(
        default=None,
        description="Red cards shown to the home team.",
    )
    away_red_cards: int | None = Field(
        default=None,
        description="Red cards shown to the away team.",
    )


class OddsEntryResponse(BaseModel):
    """Single bookmaker odds quote for a specific market selection."""

    source: str = Field(
        ...,
        description=(
            "Bookmaker or feed code (e.g. 'PS' for Pinnacle, 'B365' for Bet365)."
        ),
        examples=["PS"],
    )
    market: str = Field(
        ...,
        description="Betting market identifier (e.g. '1X2', 'OU2.5', 'BTTS').",
        examples=["1X2"],
    )
    selection: str = Field(
        ...,
        description=(
            "Outcome selection code within the market "
            "(e.g. 'H', 'D', 'A', 'OVER', 'UNDER')."
        ),
        examples=["H"],
    )
    line: float | None = Field(
        default=None,
        description="Goal line or handicap value for line-based markets (e.g. 2.5).",
        examples=[None],
    )
    phase: str = Field(
        ...,
        description="Quote timing phase ('opening', 'closing', or 'prematch').",
        examples=["closing"],
    )
    price: float = Field(
        ...,
        description="Decimal odds quote (e.g. 1.85).",
        examples=[1.75],
    )


class MatchDetailResponse(BaseModel):
    """Comprehensive match record including scoreline, statistics, and odds."""

    id: int = Field(
        ...,
        description="Internal database ID of the match.",
        examples=[42],
    )
    api_football_fixture_id: int | None = Field(
        default=None,
        description="External fixture ID from api-football.com, if linked.",
        examples=[1208021],
    )
    competition_code: str = Field(
        ...,
        description="Competition code.",
        examples=["EPL"],
    )
    competition_name: str = Field(
        ...,
        description="Competition display name.",
        examples=["Premier League"],
    )
    season_name: str = Field(
        ...,
        description="Season identifier.",
        examples=["2024-25"],
    )
    match_date: date = Field(
        ...,
        description="Match date (YYYY-MM-DD).",
        examples=["2024-09-01"],
    )
    kickoff_time: str | None = Field(
        default=None,
        description="Kickoff time (HH:MM), if available.",
        examples=["16:30"],
    )
    home_team: str = Field(
        ...,
        description="Canonical home team name.",
        examples=["Arsenal"],
    )
    away_team: str = Field(
        ...,
        description="Canonical away team name.",
        examples=["Chelsea"],
    )
    home_team_logo: str | None = Field(
        default=None,
        description="URL to the home team crest, if available.",
    )
    away_team_logo: str | None = Field(
        default=None,
        description="URL to the away team crest, if available.",
    )
    home_goals: int = Field(
        ...,
        description="Full-time home goals.",
        examples=[3],
    )
    away_goals: int = Field(
        ...,
        description="Full-time away goals.",
        examples=[1],
    )
    result: Literal["H", "D", "A"] = Field(
        ...,
        description="Full-time 1X2 outcome ('H', 'D', or 'A').",
        examples=["H"],
    )
    home_half_time_goals: int | None = Field(
        default=None,
        description="Half-time home goals, if available.",
        examples=[2],
    )
    away_half_time_goals: int | None = Field(
        default=None,
        description="Half-time away goals, if available.",
        examples=[0],
    )
    half_time_result: str | None = Field(
        default=None,
        description="Half-time 1X2 outcome, if available.",
        examples=["H"],
    )
    referee_name: str | None = Field(
        default=None,
        description="Match referee name, if available.",
    )
    statistics: MatchStatisticsResponse | None = Field(
        default=None,
        description=(
            "Team match statistics (shots, corners, fouls, cards), if recorded."
        ),
    )
    odds: list[OddsEntryResponse] = Field(
        default_factory=list,
        description="Bookmaker odds quotes attached to this match.",
    )


class ScheduledFixtureResponse(BaseModel):
    """Upcoming or recently scheduled fixture synced from a live provider."""

    id: int = Field(
        ...,
        description="Internal scheduled fixture ID.",
        examples=[7],
    )
    api_football_fixture_id: int | None = Field(
        default=None,
        description="External api-football.com fixture ID, if synced from API-Football.",
        examples=[1208155],
    )
    football_data_match_id: int | None = Field(
        default=None,
        description="External football-data.org match ID, if synced from football-data.org.",
        examples=[507421],
    )
    competition_code: str = Field(
        ...,
        description="Competition code.",
        examples=["EPL"],
    )
    competition_name: str = Field(
        ...,
        description="Competition display name.",
        examples=["Premier League"],
    )
    season_name: str = Field(
        ...,
        description="Season identifier.",
        examples=["2025-26"],
    )
    home_team: str = Field(
        ...,
        description="Canonical home team name.",
        examples=["Arsenal"],
    )
    away_team: str = Field(
        ...,
        description="Canonical away team name.",
        examples=["Liverpool"],
    )
    home_team_logo: str | None = Field(
        default=None,
        description="URL to the home team crest, if available.",
    )
    away_team_logo: str | None = Field(
        default=None,
        description="URL to the away team crest, if available.",
    )
    match_date: date = Field(
        ...,
        description="Scheduled match date (YYYY-MM-DD).",
        examples=["2025-10-18"],
    )
    kickoff_time: str | None = Field(
        default=None,
        description="Scheduled kickoff time (HH:MM), if available.",
        examples=["17:30"],
    )
    venue_name: str | None = Field(
        default=None,
        description="Stadium or venue name.",
        examples=["Emirates Stadium"],
    )
    round_name: str | None = Field(
        default=None,
        description="Competition round or matchweek label.",
        examples=["Regular Season - 8"],
    )
    referee_name: str | None = Field(
        default=None,
        description="Assigned referee name, if announced.",
    )
    status_short: str = Field(
        ...,
        description=(
            "Short fixture status code from api-football.com (e.g. 'NS', 'TBD', 'FT')."
        ),
        examples=["NS"],
    )
    completed_match_id: int | None = Field(
        default=None,
        description=(
            "Linked completed match ID once the fixture finishes and is ingested."
        ),
    )
    last_synced_at: datetime = Field(
        ...,
        description="UTC timestamp when this fixture was last synchronized.",
    )
    odds_count: int = Field(
        default=0,
        description=(
            "Number of pre-match bookmaker odds quotes stored for this fixture."
        ),
        examples=[3],
    )
