"""Transactional synchronization workflows for football-data.org v4."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from football_analytics.db.repository import FootballRepository

from .client import FootballDataClient
from .mapper import (
    COMPLETED_STATUSES,
    DEFAULT_FOOTBALL_DATA_LEAGUES,
    UPCOMING_OR_LIVE_STATUSES,
    extract_completed_match_fields,
    extract_scheduled_fixture_fields,
    resolve_team_names,
    season_name_to_football_data_year,
)


@dataclass(frozen=True)
class FootballDataSyncSummary:
    competition_code: str
    season_name: str
    football_data_code: str
    season_year: int
    created_completed_matches: int
    existing_completed_matches: int
    upserted_scheduled_fixtures: int
    requests_remaining: int | None
    requests_used: int = 0


def sync_football_data_season(
    session: Session,
    client: FootballDataClient,
    *,
    competition_code: str,
    season_name: str,
    competition_name: str | None = None,
    football_data_code: str | None = None,
) -> FootballDataSyncSummary:
    """Sync completed matches and upcoming scheduled fixtures from football-data.org v4."""
    code = competition_code.strip().upper()
    default_spec = DEFAULT_FOOTBALL_DATA_LEAGUES.get(code)
    resolved_fd_code = (
        football_data_code.strip().upper()
        if football_data_code
        else (default_spec.football_data_code if default_spec else None)
    )
    if not resolved_fd_code:
        raise ValueError(
            f"Unknown football-data.org competition code for '{code}'. "
            "Pass football_data_code explicitly (e.g. 'PL', 'PD', 'SA', 'BL1', 'FL1', 'ELC')."
        )
    resolved_name = competition_name or (default_spec.name if default_spec else code)
    season_year = season_name_to_football_data_year(season_name)

    requests_before = client.requests_made
    payload, remaining = client.fetch_competition_matches(
        competition_code=resolved_fd_code,
        season_year=season_year,
    )

    repository = FootballRepository(session)
    competition = repository.get_or_create_competition(
        name=resolved_name,
        code=code,
        football_data_code=resolved_fd_code,
        country=default_spec.country if default_spec else None,
        logo_url=payload.competition.emblem if payload.competition else None,
    )
    season = repository.get_or_create_season(
        competition=competition,
        name=season_name,
        api_football_year=season_year,
    )

    created_completed = 0
    existing_completed = 0
    upserted_scheduled = 0

    for item in payload.matches:
        # Skip placeholder matches without resolved teams (e.g. TBD knockout ties)
        if (
            not (item.homeTeam.shortName or item.homeTeam.name)
            or not (item.awayTeam.shortName or item.awayTeam.name)
        ):
            continue

        home_primary, home_aliases = resolve_team_names(item.homeTeam)
        away_primary, away_aliases = resolve_team_names(item.awayTeam)

        home_team = repository.get_or_create_team(
            home_primary,
            football_data_id=item.homeTeam.id,
            alias_names=home_aliases,
            short_code=item.homeTeam.tla,
            logo_url=item.homeTeam.crest,
            source="football_data",
        )
        away_team = repository.get_or_create_team(
            away_primary,
            football_data_id=item.awayTeam.id,
            alias_names=away_aliases,
            short_code=item.awayTeam.tla,
            logo_url=item.awayTeam.crest,
            source="football_data",
        )

        status_upper = item.status.strip().upper()
        if (
            status_upper in COMPLETED_STATUSES
            and item.score.fullTime.home is not None
            and item.score.fullTime.away is not None
        ):
            match_fields = extract_completed_match_fields(item)
            referee_name = match_fields.pop("referee_name")
            referee = (
                repository.get_or_create_referee(str(referee_name))
                if referee_name
                else None
            )
            match, created = repository.get_or_create_match(
                season_id=season.id,
                home_team_id=home_team.id,
                away_team_id=away_team.id,
                referee_id=referee.id if referee else None,
                **match_fields,  # type: ignore[arg-type]
            )
            if created:
                created_completed += 1
            else:
                existing_completed += 1

            sched_fields = extract_scheduled_fixture_fields(item)
            repository.upsert_scheduled_fixture(
                season_id=season.id,
                home_team_id=home_team.id,
                away_team_id=away_team.id,
                completed_match_id=match.id,
                **sched_fields,  # type: ignore[arg-type]
            )
        elif status_upper in UPCOMING_OR_LIVE_STATUSES:
            sched_fields = extract_scheduled_fixture_fields(item)
            repository.upsert_scheduled_fixture(
                season_id=season.id,
                home_team_id=home_team.id,
                away_team_id=away_team.id,
                **sched_fields,  # type: ignore[arg-type]
            )
            upserted_scheduled += 1

    requests_used = client.requests_made - requests_before

    repository.record_sync_log(
        provider="football-data",
        endpoint=f"/competitions/{resolved_fd_code}/matches",
        competition_code=code,
        season_name=season_name,
        status="success",
        requests_remaining=remaining,
        records_processed=len(payload.matches),
        details={
            "created_completed_matches": created_completed,
            "existing_completed_matches": existing_completed,
            "upserted_scheduled_fixtures": upserted_scheduled,
            "requests_used": requests_used,
            "football_data_code": resolved_fd_code,
        },
    )

    return FootballDataSyncSummary(
        competition_code=code,
        season_name=season_name,
        football_data_code=resolved_fd_code,
        season_year=season_year,
        created_completed_matches=created_completed,
        existing_completed_matches=existing_completed,
        upserted_scheduled_fixtures=upserted_scheduled,
        requests_remaining=remaining,
        requests_used=requests_used,
    )
