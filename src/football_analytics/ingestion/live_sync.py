"""Unified live sync orchestrator: football-data.org (primary) with api-football.com fallback."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.orm import Session

from football_analytics.ingestion.api_football import (
    DEFAULT_API_FOOTBALL_LEAGUES,
    ApiFootballClient,
    ApiFootballError,
    ApiFootballQuotaError,
    sync_competition_season,
)
from football_analytics.ingestion.football_data import (
    DEFAULT_FOOTBALL_DATA_LEAGUES,
    FootballDataClient,
    FootballDataError,
    FootballDataRateLimitError,
    get_football_data_api_key,
    sync_football_data_season,
)

SyncProviderChoice = Literal["auto", "football-data", "api-football"]
ResolvedSyncProvider = Literal["football-data", "api-football"]


class LiveSyncError(RuntimeError):
    """Raised when live synchronization fails across selected providers."""


class LiveSyncRateLimitError(LiveSyncError):
    """Raised when the active provider hits a rate limit or quota ceiling."""


@dataclass(frozen=True)
class SupportedLiveLeague:
    code: str
    name: str
    country: str
    football_data_code: str | None
    api_football_id: int | None


@dataclass(frozen=True)
class LiveSyncSummary:
    provider: ResolvedSyncProvider
    competition_code: str
    season_name: str
    season_year: int
    external_competition_id: str
    created_completed_matches: int
    existing_completed_matches: int
    upserted_scheduled_fixtures: int
    synced_odds_records: int = 0
    requests_remaining: int | None = None
    requests_used: int = 0
    stats_fetched: int = 0
    stats_skipped_due_to_budget: int = 0
    fallback_used: bool = False
    fallback_reason: str | None = None


def is_football_data_configured() -> bool:
    return bool(get_football_data_api_key())


def is_api_football_configured() -> bool:
    return bool(os.getenv("API_FOOTBALL_KEY", "").strip())


def get_primary_sync_provider() -> Literal["football-data", "api-football", "none"]:
    if is_football_data_configured():
        return "football-data"
    if is_api_football_configured():
        return "api-football"
    return "none"


def list_supported_live_leagues() -> list[SupportedLiveLeague]:
    ordered_codes: list[str] = list(DEFAULT_FOOTBALL_DATA_LEAGUES.keys())
    for code in DEFAULT_API_FOOTBALL_LEAGUES:
        if code not in ordered_codes:
            ordered_codes.append(code)

    result: list[SupportedLiveLeague] = []
    for code in ordered_codes:
        fd_spec = DEFAULT_FOOTBALL_DATA_LEAGUES.get(code)
        af_spec = DEFAULT_API_FOOTBALL_LEAGUES.get(code)
        name = (
            fd_spec.name
            if fd_spec is not None
            else (af_spec.name if af_spec is not None else code)
        )
        country = (
            fd_spec.country
            if fd_spec is not None
            else (af_spec.country if af_spec is not None else "")
        )
        result.append(
            SupportedLiveLeague(
                code=code,
                name=name,
                country=country,
                football_data_code=fd_spec.football_data_code if fd_spec else None,
                api_football_id=af_spec.api_football_id if af_spec else None,
            )
        )
    return result


def sync_live_competition_season(
    session: Session,
    *,
    competition_code: str,
    season_name: str,
    provider: SyncProviderChoice = "auto",
    competition_name: str | None = None,
    football_data_code: str | None = None,
    api_football_league_id: int | None = None,
    include_odds: bool = False,
    include_statistics_for_new: bool = False,
    max_stats_requests: int = 5,
    max_odds_pages: int = 2,
    football_data_client: FootballDataClient | None = None,
    api_football_client: ApiFootballClient | None = None,
) -> LiveSyncSummary:
    """Sync a competition season using football-data.org first, with optional api-football fallback."""
    code = competition_code.strip().upper()
    fd_available = football_data_client is not None or is_football_data_configured()
    af_available = api_football_client is not None or is_api_football_configured()

    if provider == "football-data":
        return _run_football_data(
            session,
            client=football_data_client,
            competition_code=code,
            season_name=season_name,
            competition_name=competition_name,
            football_data_code=football_data_code,
        )

    if provider == "api-football":
        return _run_api_football(
            session,
            client=api_football_client,
            competition_code=code,
            season_name=season_name,
            competition_name=competition_name,
            api_football_league_id=api_football_league_id,
            include_odds=include_odds,
            include_statistics_for_new=include_statistics_for_new,
            max_stats_requests=max_stats_requests,
            max_odds_pages=max_odds_pages,
            fallback_used=False,
            fallback_reason=None,
        )

    # provider == "auto": prefer football-data.org, fall back to api-football.com
    fd_error_reason: str | None = None
    fd_supports_code = bool(football_data_code) or code in DEFAULT_FOOTBALL_DATA_LEAGUES
    if fd_available and fd_supports_code:
        try:
            with session.begin_nested():
                return _run_football_data(
                    session,
                    client=football_data_client,
                    competition_code=code,
                    season_name=season_name,
                    competition_name=competition_name,
                    football_data_code=football_data_code,
                )
        except LiveSyncRateLimitError as err:
            if not af_available:
                raise
            fd_error_reason = str(err)
        except (LiveSyncError, ValueError) as err:
            if not af_available:
                raise
            fd_error_reason = str(err)
    elif not fd_available:
        fd_error_reason = "FOOTBALL_DATA_API_KEY is not configured"
    else:
        fd_error_reason = (
            f"Competition '{code}' has no default football-data.org code mapping"
        )

    if af_available:
        try:
            return _run_api_football(
                session,
                client=api_football_client,
                competition_code=code,
                season_name=season_name,
                competition_name=competition_name,
                api_football_league_id=api_football_league_id,
                include_odds=include_odds,
                include_statistics_for_new=include_statistics_for_new,
                max_stats_requests=max_stats_requests,
                max_odds_pages=max_odds_pages,
                fallback_used=True,
                fallback_reason=fd_error_reason,
            )
        except LiveSyncRateLimitError:
            raise
        except LiveSyncError as af_err:
            if fd_error_reason:
                raise LiveSyncError(
                    f"Primary sync (football-data.org) failed: {fd_error_reason}. "
                    f"Fallback sync (api-football.com) also failed: {af_err}"
                ) from af_err
            raise

    raise LiveSyncError(
        "No live sync provider is configured. Set FOOTBALL_DATA_API_KEY "
        "(recommended for 2025-26/2026-27) or API_FOOTBALL_KEY in .env."
    )


def _run_football_data(
    session: Session,
    *,
    client: FootballDataClient | None,
    competition_code: str,
    season_name: str,
    competition_name: str | None,
    football_data_code: str | None,
) -> LiveSyncSummary:
    try:
        resolved_client = client or FootballDataClient()
        summary = sync_football_data_season(
            session,
            resolved_client,
            competition_code=competition_code,
            season_name=season_name,
            competition_name=competition_name,
            football_data_code=football_data_code,
        )
    except FootballDataRateLimitError as err:
        raise LiveSyncRateLimitError(str(err)) from err
    except FootballDataError as err:
        raise LiveSyncError(str(err)) from err

    return LiveSyncSummary(
        provider="football-data",
        competition_code=summary.competition_code,
        season_name=summary.season_name,
        season_year=summary.season_year,
        external_competition_id=summary.football_data_code,
        created_completed_matches=summary.created_completed_matches,
        existing_completed_matches=summary.existing_completed_matches,
        upserted_scheduled_fixtures=summary.upserted_scheduled_fixtures,
        synced_odds_records=0,
        requests_remaining=summary.requests_remaining,
        requests_used=summary.requests_used,
        stats_fetched=0,
        stats_skipped_due_to_budget=0,
        fallback_used=False,
        fallback_reason=None,
    )


def _run_api_football(
    session: Session,
    *,
    client: ApiFootballClient | None,
    competition_code: str,
    season_name: str,
    competition_name: str | None,
    api_football_league_id: int | None,
    include_odds: bool,
    include_statistics_for_new: bool,
    max_stats_requests: int,
    max_odds_pages: int,
    fallback_used: bool,
    fallback_reason: str | None,
) -> LiveSyncSummary:
    try:
        resolved_client = client or ApiFootballClient()
        summary = sync_competition_season(
            session,
            resolved_client,
            competition_code=competition_code,
            season_name=season_name,
            competition_name=competition_name,
            api_football_league_id=api_football_league_id,
            include_odds=include_odds,
            include_statistics_for_new=include_statistics_for_new,
            max_stats_requests=max_stats_requests,
            max_odds_pages=max_odds_pages,
        )
    except ApiFootballQuotaError as err:
        raise LiveSyncRateLimitError(str(err)) from err
    except ApiFootballError as err:
        raise LiveSyncError(str(err)) from err

    return LiveSyncSummary(
        provider="api-football",
        competition_code=summary.competition_code,
        season_name=summary.season_name,
        season_year=summary.api_football_season_year,
        external_competition_id=str(summary.api_football_league_id),
        created_completed_matches=summary.created_completed_matches,
        existing_completed_matches=summary.existing_completed_matches,
        upserted_scheduled_fixtures=summary.upserted_scheduled_fixtures,
        synced_odds_records=summary.synced_odds_records,
        requests_remaining=summary.requests_remaining,
        requests_used=summary.requests_used,
        stats_fetched=summary.stats_fetched,
        stats_skipped_due_to_budget=summary.stats_skipped_due_to_budget,
        fallback_used=fallback_used,
        fallback_reason=fallback_reason,
    )
