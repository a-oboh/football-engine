"""Idempotent historical CSV data bootstrap for fresh production databases."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from football_analytics.db.models import Match
from football_analytics.db.session import SessionLocal
from football_analytics.ingestion.bulk import bulk_ingest_directory
from football_analytics.ingestion.csv_sync import (
    DEFAULT_CSV_DATA_DIR,
    DEFAULT_CSV_LEAGUES,
    CsvLeagueSpec,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LeagueBootstrapResult:
    competition_code: str
    competition_name: str
    directory: str
    status: str  # "seeded", "skipped", "error"
    files_processed: int = 0
    created_matches: int = 0
    existing_matches: int = 0
    ignored_incomplete_matches: int = 0
    error: str | None = None


@dataclass(frozen=True)
class BootstrapSummary:
    data_dir: str
    started_at: datetime
    completed_at: datetime
    skipped_because_non_empty: bool
    existing_db_matches: int
    leagues_attempted: int
    leagues_seeded: int
    leagues_failed: int
    total_created_matches: int
    total_existing_matches: int
    results: list[LeagueBootstrapResult]


def _resolve_bootstrap_leagues(
    leagues: Sequence[str] | None,
) -> list[CsvLeagueSpec]:
    if not leagues:
        return list(DEFAULT_CSV_LEAGUES.values())
    selected: list[CsvLeagueSpec] = []
    seen: set[str] = set()
    for raw in leagues:
        code = raw.strip().upper()
        if not code or code in seen:
            continue
        spec = DEFAULT_CSV_LEAGUES.get(code)
        if spec is None:
            raise ValueError(
                f"Unknown bootstrap league code '{code}'. "
                f"Supported: {', '.join(sorted(DEFAULT_CSV_LEAGUES))}."
            )
        seen.add(code)
        selected.append(spec)
    return selected


def bootstrap_historical_data(
    *,
    data_dir: Path | None = None,
    leagues: Sequence[str] | None = None,
    only_if_empty: bool = False,
    session_factory: Callable[[], Session] = SessionLocal,
) -> BootstrapSummary:
    """Ingest bundled historical CSV directories across all supported leagues.

    Safe to re-run at any time: duplicate matches are skipped by the underlying
    ingestion pipeline, and ``only_if_empty=True`` exits immediately once the
    ``matches`` table already contains rows.
    """
    started_at = datetime.now(UTC)
    root = (
        data_dir
        if data_dir is not None
        else Path(os.getenv("CSV_DATA_DIR", str(DEFAULT_CSV_DATA_DIR)))
    )
    specs = _resolve_bootstrap_leagues(leagues)

    with session_factory() as session:
        existing_db_matches = int(
            session.scalar(select(func.count(Match.id))) or 0
        )

    if only_if_empty and existing_db_matches > 0:
        logger.info(
            "Skipping historical CSV bootstrap: database already has %d matches.",
            existing_db_matches,
        )
        return BootstrapSummary(
            data_dir=str(root),
            started_at=started_at,
            completed_at=datetime.now(UTC),
            skipped_because_non_empty=True,
            existing_db_matches=existing_db_matches,
            leagues_attempted=0,
            leagues_seeded=0,
            leagues_failed=0,
            total_created_matches=0,
            total_existing_matches=0,
            results=[],
        )

    results: list[LeagueBootstrapResult] = []
    leagues_seeded = 0
    leagues_failed = 0
    total_created = 0
    total_existing = 0

    for spec in specs:
        league_dir = root / spec.subdir
        csv_files = (
            sorted(p for p in league_dir.glob("*.csv") if p.is_file())
            if league_dir.is_dir()
            else []
        )
        if not csv_files:
            results.append(
                LeagueBootstrapResult(
                    competition_code=spec.code,
                    competition_name=spec.name,
                    directory=str(league_dir),
                    status="skipped",
                )
            )
            continue

        with session_factory() as session:
            try:
                bulk_result = bulk_ingest_directory(
                    league_dir,
                    session=session,
                    competition_name=spec.name,
                    competition_code=spec.code,
                )
                session.commit()
            except Exception as exc:
                session.rollback()
                logger.exception(
                    "Historical CSV bootstrap failed for %s (%s)",
                    spec.code,
                    league_dir,
                )
                leagues_failed += 1
                results.append(
                    LeagueBootstrapResult(
                        competition_code=spec.code,
                        competition_name=spec.name,
                        directory=str(league_dir),
                        status="error",
                        error=str(exc),
                    )
                )
                continue

        leagues_seeded += 1
        total_created += bulk_result.created_matches
        total_existing += bulk_result.existing_matches
        results.append(
            LeagueBootstrapResult(
                competition_code=spec.code,
                competition_name=spec.name,
                directory=str(league_dir),
                status="seeded",
                files_processed=len(bulk_result.results),
                created_matches=bulk_result.created_matches,
                existing_matches=bulk_result.existing_matches,
                ignored_incomplete_matches=bulk_result.ignored_incomplete_matches,
            )
        )

    return BootstrapSummary(
        data_dir=str(root),
        started_at=started_at,
        completed_at=datetime.now(UTC),
        skipped_because_non_empty=False,
        existing_db_matches=existing_db_matches,
        leagues_attempted=len(specs),
        leagues_seeded=leagues_seeded,
        leagues_failed=leagues_failed,
        total_created_matches=total_created,
        total_existing_matches=total_existing,
        results=results,
    )
