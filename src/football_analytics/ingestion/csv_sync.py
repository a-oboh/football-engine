"""Automated CSV download and ingestion from football-data.co.uk."""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx

from football_analytics.db.repository import FootballRepository
from football_analytics.db.session import SessionLocal
from football_analytics.ingestion.pipeline import ingest

logger = logging.getLogger(__name__)

DEFAULT_CSV_BASE_URL = "https://football-data.co.uk/mmz4281"
DEFAULT_CSV_DATA_DIR = Path("src/data/raw")


@dataclass(frozen=True)
class CsvLeagueSpec:
    code: str
    name: str
    division_code: str
    subdir: str
    file_prefix: str


DEFAULT_CSV_LEAGUES: dict[str, CsvLeagueSpec] = {
    "EPL": CsvLeagueSpec(
        code="EPL",
        name="Premier League",
        division_code="E0",
        subdir="epl",
        file_prefix="epl",
    ),
    "ENG_CHAMP": CsvLeagueSpec(
        code="ENG_CHAMP",
        name="Championship",
        division_code="E1",
        subdir="eng_championship",
        file_prefix="eng_champ",
    ),
    "LA_LIGA": CsvLeagueSpec(
        code="LA_LIGA",
        name="La Liga",
        division_code="SP1",
        subdir="la_liga",
        file_prefix="laliga",
    ),
    "ITALY_SERIE_A": CsvLeagueSpec(
        code="ITALY_SERIE_A",
        name="Serie A",
        division_code="I1",
        subdir="italy_serie_a",
        file_prefix="italy_serie_a",
    ),
    "BUNDESLIGA": CsvLeagueSpec(
        code="BUNDESLIGA",
        name="Bundesliga",
        division_code="D1",
        subdir="bundesliga",
        file_prefix="bundesliga",
    ),
    "LIGUE_1": CsvLeagueSpec(
        code="LIGUE_1",
        name="Ligue 1",
        division_code="F1",
        subdir="ligue_1",
        file_prefix="ligue_1",
    ),
}


@dataclass(frozen=True)
class LeagueCsvSyncResult:
    competition_code: str
    competition_name: str
    season_name: str
    source_url: str
    file_path: str
    status: str  # "updated", "unchanged", "error"
    downloaded_bytes: int = 0
    changed: bool = False
    created_matches: int = 0
    existing_matches: int = 0
    ignored_incomplete_matches: int = 0
    error: str | None = None


@dataclass(frozen=True)
class CsvSyncBatchSummary:
    season_name: str
    started_at: datetime
    completed_at: datetime
    leagues_attempted: int
    leagues_succeeded: int
    leagues_failed: int
    total_created_matches: int
    total_existing_matches: int
    results: list[LeagueCsvSyncResult]


def get_current_football_season(now: datetime | None = None) -> str:
    """Resolve canonical European football season ('YYYY-YY', starting in July)."""
    current = now or datetime.now(UTC)
    start_year = current.year if current.month >= 7 else current.year - 1
    return f"{start_year}-{str((start_year + 1) % 100).zfill(2)}"


def season_name_to_csv_code(season_name: str) -> tuple[str, str]:
    """Convert '2026-27' (or '2026-2027') to ('2627', '2026_27')."""
    cleaned = season_name.strip().replace("/", "-").replace("_", "-")
    parts = cleaned.split("-")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise ValueError(
            f"Invalid season format '{season_name}'. Expected e.g. '2026-27'."
        )
    start_year = int(parts[0])
    if start_year < 1990 or start_year > 2100:
        raise ValueError(f"Unsupported season start year in '{season_name}'.")
    end_yy = int(parts[1]) % 100
    expected_end = (start_year + 1) % 100
    if end_yy != expected_end:
        raise ValueError(
            f"Season '{season_name}' end year does not follow {start_year}."
        )
    url_code = f"{str(start_year % 100).zfill(2)}{str(end_yy).zfill(2)}"
    file_suffix = f"{start_year}_{str(end_yy).zfill(2)}"
    return url_code, file_suffix


