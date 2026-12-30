"""Statistical distributions and betting market pricing utilities."""

from .distributions import most_likely_score, poisson_probability, rank_scores
from .markets import (
    DEFAULT_HALF_TIME_SHARE,
    build_betting_markets,
    calibrate_half_time_expected_goals,
    fair_decimal_odds,
    market_selection,
)

__all__ = [
    "DEFAULT_HALF_TIME_SHARE",
    "build_betting_markets",
    "calibrate_half_time_expected_goals",
    "fair_decimal_odds",
    "market_selection",
    "most_likely_score",
    "poisson_probability",
    "rank_scores",
]
