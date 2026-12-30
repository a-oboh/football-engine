"""Betting market pricing and half-time calibration utilities."""

from __future__ import annotations

from collections.abc import Sequence
from math import exp

from football_analytics.analytics.domain.types import (
    BettingMarkets,
    ExpectedGoals,
    MarketSelection,
    OutcomeProbabilities,
)
from football_analytics.db.repository import CompletedMatch

from .distributions import poisson_probability

DEFAULT_HALF_TIME_SHARE = 0.44


def fair_decimal_odds(probability: float) -> float | None:
    """Return no-margin decimal fair odds (1 / p), or None when p <= 0."""
    return (1.0 / probability) if probability > 0 else None


def market_selection(probability: float) -> MarketSelection:
    """Build a MarketSelection pairing probability with fair decimal odds."""
    return MarketSelection(
        probability=probability,
        fair_odds=fair_decimal_odds(probability),
    )


def build_betting_markets(
    expected_goals: ExpectedGoals,
    outcomes: OutcomeProbabilities,
) -> BettingMarkets:
    """Derive 1X2, Over/Under 2.5, and BTTS fair markets from goal rates."""
    total_goals = expected_goals.home + expected_goals.away
    under_2_5 = sum(poisson_probability(goals, total_goals) for goals in range(3))
    both_teams_to_score_no = (
        exp(-expected_goals.home) + exp(-expected_goals.away) - exp(-total_goals)
    )

    return BettingMarkets(
        home_win=market_selection(outcomes.home_win),
        draw=market_selection(outcomes.draw),
        away_win=market_selection(outcomes.away_win),
        over_2_5_goals=market_selection(1.0 - under_2_5),
        under_2_5_goals=market_selection(under_2_5),
        both_teams_to_score_yes=market_selection(1.0 - both_teams_to_score_no),
        both_teams_to_score_no=market_selection(both_teams_to_score_no),
    )


def calibrate_half_time_expected_goals(
    matches: Sequence[CompletedMatch],
    *,
    full_time_expected_goals: ExpectedGoals,
    allow_fallback: bool = False,
) -> ExpectedGoals:
    """Scale full-time expectations by empirical half-time scoring share."""
    half_time_matches = [
        match
        for match in matches
        if match.home_half_time_goals is not None
        and match.away_half_time_goals is not None
    ]
    if not half_time_matches:
        if allow_fallback:
            return ExpectedGoals(
                home=full_time_expected_goals.home * DEFAULT_HALF_TIME_SHARE,
                away=full_time_expected_goals.away * DEFAULT_HALF_TIME_SHARE,
            )
        raise ValueError("No half-time results found for the selected seasons")

    home_ht = sum(
        match.home_half_time_goals
        for match in half_time_matches
        if match.home_half_time_goals is not None
    )
    away_ht = sum(
        match.away_half_time_goals
        for match in half_time_matches
        if match.away_half_time_goals is not None
    )
    home_ft = sum(match.home_goals for match in half_time_matches)
    away_ft = sum(match.away_goals for match in half_time_matches)

    return ExpectedGoals(
        home=full_time_expected_goals.home * _scoring_share(home_ht, home_ft),
        away=full_time_expected_goals.away * _scoring_share(away_ht, away_ft),
    )


def _scoring_share(half_time_goals: int, full_time_goals: int) -> float:
    if not full_time_goals:
        return 0.5
    return half_time_goals / full_time_goals
