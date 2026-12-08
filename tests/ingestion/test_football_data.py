from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from football_analytics.db.base import Base
from football_analytics.db.models import Match, ScheduledFixture, Team, TeamAlias
from football_analytics.db.repository import FootballRepository
from football_analytics.ingestion.api_football import ApiFootballClient
from football_analytics.ingestion.football_data import (
    FootballDataClient,
    sync_football_data_season,
)
from football_analytics.ingestion.live_sync import (
    LiveSyncRateLimitError,
    sync_live_competition_season,
)


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def _fd_transport_factory(
    payload: dict[str, object],
    *,
    status_code: int = 200,
    available_minute: str = "9",
):
    def _transport(
        url: str,
        headers: Mapping[str, str],
    ) -> tuple[int, Mapping[str, str], bytes]:
        assert headers.get("X-Auth-Token") == "test-fd-token"
        return (
            status_code,
            {
                "X-Requests-Available-Minute": available_minute,
                "X-RequestCounter-Reset": "45",
            },
            json.dumps(payload).encode("utf-8"),
        )

    return _transport


def _af_transport_factory(payload: dict[str, object]):
    def _transport(
        url: str,
        headers: Mapping[str, str],
    ) -> tuple[int, Mapping[str, str], bytes]:
        assert headers.get("x-apisports-key") == "test-af-key"
        return (
            200,
            {
                "x-ratelimit-requests-remaining": "80",
                "x-ratelimit-requests-limit": "100",
            },
            json.dumps(payload).encode("utf-8"),
        )

    return _transport


def test_football_data_sync_reconciles_csv_teams_and_separates_finished_from_upcoming(
    session: Session,
) -> None:
    repo = FootballRepository(session)
    comp = repo.get_or_create_competition(name="Premier League", code="EPL")
    season = repo.get_or_create_season(competition=comp, name="2026-27")

    # Pre-seed canonical CSV team names
    man_utd = repo.get_or_create_team("Man United")
    arsenal = repo.get_or_create_team("Arsenal")
    coventry = repo.get_or_create_team("Coventry")
    repo.create_match(
        season_id=season.id,
        home_team_id=arsenal.id,
        away_team_id=coventry.id,
        referee_id=None,
        match_date=date(2026, 8, 21),
        kickoff_time=None,
        home_goals=3,
        away_goals=0,
        result="H",
        home_half_time_goals=2,
        away_half_time_goals=0,
        half_time_result="H",
    )
    session.flush()

    fd_payload = {
        "competition": {
            "id": 2021,
            "name": "Premier League",
            "code": "PL",
            "emblem": "https://crests.football-data.org/PL.png",
        },
        "matches": [
            {
                "id": 500001,
                "utcDate": "2026-08-21T19:00:00Z",
                "status": "FINISHED",
                "matchday": 1,
                "stage": "REGULAR_SEASON",
                "homeTeam": {
                    "id": 57,
                    "name": "Arsenal FC",
                    "shortName": "Arsenal",
                    "tla": "ARS",
                    "crest": "https://crests.football-data.org/57.svg",
                },
                "awayTeam": {
                    "id": 1076,
                    "name": "Coventry City FC",
                    "shortName": "Coventry",
                    "tla": "COV",
                    "crest": "https://crests.football-data.org/1076.svg",
                },
                "score": {
                    "winner": "HOME_TEAM",
                    "fullTime": {"home": 3, "away": 0},
                    "halfTime": {"home": 2, "away": 0},
                },
                "referees": [
                    {"id": 1, "name": "Thomas Bramall", "type": "REFEREE"}
                ],
            },
            {
                "id": 500002,
                "utcDate": "2026-08-29T14:00:00Z",
                "status": "FINISHED",
                "matchday": 2,
                "stage": "REGULAR_SEASON",
                "homeTeam": {
                    "id": 66,
                    "name": "Manchester United FC",
                    "shortName": "Man United",
                    "tla": "MUN",
                    "crest": "https://crests.football-data.org/66.svg",
                },
                "awayTeam": {
                    "id": 1076,
                    "name": "Coventry City FC",
                    "shortName": "Coventry",
                    "tla": "COV",
                },
                "score": {
                    "winner": "HOME_TEAM",
                    "fullTime": {"home": 2, "away": 1},
                    "halfTime": {"home": 1, "away": 0},
                },
                "referees": [],
            },
            {
                "id": 500003,
                "utcDate": "2026-12-12T15:00:00Z",
                "status": "TIMED",
                "matchday": 15,
                "stage": "REGULAR_SEASON",
                "homeTeam": {
                    "id": 1076,
                    "name": "Coventry City FC",
                    "shortName": "Coventry",
                    "tla": "COV",
                },
                "awayTeam": {
                    "id": 57,
                    "name": "Arsenal FC",
                    "shortName": "Arsenal",
                    "tla": "ARS",
                },
                "score": {
                    "fullTime": {"home": None, "away": None},
                    "halfTime": {"home": None, "away": None},
                },
                "referees": [],
            },
        ],
    }

    client = FootballDataClient(
        api_key="test-fd-token",
        transport=_fd_transport_factory(fd_payload),
    )
    summary = sync_football_data_season(
        session,
        client,
        competition_code="EPL",
        season_name="2026-27",
    )
    session.commit()

    assert summary.competition_code == "EPL"
    assert summary.football_data_code == "PL"
    assert summary.season_year == 2026
    assert summary.existing_completed_matches == 1  # Arsenal vs Coventry CSV match deduped
    assert summary.created_completed_matches == 1  # Man United vs Coventry
    assert summary.upserted_scheduled_fixtures == 1  # Coventry vs Arsenal upcoming
    assert summary.requests_used == 1
    assert summary.requests_remaining == 9

    # Zero duplicate teams created
    all_teams = session.scalars(select(Team).order_by(Team.name)).all()
    assert [t.name for t in all_teams] == ["Arsenal", "Coventry", "Man United"]
    assert man_utd.football_data_id == 66
    assert coventry.football_data_id == 1076

    aliases = {a.alias for a in session.scalars(select(TeamAlias)).all()}
    assert "Coventry City FC" in aliases
    assert "Manchester United FC" in aliases

    # Scheduled upcoming fixture stored with football_data_match_id and nullable api_football_fixture_id
    upcoming = repo.list_scheduled_fixtures(
        competition_code="EPL",
        season_name="2026-27",
        include_completed=False,
    )
    assert len(upcoming) == 1
    assert upcoming[0].football_data_match_id == 500003
    assert upcoming[0].api_football_fixture_id is None
    assert upcoming[0].home_team == "Coventry"
    assert upcoming[0].away_team == "Arsenal"
    assert upcoming[0].round_name == "Matchday 15"
    assert upcoming[0].status_short == "NS"

    # Sync log records provider="football-data"
    logs = repo.list_sync_logs(limit=5)
    assert len(logs) == 1
    assert logs[0].provider == "football-data"
    assert logs[0].endpoint == "/competitions/PL/matches"

    # Idempotent re-sync creates zero duplicates
    summary2 = sync_football_data_season(
        session,
        client,
        competition_code="EPL",
        season_name="2026-27",
    )
    session.commit()
    assert summary2.created_completed_matches == 0
    assert summary2.existing_completed_matches == 2
    assert len(session.scalars(select(Match)).all()) == 2
    assert len(session.scalars(select(ScheduledFixture)).all()) == 3


