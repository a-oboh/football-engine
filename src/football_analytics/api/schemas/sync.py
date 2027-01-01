"""Live fixture and CSV synchronization schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ApiFootballSyncRequest(BaseModel):
    """Parameters for triggering a live synchronization from api-football.com (v3)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "competition_code": "EPL",
                    "season_name": "2025-26",
                    "include_odds": True,
                    "include_statistics_for_new": False,
                }
            ]
        }
    )

    competition_code: str = Field(
        ...,
        min_length=1,
        description=(
            "Competition code to synchronize (must map to a configured "
            "api-football.com league ID, e.g. 'EPL' or 'E0')."
        ),
        examples=["EPL"],
    )
    season_name: str = Field(
        ...,
        min_length=4,
        description=(
            "Season name (e.g. '2024-25' or '2025-26'). The starting 4-digit "
            "year is sent to api-football.com."
        ),
        examples=["2025-26"],
    )
    include_odds: bool = Field(
        default=False,
        description=(
            "Whether to fetch and upsert pre-match bookmaker 1X2 odds for "
            "upcoming scheduled fixtures."
        ),
        examples=[True],
    )
    include_statistics_for_new: bool = Field(
        default=False,
        description=(
            "Whether to fetch team match statistics (shots, corners, cards) "
            "for newly ingested completed matches (bounded by `max_stats_requests`)."
        ),
        examples=[False],
    )
    max_stats_requests: int = Field(
        default=5,
        ge=0,
        le=20,
        description=(
            "Maximum per-match `/fixtures/statistics` API calls allowed in a "
            "single sync run (protects 100 req/day free-tier quotas)."
        ),
        examples=[5],
    )
    max_odds_pages: int = Field(
        default=2,
        ge=1,
        le=10,
        description=(
            "Maximum paginated `/odds` pages to fetch when `include_odds=True`."
        ),
        examples=[2],
    )


class ApiFootballSyncResponse(BaseModel):
    """Summary of records created and updated during an api-football.com sync run."""

    competition_code: str = Field(
        ...,
        description="Synchronized competition code.",
        examples=["EPL"],
    )
    season_name: str = Field(
        ...,
        description="Synchronized season name.",
        examples=["2025-26"],
    )
    api_football_league_id: int = Field(
        ...,
        description="External api-football.com league ID queried.",
        examples=[39],
    )
    api_football_season_year: int = Field(
        ...,
        description="4-digit season start year sent to api-football.com.",
        examples=[2025],
    )
    created_completed_matches: int = Field(
        ...,
        description="Number of newly completed matches inserted into the database.",
        examples=[10],
    )
    existing_completed_matches: int = Field(
        ...,
        description="Number of already-stored completed matches skipped.",
        examples=[270],
    )
    upserted_scheduled_fixtures: int = Field(
        ...,
        description="Number of upcoming scheduled fixtures inserted or updated.",
        examples=[100],
    )
    synced_odds_records: int = Field(
        ...,
        description="Number of pre-match bookmaker odds records synchronized.",
        examples=[30],
    )
    requests_remaining: int | None = Field(
        default=None,
        description=(
            "Remaining daily API quota reported by api-football.com response headers."
        ),
        examples=[85],
    )
    requests_used: int = Field(
        default=0,
        description="Number of daily quota requests consumed by this sync run.",
        examples=[1],
    )
    stats_fetched: int = Field(
        default=0,
        description="Number of matches enriched via `/fixtures/statistics`.",
        examples=[0],
    )
    stats_skipped_due_to_budget: int = Field(
        default=0,
        description=(
            "Number of newly created matches whose `/fixtures/statistics` calls "
            "were skipped to stay within the free-tier request budget."
        ),
        examples=[0],
    )


class ApiFootballAccountStatusSchema(BaseModel):
    """Live API-Football subscription plan and daily quota (`GET /status`, 0 quota cost)."""

    plan: str = Field(..., examples=["Free"])
    active: bool = Field(..., examples=[True])
    end: str | None = Field(default=None, examples=["2027-12-01T00:00:00+00:00"])
    requests_current: int = Field(..., examples=[1])
    requests_limit_day: int = Field(..., examples=[100])
    requests_remaining: int = Field(..., examples=[99])


