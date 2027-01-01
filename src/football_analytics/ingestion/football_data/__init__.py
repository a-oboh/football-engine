"""Live football data ingestion from football-data.org (v4)."""

from .client import (
    DEFAULT_FOOTBALL_DATA_BASE_URL,
    FootballDataAccessError,
    FootballDataClient,
    FootballDataError,
    FootballDataRateLimitError,
    get_football_data_api_key,
)
from .mapper import (
    DEFAULT_FOOTBALL_DATA_LEAGUES,
    FootballDataLeagueSpec,
    season_name_to_football_data_year,
)
from .sync import FootballDataSyncSummary, sync_football_data_season

__all__ = [
    "DEFAULT_FOOTBALL_DATA_BASE_URL",
    "DEFAULT_FOOTBALL_DATA_LEAGUES",
    "FootballDataAccessError",
    "FootballDataClient",
    "FootballDataError",
    "FootballDataLeagueSpec",
    "FootballDataRateLimitError",
    "FootballDataSyncSummary",
    "get_football_data_api_key",
    "season_name_to_football_data_year",
    "sync_football_data_season",
]
