"""Admin-protected live fixture and CSV synchronization routes (/api/v1/sync)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from football_analytics.api.dependencies import AdminAccessDep, DbSessionDep, RuntimeDep
from football_analytics.api.schemas import (
    ApiFootballSyncRequest,
    ApiFootballSyncResponse,
    BatchApiSyncRequest,
    BatchApiSyncResponse,
    BatchCsvSyncRequest,
    BatchCsvSyncResponse,
    ErrorResponse,
    LeagueApiSyncItemSchema,
    LeagueCsvSyncItemSchema,
    LiveSyncRequest,
    LiveSyncResponse,
    SyncLogItemSchema,
    SyncStatusResponse,
)
from football_analytics.db.repository import FootballRepository
from football_analytics.ingestion.api_football import (
    ApiFootballClient,
    ApiFootballError,
    ApiFootballQuotaError,
    sync_competition_season,
)
from football_analytics.ingestion.csv_sync import download_and_ingest_latest_csvs
from football_analytics.ingestion.live_sync import (
    LiveSyncError,
    LiveSyncRateLimitError,
    get_primary_sync_provider,
    is_api_football_configured,
    is_football_data_configured,
    list_supported_live_leagues,
    sync_live_competition_season,
)
from football_analytics.ingestion.scheduler import sync_all_live_leagues

router = APIRouter(prefix="/api/v1/sync", tags=["Live API Sync"])


@router.get(
    "/status",
    response_model=SyncStatusResponse,
    summary=(
        "Get live sync configuration status, account quota, supported "
        "leagues, and audit logs"
    ),
    response_description=(
        "Provider configuration status, optional API-Football quota status, "
        "supported league mappings, and 10 most recent sync audit logs."
    ),
)
def get_sync_status(
    session: DbSessionDep,
    runtime: RuntimeDep,
    _admin: AdminAccessDep,
) -> SyncStatusResponse:
    """Inspect provider configuration, optional quota status, and recent sync logs."""
    logs = FootballRepository(session).list_sync_logs(limit=10)
    fd_configured = is_football_data_configured()
    af_configured = is_api_football_configured()
    return SyncStatusResponse(
        football_data_configured=fd_configured,
        api_football_configured=af_configured,
        primary_sync_provider=get_primary_sync_provider(),
        account_status=runtime.get_cached_account_status() if af_configured else None,
        supported_leagues=[
            {
                "code": spec.code,
                "name": spec.name,
                "football_data_code": spec.football_data_code,
                "api_football_id": spec.api_football_id,
                "country": spec.country,
            }
            for spec in list_supported_live_leagues()
        ],
        recent_logs=[
            SyncLogItemSchema(
                id=log.id,
                provider=log.provider,
                endpoint=log.endpoint,
                competition_code=log.competition_code,
                season_name=log.season_name,
                status=log.status,
                requests_remaining=log.requests_remaining,
                records_processed=log.records_processed,
                created_at=log.created_at,
            )
            for log in logs
        ],
    )


@router.post(
    "",
    response_model=LiveSyncResponse,
    summary=(
        "Trigger live fixture synchronization (football-data.org primary, "
        "api-football.com fallback)"
    ),
    response_description=(
        "Summary of newly ingested completed matches, updated scheduled "
        "fixtures, active provider, and remaining quota."
    ),
    responses={
        400: {
            "model": ErrorResponse,
            "description": (
                "Missing provider API key, unmapped competition code, or "
                "upstream provider error."
            ),
        },
        429: {
            "model": ErrorResponse,
            "description": "Provider rate limit or quota ceiling exceeded.",
        },
    },
)
def trigger_live_sync(
    request: LiveSyncRequest,
    session: DbSessionDep,
    runtime: RuntimeDep,
    _admin: AdminAccessDep,
) -> LiveSyncResponse:
    """Synchronize completed matches and upcoming scheduled fixtures."""
    try:
        summary = sync_live_competition_season(
            session,
            competition_code=request.competition_code,
            season_name=request.season_name,
            provider=request.provider,
            include_odds=request.include_odds,
            include_statistics_for_new=request.include_statistics_for_new,
            max_stats_requests=request.max_stats_requests,
            max_odds_pages=request.max_odds_pages,
        )
        session.commit()
        if summary.provider == "api-football":
            runtime.invalidate_account_status_cache()
    except LiveSyncRateLimitError as error:
        session.rollback()
        raise HTTPException(status_code=429, detail=str(error)) from error
    except (LiveSyncError, ValueError) as error:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error

    return LiveSyncResponse(
        provider=summary.provider,
        competition_code=summary.competition_code,
        season_name=summary.season_name,
        season_year=summary.season_year,
        external_competition_id=summary.external_competition_id,
        created_completed_matches=summary.created_completed_matches,
        existing_completed_matches=summary.existing_completed_matches,
        upserted_scheduled_fixtures=summary.upserted_scheduled_fixtures,
        synced_odds_records=summary.synced_odds_records,
        requests_remaining=summary.requests_remaining,
        requests_used=summary.requests_used,
        stats_fetched=summary.stats_fetched,
        stats_skipped_due_to_budget=summary.stats_skipped_due_to_budget,
        fallback_used=summary.fallback_used,
        fallback_reason=summary.fallback_reason,
    )


@router.post(
    "/football-data",
    response_model=LiveSyncResponse,
    summary="Trigger live synchronization directly from football-data.org (v4)",
    response_description=(
        "Summary of newly ingested completed matches and upcoming scheduled "
        "fixtures from football-data.org."
    ),
    responses={
        400: {
            "model": ErrorResponse,
            "description": (
                "Missing `FOOTBALL_DATA_API_KEY`, unmapped competition code, or "
                "upstream error."
            ),
        },
        429: {
            "model": ErrorResponse,
            "description": "football-data.org per-minute rate limit exceeded.",
        },
    },
)
def trigger_football_data_sync(
    request: LiveSyncRequest,
    session: DbSessionDep,
    runtime: RuntimeDep,
    _admin: AdminAccessDep,
) -> LiveSyncResponse:
    """Synchronize completed matches and upcoming fixtures from football-data.org."""
    forced = request.model_copy(update={"provider": "football-data"})
    return trigger_live_sync(forced, session, runtime, _admin)


@router.post(
    "/api-football",
    response_model=ApiFootballSyncResponse,
    summary=(
        "Trigger live fixture, statistics, and odds synchronization from "
        "api-football.com"
    ),
    response_description=(
        "Summary of newly ingested completed matches, updated scheduled "
        "fixtures, and remaining API quota."
    ),
    responses={
        400: {
            "model": ErrorResponse,
            "description": (
                "Missing `API_FOOTBALL_KEY`, unmapped competition code, or "
                "upstream provider error."
            ),
        },
        429: {
            "model": ErrorResponse,
            "description": (
                "Daily API-Football quota reserve reached or per-minute "
                "rate limit exceeded."
            ),
        },
    },
)
def trigger_api_football_sync(
    request: ApiFootballSyncRequest,
    session: DbSessionDep,
    runtime: RuntimeDep,
    _admin: AdminAccessDep,
) -> ApiFootballSyncResponse:
    """Synchronize completed matches, upcoming fixtures, and optional stats/odds."""
    try:
        client = ApiFootballClient()
        summary = sync_competition_season(
            session,
            client,
            competition_code=request.competition_code,
            season_name=request.season_name,
            include_odds=request.include_odds,
            include_statistics_for_new=request.include_statistics_for_new,
            max_stats_requests=request.max_stats_requests,
            max_odds_pages=request.max_odds_pages,
        )
        session.commit()
        runtime.invalidate_account_status_cache()
    except ApiFootballQuotaError as error:
        session.rollback()
        raise HTTPException(status_code=429, detail=str(error)) from error
    except (ApiFootballError, ValueError) as error:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error

    return ApiFootballSyncResponse(
        competition_code=summary.competition_code,
        season_name=summary.season_name,
        api_football_league_id=summary.api_football_league_id,
        api_football_season_year=summary.api_football_season_year,
        created_completed_matches=summary.created_completed_matches,
        existing_completed_matches=summary.existing_completed_matches,
        upserted_scheduled_fixtures=summary.upserted_scheduled_fixtures,
        synced_odds_records=summary.synced_odds_records,
        requests_remaining=summary.requests_remaining,
        requests_used=summary.requests_used,
        stats_fetched=summary.stats_fetched,
        stats_skipped_due_to_budget=summary.stats_skipped_due_to_budget,
    )


@router.post(
    "/csvs",
    response_model=BatchCsvSyncResponse,
    summary="Download latest league CSVs from football-data.co.uk and ingest",
    response_description=(
        "Per-league summary of downloaded CSV files and newly ingested matches."
    ),
    responses={
        403: {"model": ErrorResponse, "description": "Admin authentication required."}
    },
)
def trigger_batch_csv_sync(
    request: BatchCsvSyncRequest,
    _admin: AdminAccessDep,
) -> BatchCsvSyncResponse:
    """Download the latest season CSV for each configured league and ingest."""
    summary = download_and_ingest_latest_csvs(
        leagues=request.leagues,
        season_name=request.season_name,
        ingest_after_download=not request.download_only,
        force_ingest_unchanged=request.force_ingest_unchanged,
    )
    return BatchCsvSyncResponse(
        season_name=summary.season_name,
        started_at=summary.started_at,
        completed_at=summary.completed_at,
        leagues_attempted=summary.leagues_attempted,
        leagues_succeeded=summary.leagues_succeeded,
        leagues_failed=summary.leagues_failed,
        total_created_matches=summary.total_created_matches,
        total_existing_matches=summary.total_existing_matches,
        results=[
            LeagueCsvSyncItemSchema(
                competition_code=item.competition_code,
                competition_name=item.competition_name,
                season_name=item.season_name,
                source_url=item.source_url,
                file_path=item.file_path,
                status=item.status,
                downloaded_bytes=item.downloaded_bytes,
                changed=item.changed,
                created_matches=item.created_matches,
                existing_matches=item.existing_matches,
                ignored_incomplete_matches=item.ignored_incomplete_matches,
                error=item.error,
            )
            for item in summary.results
        ],
    )


@router.post(
    "/all",
    response_model=BatchApiSyncResponse,
    summary="Sync all configured leagues from the live API source",
    response_description=(
        "Per-league summary of newly ingested completed matches and upcoming "
        "scheduled fixtures across all configured leagues."
    ),
    responses={
        403: {"model": ErrorResponse, "description": "Admin authentication required."}
    },
)
def trigger_batch_api_sync(
    request: BatchApiSyncRequest,
    _admin: AdminAccessDep,
) -> BatchApiSyncResponse:
    """Synchronize completed results and upcoming fixtures across all leagues."""
    summary = sync_all_live_leagues(
        leagues=request.leagues,
        season_name=request.season_name,
        provider=request.provider,
        include_odds=request.include_odds,
        include_statistics_for_new=request.include_statistics_for_new,
        max_stats_requests=request.max_stats_requests,
        max_odds_pages=request.max_odds_pages,
    )
    return BatchApiSyncResponse(
        season_name=summary.season_name,
        provider_requested=summary.provider_requested,
        started_at=summary.started_at,
        completed_at=summary.completed_at,
        leagues_attempted=summary.leagues_attempted,
        leagues_succeeded=summary.leagues_succeeded,
        leagues_failed=summary.leagues_failed,
        total_created_matches=summary.total_created_matches,
        total_upserted_scheduled_fixtures=summary.total_upserted_scheduled_fixtures,
        results=[
            LeagueApiSyncItemSchema(
                competition_code=item.competition_code,
                season_name=item.season_name,
                status=item.status,
                provider=item.provider,
                created_completed_matches=item.created_completed_matches,
                existing_completed_matches=item.existing_completed_matches,
                upserted_scheduled_fixtures=item.upserted_scheduled_fixtures,
                synced_odds_records=item.synced_odds_records,
                requests_used=item.requests_used,
                requests_remaining=item.requests_remaining,
                fallback_used=item.fallback_used,
                error=item.error,
            )
            for item in summary.results
        ],
    )