class SyncLogItemSchema(BaseModel):
    """Audit log entry recording a past external API synchronization call."""

    id: int = Field(
        ...,
        description="Internal sync log ID.",
        examples=[1],
    )
    provider: str = Field(
        ...,
        description="External data provider identifier.",
        examples=["api-football"],
    )
    endpoint: str = Field(
        ...,
        description="Provider endpoint or operation invoked.",
        examples=["/fixtures"],
    )
    competition_code: str | None = Field(
        default=None,
        description="Competition code targeted by the sync.",
        examples=["EPL"],
    )
    season_name: str | None = Field(
        default=None,
        description="Season targeted by the sync.",
        examples=["2025-26"],
    )
    status: str = Field(
        ...,
        description="Outcome status of the sync operation ('success' or 'error').",
        examples=["success"],
    )
    requests_remaining: int | None = Field(
        default=None,
        description="Remaining daily API quota after this request.",
        examples=[94],
    )
    records_processed: int = Field(
        ...,
        description="Number of fixture or odds records processed.",
        examples=[380],
    )
    created_at: datetime = Field(
        ...,
        description="UTC timestamp when the sync operation was logged.",
    )


class LiveSyncRequest(BaseModel):
    """Parameters for unified live synchronization (football-data.org primary, api-football.com fallback)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "competition_code": "EPL",
                    "season_name": "2026-27",
                    "provider": "auto",
                    "include_odds": False,
                    "include_statistics_for_new": False,
                }
            ]
        }
    )

    competition_code: str = Field(
        ...,
        min_length=1,
        description="Competition code to synchronize (e.g. 'EPL', 'LA_LIGA', 'ITALY_SERIE_A').",
        examples=["EPL"],
    )
    season_name: str = Field(
        ...,
        min_length=4,
        description="Canonical season name (e.g. '2026-27').",
        examples=["2026-27"],
    )
    provider: Literal["auto", "football-data", "api-football"] = Field(
        default="auto",
        description=(
            "'auto' uses football-data.org first and falls back to api-football.com if unavailable."
        ),
        examples=["auto"],
    )
    include_odds: bool = Field(
        default=False,
        description="API-Football only: fetch pre-match bookmaker 1X2 odds for upcoming fixtures.",
    )
    include_statistics_for_new: bool = Field(
        default=False,
        description="API-Football only: fetch match statistics for newly ingested matches.",
    )
    max_stats_requests: int = Field(
        default=5,
        ge=0,
        le=20,
        description="API-Football only: maximum /fixtures/statistics calls per sync.",
    )
    max_odds_pages: int = Field(
        default=2,
        ge=1,
        le=10,
        description="API-Football only: maximum /odds pages per sync.",
    )


class LiveSyncResponse(BaseModel):
    """Summary of a unified live synchronization run."""

    provider: Literal["football-data", "api-football"] = Field(
        ...,
        description="Provider that fulfilled the synchronization request.",
        examples=["football-data"],
    )
    competition_code: str = Field(..., examples=["EPL"])
    season_name: str = Field(..., examples=["2026-27"])
    season_year: int = Field(..., examples=[2026])
    external_competition_id: str = Field(
        ...,
        description="Provider competition identifier ('PL' for football-data.org or '39' for api-football.com).",
        examples=["PL"],
    )
    created_completed_matches: int = Field(..., examples=[130])
    existing_completed_matches: int = Field(..., examples=[0])
    upserted_scheduled_fixtures: int = Field(..., examples=[250])
    synced_odds_records: int = Field(default=0, examples=[0])
    requests_remaining: int | None = Field(
        default=None,
        description="Remaining provider quota (minute budget for football-data.org, daily budget for api-football.com).",
        examples=[9],
    )
    requests_used: int = Field(default=0, examples=[1])
    stats_fetched: int = Field(default=0, examples=[0])
    stats_skipped_due_to_budget: int = Field(default=0, examples=[0])
    fallback_used: bool = Field(
        default=False,
        description="Whether the sync fell back from football-data.org to api-football.com.",
    )
    fallback_reason: str | None = Field(
        default=None,
        description="Explanation for why fallback was triggered, when applicable.",
    )


class SyncStatusResponse(BaseModel):
    """Configuration status, live quota, supported leagues, and recent sync audit logs."""

    football_data_configured: bool = Field(
        default=False,
        description="Whether a FOOTBALL_DATA_API_KEY environment variable is configured.",
        examples=[True],
    )
    api_football_configured: bool = Field(
        ...,
        description="Whether an API_FOOTBALL_KEY environment variable is configured.",
        examples=[True],
    )
    primary_sync_provider: Literal["football-data", "api-football", "none"] = Field(
        default="none",
        description="Active primary live synchronization provider.",
        examples=["football-data"],
    )
    account_status: ApiFootballAccountStatusSchema | None = Field(
        default=None,
        description=(
            "Live plan and daily quota from api-football.com `GET /status` (0 quota cost), "
            "when `API_FOOTBALL_KEY` is configured and reachable."
        ),
    )
    supported_leagues: list[dict[str, object]] = Field(
        ...,
        description=(
            "Built-in competition codes with football-data.org codes and api-football.com league IDs."
        ),
    )
    recent_logs: list[SyncLogItemSchema] = Field(
        ...,
        description="Most recent 10 synchronization audit log entries.",
    )


class BatchCsvSyncRequest(BaseModel):
    """Trigger the latest football-data.co.uk CSV download and ingestion job."""

    leagues: list[str] | None = Field(
        default=None,
        description="Optional list of league codes; defaults to LIVE_SYNC_LEAGUES.",
        examples=[["EPL", "LA_LIGA"]],
    )
    season_name: str | None = Field(
        default=None,
        description="Optional season (e.g. '2026-27'); defaults to current season.",
        examples=["2026-27"],
    )
    download_only: bool = Field(
        default=False,
        description="When true, download CSV files to disk without ingesting.",
    )
    force_ingest_unchanged: bool = Field(
        default=False,
        description="Re-run DB ingestion even if the CSV file hash did not change.",
    )


class LeagueCsvSyncItemSchema(BaseModel):
    """Per-league result from the CSV download and ingestion job."""

    competition_code: str
    competition_name: str
    season_name: str
    source_url: str
    file_path: str
    status: str
    downloaded_bytes: int = 0
    changed: bool = False
    created_matches: int = 0
    existing_matches: int = 0
    ignored_incomplete_matches: int = 0
    error: str | None = None


class BatchCsvSyncResponse(BaseModel):
    """Batch summary returned by POST /api/v1/sync/csvs."""

    season_name: str
    started_at: datetime
    completed_at: datetime
    leagues_attempted: int
    leagues_succeeded: int
    leagues_failed: int
    total_created_matches: int
    total_existing_matches: int
    results: list[LeagueCsvSyncItemSchema]


class BatchApiSyncRequest(BaseModel):
    """Trigger multi-league live API synchronization across configured leagues."""

    leagues: list[str] | None = Field(
        default=None,
        description="Optional list of league codes; defaults to LIVE_SYNC_LEAGUES.",
        examples=[["EPL", "LA_LIGA", "ITALY_SERIE_A"]],
    )
    season_name: str | None = Field(
        default=None,
        description="Optional season (e.g. '2026-27'); defaults to current season.",
        examples=["2026-27"],
    )
    provider: Literal["auto", "football-data", "api-football"] = Field(
        default="auto",
        description="Live API provider selection.",
    )
    include_odds: bool = Field(default=False)
    include_statistics_for_new: bool = Field(default=False)
    max_stats_requests: int = Field(default=5, ge=0, le=50)
    max_odds_pages: int = Field(default=2, ge=1, le=10)


class LeagueApiSyncItemSchema(BaseModel):
    """Per-league result from the multi-league live API sync job."""

    competition_code: str
    season_name: str
    status: str
    provider: str | None = None
    created_completed_matches: int = 0
    existing_completed_matches: int = 0
    upserted_scheduled_fixtures: int = 0
    synced_odds_records: int = 0
    requests_used: int = 0
    requests_remaining: int | None = None
    fallback_used: bool = False
    error: str | None = None


class BatchApiSyncResponse(BaseModel):
    """Batch summary returned by POST /api/v1/sync/all."""

    season_name: str
    provider_requested: Literal["auto", "football-data", "api-football"]
    started_at: datetime
    completed_at: datetime
    leagues_attempted: int
    leagues_succeeded: int
    leagues_failed: int
    total_created_matches: int
    total_upserted_scheduled_fixtures: int
    results: list[LeagueApiSyncItemSchema]