def build_csv_download_url(
    spec: CsvLeagueSpec,
    season_name: str,
    *,
    base_url: str | None = None,
) -> str:
    """Build the football-data.co.uk CSV URL for one competition season."""
    resolved_base = (
        base_url or os.getenv("CSV_SOURCE_BASE_URL", DEFAULT_CSV_BASE_URL)
    ).rstrip("/")
    url_code, _ = season_name_to_csv_code(season_name)
    return f"{resolved_base}/{url_code}/{spec.division_code}.csv"


def _validate_csv_payload(content: bytes) -> None:
    if not content or len(content) < 32:
        raise ValueError("Downloaded CSV payload is empty.")
    first_line = content.splitlines()[0].decode("utf-8-sig", errors="replace")
    lower_line = first_line.lower()
    if "<html" in lower_line or "<!doctype" in lower_line:
        raise ValueError("Upstream returned HTML instead of a CSV file.")
    required_cols = {"date", "hometeam", "awayteam", "fthg", "ftag", "ftr"}
    header_cols = {col.strip().lower() for col in first_line.split(",")}
    missing = required_cols - header_cols
    if missing:
        raise ValueError(
            f"Downloaded CSV is missing required columns: {sorted(missing)}"
        )


def _atomic_write_bytes(target: Path, content: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def resolve_configured_leagues(
    leagues: list[str] | None = None,
    *,
    env_var: str = "LIVE_SYNC_LEAGUES",
) -> list[str]:
    """Return ordered uppercase league codes from explicit arg or env var."""
    if leagues:
        raw_codes = [c.strip().upper() for c in leagues if c.strip()]
    else:
        raw_env = os.getenv(env_var, "").strip()
        if raw_env:
            raw_codes = [c.strip().upper() for c in raw_env.split(",") if c.strip()]
        else:
            raw_codes = list(DEFAULT_CSV_LEAGUES.keys())
    deduped: list[str] = []
    for code in raw_codes:
        if code not in deduped:
            deduped.append(code)
    return deduped


def resolve_configured_season(season_name: str | None = None) -> str:
    """Return explicit season, LIVE_SYNC_SEASON env var, or current season."""
    if season_name and season_name.strip():
        return season_name.strip()
    env_season = os.getenv("LIVE_SYNC_SEASON", "").strip()
    if env_season:
        return env_season
    return get_current_football_season()


def download_and_ingest_latest_csvs(
    *,
    leagues: list[str] | None = None,
    season_name: str | None = None,
    data_dir: Path | None = None,
    base_url: str | None = None,
    ingest_after_download: bool = True,
    force_ingest_unchanged: bool = False,
    http_client: httpx.Client | None = None,
    record_audit_log: bool = True,
) -> CsvSyncBatchSummary:
    """Download the latest season CSV for each league and ingest new matches."""
    started_at = datetime.now(UTC)
    resolved_season = resolve_configured_season(season_name)
    resolved_leagues = resolve_configured_leagues(leagues)
    resolved_dir = data_dir or Path(
        os.getenv("CSV_DATA_DIR", str(DEFAULT_CSV_DATA_DIR))
    )
    _, file_suffix = season_name_to_csv_code(resolved_season)

    owned_client = http_client is None
    client = http_client or httpx.Client(
        timeout=30.0,
        follow_redirects=True,
        headers={
            "User-Agent": "football-quant-csv-sync/1.0 (+https://football-data.co.uk)",
            "Accept": "text/csv,text/plain,*/*",
        },
    )

    results: list[LeagueCsvSyncResult] = []
    try:
        for code in resolved_leagues:
            spec = DEFAULT_CSV_LEAGUES.get(code)
            if spec is None:
                results.append(
                    LeagueCsvSyncResult(
                        competition_code=code,
                        competition_name=code,
                        season_name=resolved_season,
                        source_url="",
                        file_path="",
                        status="error",
                        error=f"No football-data.co.uk CSV mapping for '{code}'.",
                    )
                )
                continue

            url = build_csv_download_url(spec, resolved_season, base_url=base_url)
            target_path = (
                resolved_dir
                / spec.subdir
                / f"{spec.file_prefix}_{file_suffix}.csv"
            )
            try:
                resp = client.get(url)
                if resp.status_code >= 400:
                    raise RuntimeError(
                        f"HTTP {resp.status_code} downloading {url}"
                    )
                content = resp.content
                _validate_csv_payload(content)

                new_digest = hashlib.sha256(content).hexdigest()
                old_digest = (
                    hashlib.sha256(target_path.read_bytes()).hexdigest()
                    if target_path.exists()
                    else None
                )
                changed = new_digest != old_digest
                if changed:
                    _atomic_write_bytes(target_path, content)

                created = 0
                existing = 0
                ignored = 0
                if ingest_after_download and (changed or force_ingest_unchanged):
                    ingestion = ingest(
                        target_path,
                        competition_name=spec.name,
                        competition_code=spec.code,
                        season_name=resolved_season,
                    )
                    created = ingestion.created_matches
                    existing = ingestion.existing_matches
                    ignored = ingestion.ignored_incomplete_matches

                status = "updated" if changed else "unchanged"
                if record_audit_log:
                    _write_csv_audit_log(
                        endpoint=f"/mmz4281/{spec.division_code}.csv",
                        competition_code=spec.code,
                        season_name=resolved_season,
                        status="ok",
                        records_processed=created,
                    )
                results.append(
                    LeagueCsvSyncResult(
                        competition_code=spec.code,
                        competition_name=spec.name,
                        season_name=resolved_season,
                        source_url=url,
                        file_path=str(target_path),
                        status=status,
                        downloaded_bytes=len(content),
                        changed=changed,
                        created_matches=created,
                        existing_matches=existing,
                        ignored_incomplete_matches=ignored,
                    )
                )
            except Exception as err:
                logger.warning(
                    "CSV sync failed for %s (%s): %s",
                    spec.code,
                    resolved_season,
                    err,
                )
                if record_audit_log:
                    _write_csv_audit_log(
                        endpoint=f"/mmz4281/{spec.division_code}.csv",
                        competition_code=spec.code,
                        season_name=resolved_season,
                        status="error",
                        records_processed=0,
                    )
                results.append(
                    LeagueCsvSyncResult(
                        competition_code=spec.code,
                        competition_name=spec.name,
                        season_name=resolved_season,
                        source_url=url,
                        file_path=str(target_path),
                        status="error",
                        error=str(err),
                    )
                )
    finally:
        if owned_client:
            client.close()

    completed_at = datetime.now(UTC)
    succeeded = sum(1 for r in results if r.status != "error")
    failed = sum(1 for r in results if r.status == "error")
    return CsvSyncBatchSummary(
        season_name=resolved_season,
        started_at=started_at,
        completed_at=completed_at,
        leagues_attempted=len(results),
        leagues_succeeded=succeeded,
        leagues_failed=failed,
        total_created_matches=sum(r.created_matches for r in results),
        total_existing_matches=sum(r.existing_matches for r in results),
        results=results,
    )


def _write_csv_audit_log(
    *,
    endpoint: str,
    competition_code: str,
    season_name: str,
    status: str,
    records_processed: int,
) -> None:
    try:
        with SessionLocal() as session:
            FootballRepository(session).record_api_sync_log(
                provider="football_data_csv",
                endpoint=endpoint,
                competition_code=competition_code,
                season_name=season_name,
                status=status,
                requests_remaining=None,
                records_processed=records_processed,
            )
            session.commit()
    except Exception:
        logger.debug("Skipping CSV audit log write", exc_info=True)
