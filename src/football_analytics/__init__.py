"""Command-line entry point for football analytics."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from football_analytics.analytics import predict_fixture
from football_analytics.db.repository import FootballRepository
from football_analytics.db.session import SessionLocal
from football_analytics.ingestion.api_football import ApiFootballClient
from football_analytics.ingestion.bootstrap import bootstrap_historical_data
from football_analytics.ingestion.bulk import bulk_ingest
from football_analytics.ingestion.csv_sync import download_and_ingest_latest_csvs
from football_analytics.ingestion.live_sync import sync_live_competition_season
from football_analytics.ingestion.pipeline import ingest
from football_analytics.ingestion.scheduler import sync_all_live_leagues


def main() -> None:
    """Run the ingestion, live sync, API server, or fixture-prediction command."""
    parser = argparse.ArgumentParser(prog="football-analytics")
    subcommands = parser.add_subparsers(dest="command", required=True)

    ingest_parser = subcommands.add_parser("ingest", help="Ingest completed matches")
    ingest_parser.add_argument("path", type=Path)
    _add_competition_arguments(ingest_parser, multiple_seasons=False)

    bulk_ingest_parser = subcommands.add_parser(
        "bulk-ingest",
        help="Ingest every season CSV in one directory",
    )
    bulk_ingest_parser.add_argument("directory", type=Path)
    bulk_ingest_parser.add_argument("--competition-name", required=True)
    bulk_ingest_parser.add_argument("--competition-code", required=True)

    bootstrap_parser = subcommands.add_parser(
        "bootstrap-data",
        help="Idempotently seed historical CSVs for all leagues into the database",
    )
    bootstrap_parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Root directory for league CSVs (defaults to CSV_DATA_DIR)",
    )
    bootstrap_parser.add_argument(
        "--league",
        action="append",
        dest="leagues",
        default=None,
        help="Repeat to seed specific leagues (defaults to all supported leagues)",
    )
    bootstrap_parser.add_argument(
        "--only-if-empty",
        action="store_true",
        help="Skip seeding immediately if the matches table already contains rows",
    )

    sync_parser = subcommands.add_parser(
        "sync-fixtures",
        help=(
            "Sync completed matches and scheduled fixtures "
            "(football-data.org primary, api-football.com fallback)"
        ),
    )
    sync_parser.add_argument("--competition-code", required=True)
    sync_parser.add_argument("--season", required=True)
    sync_parser.add_argument(
        "--provider",
        choices=("auto", "football-data", "api-football"),
        default="auto",
        help="Live data provider (default: auto -> football-data.org with api-football fallback)",
    )
    sync_parser.add_argument("--competition-name", default=None)
    sync_parser.add_argument("--football-data-code", default=None)
    sync_parser.add_argument("--league-id", type=int, default=None)
    sync_parser.add_argument("--include-odds", action="store_true")
    sync_parser.add_argument("--include-stats", action="store_true")
    sync_parser.add_argument(
        "--max-stats-requests",
        type=int,
        default=5,
        help="Maximum /fixtures/statistics requests per sync (default: 5)",
    )
    sync_parser.add_argument(
        "--max-odds-pages",
        type=int,
        default=2,
        help="Maximum /odds pages per sync (default: 2)",
    )

    sync_csvs_parser = subcommands.add_parser(
        "sync-csvs",
        help="Download latest season CSV files from football-data.co.uk and ingest",
    )
    sync_csvs_parser.add_argument(
        "--league",
        action="append",
        dest="leagues",
        default=None,
        help="Repeat for specific league codes (defaults to LIVE_SYNC_LEAGUES or all)",
    )
    sync_csvs_parser.add_argument(
        "--season",
        default=None,
        help="Season name e.g. 2026-27 (defaults to LIVE_SYNC_SEASON or current season)",
    )
    sync_csvs_parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Root directory for league CSVs (defaults to CSV_DATA_DIR or src/data/raw)",
    )
    sync_csvs_parser.add_argument(
        "--download-only",
        action="store_true",
        help="Download CSVs to disk without running DB ingestion",
    )
    sync_csvs_parser.add_argument(
        "--force-ingest",
        action="store_true",
        help="Ingest downloaded CSVs even when file content hash is unchanged",
    )

    sync_all_parser = subcommands.add_parser(
        "sync-all",
        help="Sync completed matches and upcoming fixtures across all configured leagues",
    )
    sync_all_parser.add_argument(
        "--league",
        action="append",
        dest="leagues",
        default=None,
        help="Repeat for specific league codes (defaults to LIVE_SYNC_LEAGUES or all)",
    )
    sync_all_parser.add_argument(
        "--season",
        default=None,
        help="Season name e.g. 2026-27 (defaults to LIVE_SYNC_SEASON or current season)",
    )
    sync_all_parser.add_argument(
        "--provider",
        choices=("auto", "football-data", "api-football"),
        default="auto",
        help="Live API provider (default: auto -> football-data.org with fallback)",
    )
    sync_all_parser.add_argument("--include-odds", action="store_true")
    sync_all_parser.add_argument("--include-stats", action="store_true")
    sync_all_parser.add_argument("--max-stats-requests", type=int, default=5)
    sync_all_parser.add_argument("--max-odds-pages", type=int, default=2)
    sync_all_parser.add_argument(
        "--pace-seconds",
        type=float,
        default=1.5,
        help="Delay between league API requests to stay under rate limits (default: 1.5s)",
    )

    subcommands.add_parser(
        "api-status",
        help="Check API-Football subscription plan and daily quota (0 quota cost)",
    )

    predict_parser = subcommands.add_parser(
        "predict",
        help="Predict an upcoming fixture",
    )
    _add_competition_arguments(predict_parser, multiple_seasons=True)
    predict_parser.add_argument("--home-team", required=True)
    predict_parser.add_argument("--away-team", required=True)
    predict_parser.add_argument("--max-goals", type=int, default=10)

    serve_parser = subcommands.add_parser(
        "serve",
        help="Run the Football Engine Lab FastAPI server (/api/v1)",
    )
    serve_parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    serve_parser.add_argument(
        "--port",
        type=int,
        default=int(os.getenv("PORT", "8000")),
    )
    serve_parser.add_argument(
        "--workers",
        type=int,
        default=max(1, int(os.getenv("WEB_CONCURRENCY", "1"))),
        help="Number of uvicorn worker processes (default: WEB_CONCURRENCY or 1)",
    )
    serve_parser.add_argument(
        "--proxy-headers",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Trust X-Forwarded-For / X-Forwarded-Proto headers from reverse proxies",
    )
    serve_parser.add_argument(
        "--forwarded-allow-ips",
        default=os.getenv("FORWARDED_ALLOW_IPS", "*"),
        help="Trusted proxy IPs for forwarded headers (default: '*')",
    )
    serve_parser.add_argument(
        "--reload",
        action="store_true",
        help="Enable auto-reload for local development",
    )

    arguments = parser.parse_args()
    if arguments.command == "ingest":
        result = ingest(
            arguments.path,
            competition_name=arguments.competition_name,
            competition_code=arguments.competition_code,
            season_name=arguments.season,
        )
        print(
            json.dumps(
                {
                    "competition_code": result.competition_code,
                    "season_name": result.season_name,
                    "created_matches": result.created_matches,
                    "existing_matches": result.existing_matches,
                    "ignored_incomplete_matches": result.ignored_incomplete_matches,
                },
                indent=2,
            )
        )
        return

    if arguments.command == "bulk-ingest":
        result = bulk_ingest(
            arguments.directory,
            competition_name=arguments.competition_name,
            competition_code=arguments.competition_code,
        )
        print(
            json.dumps(
                {
                    "created_matches": result.created_matches,
                    "existing_matches": result.existing_matches,
                    "ignored_incomplete_matches": result.ignored_incomplete_matches,
                    "files": [
                        {
                            "path": str(path),
                            "season_name": ingestion.season_name,
                            "created_matches": ingestion.created_matches,
                            "existing_matches": ingestion.existing_matches,
                        }
                        for path, ingestion in result.results
                    ],
                },
                indent=2,
            )
        )
        return

    if arguments.command == "bootstrap-data":
        summary = bootstrap_historical_data(
            data_dir=arguments.data_dir,
            leagues=arguments.leagues,
            only_if_empty=arguments.only_if_empty,
        )
        print(
            json.dumps(
                {
                    "data_dir": summary.data_dir,
                    "started_at": summary.started_at.isoformat(),
                    "completed_at": summary.completed_at.isoformat(),
                    "skipped_because_non_empty": summary.skipped_because_non_empty,
                    "existing_db_matches": summary.existing_db_matches,
                    "leagues_attempted": summary.leagues_attempted,
                    "leagues_seeded": summary.leagues_seeded,
                    "leagues_failed": summary.leagues_failed,
                    "total_created_matches": summary.total_created_matches,
                    "total_existing_matches": summary.total_existing_matches,
                    "results": [
                        {
                            "competition_code": item.competition_code,
                            "competition_name": item.competition_name,
                            "directory": item.directory,
                            "status": item.status,
                            "files_processed": item.files_processed,
                            "created_matches": item.created_matches,
                            "existing_matches": item.existing_matches,
                            "ignored_incomplete_matches": (
                                item.ignored_incomplete_matches
                            ),
                            "error": item.error,
                        }
                        for item in summary.results
                    ],
                },
                indent=2,
            )
        )
        if summary.leagues_failed > 0 and summary.leagues_seeded == 0:
            sys.exit(1)
        return

    if arguments.command == "api-status":
        status = ApiFootballClient().fetch_status()
        print(
            json.dumps(
                {
                    "plan": status.plan,
                    "active": status.active,
                    "end": status.end,
                    "requests_current": status.requests_current,
                    "requests_limit_day": status.requests_limit_day,
                    "requests_remaining": status.requests_remaining,
                },
                indent=2,
            )
        )
        return

    if arguments.command == "sync-fixtures":
        with SessionLocal() as session:
            summary = sync_live_competition_season(
                session,
                competition_code=arguments.competition_code,
                season_name=arguments.season,
                provider=arguments.provider,
                competition_name=arguments.competition_name,
                football_data_code=arguments.football_data_code,
                api_football_league_id=arguments.league_id,
                include_odds=arguments.include_odds,
                include_statistics_for_new=arguments.include_stats,
                max_stats_requests=arguments.max_stats_requests,
                max_odds_pages=arguments.max_odds_pages,
            )
            session.commit()
        print(
            json.dumps(
                {
                    "provider": summary.provider,
                    "competition_code": summary.competition_code,
                    "season_name": summary.season_name,
                    "season_year": summary.season_year,
                    "external_competition_id": summary.external_competition_id,
                    "created_completed_matches": summary.created_completed_matches,
                    "existing_completed_matches": summary.existing_completed_matches,
                    "upserted_scheduled_fixtures": summary.upserted_scheduled_fixtures,
                    "synced_odds_records": summary.synced_odds_records,
                    "requests_used": summary.requests_used,
                    "stats_fetched": summary.stats_fetched,
                    "stats_skipped_due_to_budget": summary.stats_skipped_due_to_budget,
                    "requests_remaining": summary.requests_remaining,
                    "fallback_used": summary.fallback_used,
                    "fallback_reason": summary.fallback_reason,
                },
                indent=2,
            )
        )
        return

    if arguments.command == "sync-csvs":
        summary = download_and_ingest_latest_csvs(
            leagues=arguments.leagues,
            season_name=arguments.season,
            data_dir=arguments.data_dir,
            ingest_after_download=not arguments.download_only,
            force_ingest_unchanged=arguments.force_ingest,
        )
        print(
            json.dumps(
                {
                    "season_name": summary.season_name,
                    "started_at": summary.started_at.isoformat(),
                    "completed_at": summary.completed_at.isoformat(),
                    "leagues_attempted": summary.leagues_attempted,
                    "leagues_succeeded": summary.leagues_succeeded,
                    "leagues_failed": summary.leagues_failed,
                    "total_created_matches": summary.total_created_matches,
                    "total_existing_matches": summary.total_existing_matches,
                    "results": [
                        {
                            "competition_code": item.competition_code,
                            "competition_name": item.competition_name,
                            "source_url": item.source_url,
                            "file_path": item.file_path,
                            "status": item.status,
                            "changed": item.changed,
                            "downloaded_bytes": item.downloaded_bytes,
                            "created_matches": item.created_matches,
                            "existing_matches": item.existing_matches,
                            "error": item.error,
                        }
                        for item in summary.results
                    ],
                },
                indent=2,
            )
        )
        if summary.leagues_attempted > 0 and summary.leagues_succeeded == 0:
            sys.exit(1)
        return

    if arguments.command == "sync-all":
        summary = sync_all_live_leagues(
            leagues=arguments.leagues,
            season_name=arguments.season,
            provider=arguments.provider,
            include_odds=arguments.include_odds,
            include_statistics_for_new=arguments.include_stats,
            max_stats_requests=arguments.max_stats_requests,
            max_odds_pages=arguments.max_odds_pages,
            pace_seconds=arguments.pace_seconds,
        )
        print(
            json.dumps(
                {
                    "season_name": summary.season_name,
                    "provider_requested": summary.provider_requested,
                    "started_at": summary.started_at.isoformat(),
                    "completed_at": summary.completed_at.isoformat(),
                    "leagues_attempted": summary.leagues_attempted,
                    "leagues_succeeded": summary.leagues_succeeded,
                    "leagues_failed": summary.leagues_failed,
                    "total_created_matches": summary.total_created_matches,
                    "total_upserted_scheduled_fixtures": (
                        summary.total_upserted_scheduled_fixtures
                    ),
                    "results": [
                        {
                            "competition_code": item.competition_code,
                            "status": item.status,
                            "provider": item.provider,
                            "created_completed_matches": item.created_completed_matches,
                            "existing_completed_matches": (
                                item.existing_completed_matches
                            ),
                            "upserted_scheduled_fixtures": (
                                item.upserted_scheduled_fixtures
                            ),
                            "synced_odds_records": item.synced_odds_records,
                            "requests_used": item.requests_used,
                            "requests_remaining": item.requests_remaining,
                            "fallback_used": item.fallback_used,
                            "error": item.error,
                        }
                        for item in summary.results
                    ],
                },
                indent=2,
            )
        )
        if summary.leagues_attempted > 0 and summary.leagues_succeeded == 0:
            sys.exit(1)
        return

    if arguments.command == "serve":
        import uvicorn

        uvicorn.run(
            "football_analytics.api.main:create_app",
            factory=True,
            host=arguments.host,
            port=arguments.port,
            workers=1 if arguments.reload else arguments.workers,
            proxy_headers=arguments.proxy_headers,
            forwarded_allow_ips=arguments.forwarded_allow_ips,
            reload=arguments.reload,
        )
        return

    with SessionLocal() as session:
        prediction = predict_fixture(
            FootballRepository(session),
            competition_code=arguments.competition_code,
            season_names=arguments.season,
            home_team=arguments.home_team,
            away_team=arguments.away_team,
            max_goals=arguments.max_goals,
        )
    print(
        json.dumps(
            {
                "competition_code": prediction.competition_code,
                "home_team": prediction.home_team,
                "away_team": prediction.away_team,
                "expected_home_goals": prediction.expected_goals.home,
                "expected_away_goals": prediction.expected_goals.away,
                "predicted_full_time_score": {
                    "FTHG": prediction.full_time_score.home_goals,
                    "FTAG": prediction.full_time_score.away_goals,
                    "probability": prediction.full_time_score.probability,
                },
                "predicted_half_time_score": {
                    "HTHG": prediction.half_time.score.home_goals,
                    "HTAG": prediction.half_time.score.away_goals,
                    "expected_home_goals": prediction.half_time.expected_goals.home,
                    "expected_away_goals": prediction.half_time.expected_goals.away,
                    "probability": prediction.half_time.score.probability,
                },
                "home_win_probability": prediction.outcomes.home_win,
                "draw_probability": prediction.outcomes.draw,
                "away_win_probability": prediction.outcomes.away_win,
                "probability_mass": prediction.outcomes.total_probability_mass,
                "markets": {
                    "home_win": _market_json(prediction.markets.home_win),
                    "draw": _market_json(prediction.markets.draw),
                    "away_win": _market_json(prediction.markets.away_win),
                    "over_2_5_goals": _market_json(
                        prediction.markets.over_2_5_goals
                    ),
                    "under_2_5_goals": _market_json(
                        prediction.markets.under_2_5_goals
                    ),
                    "both_teams_to_score_yes": _market_json(
                        prediction.markets.both_teams_to_score_yes
                    ),
                    "both_teams_to_score_no": _market_json(
                        prediction.markets.both_teams_to_score_no
                    ),
                },
            },
            indent=2,
        )
    )


def _add_competition_arguments(
    parser: argparse.ArgumentParser,
    *,
    multiple_seasons: bool,
) -> None:
    parser.add_argument("--competition-code", required=True)
    if multiple_seasons:
        parser.add_argument(
            "--season",
            action="append",
            required=True,
            help="Repeat for each historical season to include",
        )
    else:
        parser.add_argument("--season", required=True)
        parser.add_argument("--competition-name", required=True)


def _market_json(market) -> dict[str, float | None]:
    return {
        "probability": market.probability,
        "fair_odds": market.fair_odds,
    }