def test_live_sync_auto_falls_back_to_api_football_on_access_error(
    session: Session,
) -> None:
    fd_client = FootballDataClient(
        api_key="test-fd-token",
        transport=_fd_transport_factory(
            {"message": "The resource you are looking for is restricted."},
            status_code=403,
        ),
    )
    af_payload = {
        "get": "fixtures",
        "parameters": {"league": "39", "season": "2024"},
        "errors": [],
        "results": 1,
        "response": [
            {
                "fixture": {
                    "id": 999001,
                    "referee": "Michael Oliver, England",
                    "timezone": "UTC",
                    "date": "2024-08-17T14:00:00+00:00",
                    "venue": {"id": 1, "name": "Emirates Stadium", "city": "London"},
                    "status": {"long": "Match Finished", "short": "FT", "elapsed": 90},
                },
                "league": {
                    "id": 39,
                    "name": "Premier League",
                    "country": "England",
                    "logo": "https://media.api-sports.io/football/leagues/39.png",
                    "season": 2024,
                    "round": "Regular Season - 1",
                },
                "teams": {
                    "home": {"id": 42, "name": "Arsenal", "logo": None, "winner": True},
                    "away": {
                        "id": 39,
                        "name": "Wolverhampton Wanderers",
                        "logo": None,
                        "winner": False,
                    },
                },
                "goals": {"home": 2, "away": 0},
                "score": {
                    "halftime": {"home": 1, "away": 0},
                    "fulltime": {"home": 2, "away": 0},
                },
            }
        ],
    }
    af_client = ApiFootballClient(
        api_key="test-af-key",
        transport=_af_transport_factory(af_payload),
    )

    summary = sync_live_competition_season(
        session,
        competition_code="EPL",
        season_name="2024-25",
        provider="auto",
        football_data_client=fd_client,
        api_football_client=af_client,
    )
    session.commit()

    assert summary.provider == "api-football"
    assert summary.fallback_used is True
    assert summary.fallback_reason is not None
    assert "403" in summary.fallback_reason
    assert summary.created_completed_matches == 1


def test_live_sync_football_data_429_raises_rate_limit_error(
    session: Session,
) -> None:
    fd_client = FootballDataClient(
        api_key="test-fd-token",
        transport=_fd_transport_factory(
            {"message": "You reached your request limit."},
            status_code=429,
            available_minute="0",
        ),
    )

    with pytest.raises(LiveSyncRateLimitError):
        sync_live_competition_season(
            session,
            competition_code="EPL",
            season_name="2026-27",
            provider="football-data",
            football_data_client=fd_client,
        )
