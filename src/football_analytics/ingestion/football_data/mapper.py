"""Mapping helpers from football-data.org v4 payloads into canonical domain structures."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC

from football_analytics.ingestion.api_football.mapper import (
    compute_match_result,
    season_name_to_api_year,
)

from .schemas import FootballDataMatchItem, FootballDataTeamRef

COMPLETED_STATUSES = {"FINISHED"}
UPCOMING_OR_LIVE_STATUSES = {
    "SCHEDULED",
    "TIMED",
    "IN_PLAY",
    "PAUSED",
    "POSTPONED",
}

_STATUS_SHORT_MAP: dict[str, str] = {
    "FINISHED": "FT",
    "SCHEDULED": "NS",
    "TIMED": "NS",
    "POSTPONED": "PST",
    "IN_PLAY": "LIVE",
    "PAUSED": "HT",
    "SUSPENDED": "SUSP",
    "CANCELLED": "CANC",
    "AWARDED": "AWD",
}


@dataclass(frozen=True)
class FootballDataLeagueSpec:
    code: str
    name: str
    football_data_code: str
    country: str


DEFAULT_FOOTBALL_DATA_LEAGUES: dict[str, FootballDataLeagueSpec] = {
    "EPL": FootballDataLeagueSpec(
        code="EPL",
        name="Premier League",
        football_data_code="PL",
        country="England",
    ),
    "LA_LIGA": FootballDataLeagueSpec(
        code="LA_LIGA",
        name="La Liga",
        football_data_code="PD",
        country="Spain",
    ),
    "ITALY_SERIE_A": FootballDataLeagueSpec(
        code="ITALY_SERIE_A",
        name="Serie A",
        football_data_code="SA",
        country="Italy",
    ),
    "BUNDESLIGA": FootballDataLeagueSpec(
        code="BUNDESLIGA",
        name="Bundesliga",
        football_data_code="BL1",
        country="Germany",
    ),
    "LIGUE_1": FootballDataLeagueSpec(
        code="LIGUE_1",
        name="Ligue 1",
        football_data_code="FL1",
        country="France",
    ),
    "ENG_CHAMP": FootballDataLeagueSpec(
        code="ENG_CHAMP",
        name="Championship",
        football_data_code="ELC",
        country="England",
    ),
}


def season_name_to_football_data_year(season_name: str) -> int:
    """Convert canonical season ('2026-27') to football-data.org 4-digit start year (2026)."""
    return season_name_to_api_year(season_name)


def resolve_team_names(team: FootballDataTeamRef) -> tuple[str, tuple[str, ...]]:
    """Return (primary_name, alias_names) preferring concise shortName over full FC name."""
    short_name = (team.shortName or "").strip()
    full_name = (team.name or "").strip()
    primary = short_name or full_name
    if not primary:
        raise ValueError("football-data.org team payload is missing name and shortName")
    aliases: list[str] = []
    if full_name and full_name != primary:
        aliases.append(full_name)
    if short_name and short_name != primary:
        aliases.append(short_name)
    return primary, tuple(aliases)


def extract_main_referee(item: FootballDataMatchItem) -> str | None:
    """Extract the primary referee name from a football-data.org match item."""
    if not item.referees:
        return None
    for ref in item.referees:
        if ref.type and ref.type.upper() == "REFEREE" and ref.name:
            cleaned = ref.name.strip()
            if cleaned:
                return cleaned
    for ref in item.referees:
        if ref.name and ref.name.strip():
            return ref.name.strip()
    return None


def map_status_short(status: str) -> str:
    return _STATUS_SHORT_MAP.get(status.strip().upper(), status.strip().upper()[:16])


def extract_completed_match_fields(
    item: FootballDataMatchItem,
) -> dict[str, object]:
    """Transform a completed football-data.org match into `Match` creation fields."""
    if item.status.upper() not in COMPLETED_STATUSES:
        raise ValueError(
            f"Match {item.id} is not completed (status={item.status})"
        )

    ft_home = item.score.fullTime.home
    ft_away = item.score.fullTime.away
    if ft_home is None or ft_away is None:
        raise ValueError(f"Completed match {item.id} is missing fullTime goals")

    ht_home = item.score.halfTime.home
    ht_away = item.score.halfTime.away
    ht_result = (
        compute_match_result(ht_home, ht_away)
        if ht_home is not None and ht_away is not None
        else None
    )

    dt_utc = item.utcDate.astimezone(UTC)
    return {
        "football_data_match_id": item.id,
        "match_date": dt_utc.date(),
        "kickoff_time": dt_utc.time().replace(tzinfo=None),
        "home_goals": int(ft_home),
        "away_goals": int(ft_away),
        "result": compute_match_result(int(ft_home), int(ft_away)),
        "home_half_time_goals": int(ht_home) if ht_home is not None else None,
        "away_half_time_goals": int(ht_away) if ht_away is not None else None,
        "half_time_result": ht_result,
        "referee_name": extract_main_referee(item),
    }


def extract_scheduled_fixture_fields(
    item: FootballDataMatchItem,
) -> dict[str, object]:
    """Transform a football-data.org match into `ScheduledFixture` upsert fields."""
    dt_utc = item.utcDate.astimezone(UTC)
    round_name = (
        f"Matchday {item.matchday}"
        if item.matchday is not None
        else (item.stage.replace("_", " ").title() if item.stage else None)
    )
    return {
        "football_data_match_id": item.id,
        "match_date": dt_utc.date(),
        "kickoff_time": dt_utc.time().replace(tzinfo=None),
        "status_short": map_status_short(item.status),
        "referee_name": extract_main_referee(item),
        "venue_name": item.venue.strip() if item.venue else None,
        "round_name": round_name,
    }
