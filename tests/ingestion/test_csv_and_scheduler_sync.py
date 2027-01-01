from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from football_analytics.api.main import create_app
from football_analytics.ingestion.csv_sync import (
    DEFAULT_CSV_LEAGUES,
    build_csv_download_url,
    download_and_ingest_latest_csvs,
    get_current_football_season,
    season_name_to_csv_code,
)
from football_analytics.ingestion.live_sync import LiveSyncError, LiveSyncSummary
from football_analytics.ingestion.scheduler import sync_all_live_leagues

SAMPLE_CSV = (
    b"Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,HTHG,HTAG,HTR\n"
    b"E0,21/08/2026,20:00,Arsenal,Chelsea,2,1,H,1,0,H\n"
)


def test_season_helpers_and_csv_url_builder() -> None:
    assert get_current_football_season(datetime(2026, 12, 25, tzinfo=UTC)) == "2026-27"
    assert get_current_football_season(datetime(2027, 4, 10, tzinfo=UTC)) == "2026-27"
    assert season_name_to_csv_code("2026-27") == ("2627", "2026_27")
    assert season_name_to_csv_code("2025-2026") == ("2526", "2025_26")

    url = build_csv_download_url(DEFAULT_CSV_LEAGUES["EPL"], "2026-27")
    assert url == "https://football-data.co.uk/mmz4281/2627/E0.csv"


def test_download_and_ingest_latest_csvs_handles_changes_and_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ingest_calls: list[tuple[Path, str, str, str]] = []

    def _fake_ingest(
        path: Path,
        *,
        competition_name: str,
        competition_code: str,
        season_name: str,
    ):
        ingest_calls.append((path, competition_name, competition_code, season_name))
        return SimpleNamespace(
            created_matches=1,
            existing_matches=0,
            ignored_incomplete_matches=0,
        )

    monkeypatch.setattr(
        "football_analytics.ingestion.csv_sync.ingest",
        _fake_ingest,
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/E0.csv"):
            return httpx.Response(200, content=SAMPLE_CSV)
        if request.url.path.endswith("/SP1.csv"):
            return httpx.Response(200, content=b"<html><body>Maintenance</body></html>")
        return httpx.Response(404, content=b"Not Found")

    transport = httpx.MockTransport(_handler)
    with httpx.Client(transport=transport) as client:
        # First run: EPL updates & ingests; LA_LIGA rejects HTML cleanly
        first = download_and_ingest_latest_csvs(
            leagues=["EPL", "LA_LIGA"],
            season_name="2026-27",
            data_dir=tmp_path,
            http_client=client,
            record_audit_log=False,
        )
        assert first.leagues_attempted == 2
        assert first.leagues_succeeded == 1
        assert first.leagues_failed == 1
        assert first.total_created_matches == 1
        assert (tmp_path / "epl" / "epl_2026_27.csv").read_bytes() == SAMPLE_CSV
        assert len(ingest_calls) == 1

        # Second run with identical payload: unchanged, skips redundant ingest
        second = download_and_ingest_latest_csvs(
            leagues=["EPL"],
            season_name="2026-27",
            data_dir=tmp_path,
            http_client=client,
            record_audit_log=False,
        )
        assert second.results[0].status == "unchanged"
        assert second.results[0].changed is False
        assert len(ingest_calls) == 1


def test_sync_all_live_leagues_isolates_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _DummySession:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def commit(self):
            return None

        def rollback(self):
            return None

    def _fake_sync(session, *, competition_code: str, season_name: str, **kwargs):
        if competition_code == "LA_LIGA":
            raise LiveSyncError("temporary upstream error")
        return LiveSyncSummary(
            provider="football-data",
            competition_code=competition_code,
            season_name=season_name,
            season_year=2026,
            external_competition_id="PL",
            created_completed_matches=3,
            existing_completed_matches=10,
            upserted_scheduled_fixtures=12,
            requests_used=1,
            requests_remaining=9,
        )

    monkeypatch.setattr(
        "football_analytics.ingestion.scheduler.sync_live_competition_season",
        _fake_sync,
    )

    summary = sync_all_live_leagues(
        leagues=["EPL", "LA_LIGA"],
        season_name="2026-27",
        pace_seconds=0.0,
        session_factory=_DummySession,  # type: ignore[arg-type]
    )
    assert summary.leagues_attempted == 2
    assert summary.leagues_succeeded == 1
    assert summary.leagues_failed == 1
    assert summary.total_created_matches == 3
    assert summary.total_upserted_scheduled_fixtures == 12


def test_cron_http_endpoints_require_admin_key() -> None:
    app = create_app(
        show_internal_details=False,
        admin_api_key="prod-cron-secret",
        enable_background_scheduler=False,
    )
    client = TestClient(app)

    assert client.post("/api/v1/sync/csvs", json={}).status_code == 403
    assert client.post("/api/v1/sync/all", json={}).status_code == 403
