"""Multi-league live API sync runner and in-app background cron scheduler."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from football_analytics.db.session import SessionLocal
from football_analytics.ingestion.csv_sync import (
    CsvSyncBatchSummary,
    download_and_ingest_latest_csvs,
    resolve_configured_leagues,
    resolve_configured_season,
)
from football_analytics.ingestion.live_sync import (
    LiveSyncError,
    LiveSyncRateLimitError,
    SyncProviderChoice,
    sync_live_competition_season,
)

logger = logging.getLogger(__name__)

# Distinct PostgreSQL advisory lock keys so multi-worker deployments only run
# one scheduled job instance at a time.
_ADVISORY_LOCK_API_SYNC = 7041001
_ADVISORY_LOCK_CSV_SYNC = 7041002


@dataclass(frozen=True)
class LeagueApiSyncResult:
    competition_code: str
    season_name: str
    status: str  # "ok", "rate_limited", "error"
    provider: str | None = None
    created_completed_matches: int = 0
    existing_completed_matches: int = 0
    upserted_scheduled_fixtures: int = 0
    synced_odds_records: int = 0
    requests_used: int = 0
    requests_remaining: int | None = None
    fallback_used: bool = False
    error: str | None = None


@dataclass(frozen=True)
class ApiSyncBatchSummary:
    season_name: str
    provider_requested: SyncProviderChoice
    started_at: datetime
    completed_at: datetime
    leagues_attempted: int
    leagues_succeeded: int
    leagues_failed: int
    total_created_matches: int
    total_upserted_scheduled_fixtures: int
    results: list[LeagueApiSyncResult]


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float, *, minimum: float = 0.25) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        return default


def sync_all_live_leagues(
    *,
    leagues: list[str] | None = None,
    season_name: str | None = None,
    provider: SyncProviderChoice = "auto",
    include_odds: bool = False,
    include_statistics_for_new: bool = False,
    max_stats_requests: int = 5,
    max_odds_pages: int = 2,
    pace_seconds: float = 1.5,
    session_factory: Callable[[], Session] = SessionLocal,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> ApiSyncBatchSummary:
    """Sync completed matches and upcoming fixtures across all configured leagues."""
    started_at = datetime.now(UTC)
    resolved_season = resolve_configured_season(season_name)
    resolved_leagues = resolve_configured_leagues(leagues)

    results: list[LeagueApiSyncResult] = []
    for idx, code in enumerate(resolved_leagues):
        if idx > 0 and pace_seconds > 0:
            sleep_fn(pace_seconds)
        with session_factory() as session:
            try:
                summary = sync_live_competition_season(
                    session,
                    competition_code=code,
                    season_name=resolved_season,
                    provider=provider,
                    include_odds=include_odds,
                    include_statistics_for_new=include_statistics_for_new,
                    max_stats_requests=max_stats_requests,
                    max_odds_pages=max_odds_pages,
                )
                session.commit()
                results.append(
                    LeagueApiSyncResult(
                        competition_code=summary.competition_code,
                        season_name=summary.season_name,
                        status="ok",
                        provider=summary.provider,
                        created_completed_matches=summary.created_completed_matches,
                        existing_completed_matches=summary.existing_completed_matches,
                        upserted_scheduled_fixtures=summary.upserted_scheduled_fixtures,
                        synced_odds_records=summary.synced_odds_records,
                        requests_used=summary.requests_used,
                        requests_remaining=summary.requests_remaining,
                        fallback_used=summary.fallback_used,
                    )
                )
            except LiveSyncRateLimitError as err:
                session.rollback()
                logger.warning("API sync rate-limited on %s: %s", code, err)
                results.append(
                    LeagueApiSyncResult(
                        competition_code=code,
                        season_name=resolved_season,
                        status="rate_limited",
                        error=str(err),
                    )
                )
            except (LiveSyncError, ValueError) as err:
                session.rollback()
                logger.warning("API sync failed on %s: %s", code, err)
                results.append(
                    LeagueApiSyncResult(
                        competition_code=code,
                        season_name=resolved_season,
                        status="error",
                        error=str(err),
                    )
                )

    completed_at = datetime.now(UTC)
    succeeded = sum(1 for r in results if r.status == "ok")
    failed = len(results) - succeeded
    return ApiSyncBatchSummary(
        season_name=resolved_season,
        provider_requested=provider,
        started_at=started_at,
        completed_at=completed_at,
        leagues_attempted=len(results),
        leagues_succeeded=succeeded,
        leagues_failed=failed,
        total_created_matches=sum(r.created_completed_matches for r in results),
        total_upserted_scheduled_fixtures=sum(
            r.upserted_scheduled_fixtures for r in results
        ),
        results=results,
    )


def _run_with_advisory_lock(lock_key: int, fn: Callable[[], object]) -> object | None:
    """Acquire a Postgres advisory lock so multi-worker runs do not overlap."""
    with SessionLocal() as lock_session:
        is_pg = (
            lock_session.bind is not None
            and lock_session.bind.dialect.name == "postgresql"
        )
        if not is_pg:
            return fn()

        acquired = bool(
            lock_session.execute(
                text("SELECT pg_try_advisory_lock(:key)"),
                {"key": lock_key},
            ).scalar()
        )
        if not acquired:
            logger.info(
                "Skipping scheduled job (lock_key=%s already held by another worker)",
                lock_key,
            )
            return None
        try:
            return fn()
        finally:
            lock_session.execute(
                text("SELECT pg_advisory_unlock(:key)"),
                {"key": lock_key},
            )


class BackgroundSyncScheduler:
    """Lightweight asyncio scheduler for periodic CSV and API sync inside FastAPI."""

    def __init__(
        self,
        *,
        api_sync_enabled: bool | None = None,
        api_sync_interval_hours: float | None = None,
        csv_sync_enabled: bool | None = None,
        csv_sync_interval_hours: float | None = None,
        initial_delay_seconds: float = 45.0,
    ) -> None:
        self.api_sync_enabled = (
            api_sync_enabled
            if api_sync_enabled is not None
            else _env_bool("AUTO_SYNC_ENABLED", False)
        )
        self.api_sync_interval_hours = (
            api_sync_interval_hours
            if api_sync_interval_hours is not None
            else _env_float("AUTO_SYNC_INTERVAL_HOURS", 6.0)
        )
        self.csv_sync_enabled = (
            csv_sync_enabled
            if csv_sync_enabled is not None
            else _env_bool("AUTO_CSV_SYNC_ENABLED", False)
        )
        self.csv_sync_interval_hours = (
            csv_sync_interval_hours
            if csv_sync_interval_hours is not None
            else _env_float("AUTO_CSV_SYNC_INTERVAL_HOURS", 24.0)
        )
        self.initial_delay_seconds = max(0.0, initial_delay_seconds)
        self._tasks: list[asyncio.Task[None]] = []
        self._stop_event = asyncio.Event()

    async def start(self) -> None:
        self._stop_event.clear()
        if self.api_sync_enabled:
            logger.info(
                "Background API sync scheduler enabled (every %.2fh)",
                self.api_sync_interval_hours,
            )
            self._tasks.append(
                asyncio.create_task(
                    self._loop(
                        name="api-sync",
                        interval_seconds=self.api_sync_interval_hours * 3600.0,
                        initial_delay=self.initial_delay_seconds,
                        job=self._run_api_sync,
                    )
                )
            )
        if self.csv_sync_enabled:
            logger.info(
                "Background CSV sync scheduler enabled (every %.2fh)",
                self.csv_sync_interval_hours,
            )
            self._tasks.append(
                asyncio.create_task(
                    self._loop(
                        name="csv-sync",
                        interval_seconds=self.csv_sync_interval_hours * 3600.0,
                        initial_delay=self.initial_delay_seconds + 15.0,
                        job=self._run_csv_sync,
                    )
                )
            )

    async def stop(self) -> None:
        self._stop_event.set()
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()

    async def _loop(
        self,
        *,
        name: str,
        interval_seconds: float,
        initial_delay: float,
        job: Callable[[], object],
    ) -> None:
        if initial_delay > 0:
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=initial_delay)
                return
            except TimeoutError:
                pass

        while not self._stop_event.is_set():
            try:
                await asyncio.to_thread(job)
            except Exception:
                logger.exception("Scheduled job '%s' failed unexpectedly", name)
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=interval_seconds,
                )
            except TimeoutError:
                continue

    def _run_api_sync(self) -> ApiSyncBatchSummary | None:
        res = _run_with_advisory_lock(
            _ADVISORY_LOCK_API_SYNC,
            lambda: sync_all_live_leagues(provider="auto"),
        )
        if isinstance(res, ApiSyncBatchSummary):
            logger.info(
                "Scheduled API sync finished: season=%s ok=%d/%d "
                "created=%d scheduled=%d",
                res.season_name,
                res.leagues_succeeded,
                res.leagues_attempted,
                res.total_created_matches,
                res.total_upserted_scheduled_fixtures,
            )
        return res if isinstance(res, ApiSyncBatchSummary) else None

    def _run_csv_sync(self) -> CsvSyncBatchSummary | None:
        res = _run_with_advisory_lock(
            _ADVISORY_LOCK_CSV_SYNC,
            lambda: download_and_ingest_latest_csvs(ingest_after_download=True),
        )
        if isinstance(res, CsvSyncBatchSummary):
            logger.info(
                "Scheduled CSV sync finished: season=%s ok=%d/%d created=%d",
                res.season_name,
                res.leagues_succeeded,
                res.leagues_attempted,
                res.total_created_matches,
            )
        return res if isinstance(res, CsvSyncBatchSummary) else None
