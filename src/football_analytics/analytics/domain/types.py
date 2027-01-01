"""Core domain value objects for forecasting, pricing, and evaluation."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import exp, factorial
from typing import Any

import pandas as pd

from .validation import (
    is_finite_number,
    validate_non_negative_int,
    validate_score_index,
)


@dataclass(frozen=True)
class ModelSpec:
    """Declarative metadata describing a registered forecasting model."""

    id: str
    name: str
    version: str
    family: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)
    assumptions: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    data_leakage_policy: str = ""


@dataclass(frozen=True)
class ExpectedGoals:
    """Expected full-time or half-time goal rates for home and away teams."""

    home: float
    away: float

    def __post_init__(self) -> None:
        if not is_finite_number(self.home) or not is_finite_number(self.away):
            raise ValueError("Expected goals must be finite numbers")
        if self.home < 0 or self.away < 0:
            raise ValueError("Expected goals must not be negative")

    def score_probability_matrix(
        self,
        *,
        max_goals: int = 10,
    ) -> ScoreProbabilityMatrix:
        """Return finite independent Poisson score probabilities."""
        return ScoreProbabilityMatrix.from_expected_goals(self, max_goals=max_goals)


@dataclass(frozen=True)
class OutcomeProbabilities:
    """Home/draw/away probabilities summed over a finite score matrix."""

    home_win: float
    draw: float
    away_win: float
    total_probability_mass: float


@dataclass(frozen=True)
class TeamVenueStrength:
    """Venue-specific scoring and conceding rates used by a Poisson model."""

    matches_played: int
    goals_for: int
    goals_against: int
    goals_for_per_match: float | None
    goals_against_per_match: float | None
    attack_multiplier: float
    defence_multiplier: float
    used_neutral_fallback: bool


@dataclass(frozen=True)
class MatchupExplanation:
    """Explainable breakdown of how expected goals were calculated."""

    total_league_matches: int
    league_home_goals: float
    league_away_goals: float
    used_initial_league_rates: bool
    home_team_home_strength: TeamVenueStrength
    away_team_away_strength: TeamVenueStrength


@dataclass(frozen=True)
class ScoreProbabilityMatrix:
    """Finite, truncated joint score probabilities for one match.

    ``probabilities[home_goals][away_goals]`` stores the joint probability for
    that exact score. Because the grid only covers ``0..max_goals``, values are
    intentionally not renormalized to 1.0.
    """

    max_goals: int
    probabilities: tuple[tuple[float, ...], ...]

    @classmethod
    def from_expected_goals(
        cls,
        expected_goals: ExpectedGoals,
        *,
        max_goals: int = 10,
    ) -> ScoreProbabilityMatrix:
        """Build a finite independent Poisson joint score matrix."""
        validate_non_negative_int(max_goals, label="max_goals")

        home_probabilities = tuple(
            exp(-expected_goals.home) * expected_goals.home**goals / factorial(goals)
            for goals in range(max_goals + 1)
        )
        away_probabilities = tuple(
            exp(-expected_goals.away) * expected_goals.away**goals / factorial(goals)
            for goals in range(max_goals + 1)
        )

        return cls(
            max_goals=max_goals,
            probabilities=tuple(
                tuple(
                    home_probability * away_probability
                    for away_probability in away_probabilities
                )
                for home_probability in home_probabilities
            ),
        )

    @property
    def shape(self) -> tuple[int, int]:
        size = self.max_goals + 1
        return (size, size)

    @property
    def total_probability_mass(self) -> float:
        """Return the unnormalized probability mass retained by the finite grid."""
        return sum(sum(row) for row in self.probabilities)

    def probability(self, home_goals: int, away_goals: int) -> float:
        """Return the finite-matrix probability for one exact score."""
        validate_score_index(home_goals, self.max_goals, label="home_goals")
        validate_score_index(away_goals, self.max_goals, label="away_goals")
        return self.probabilities[home_goals][away_goals]

    def outcome_probabilities(self) -> OutcomeProbabilities:
        """Aggregate the finite score matrix into home/draw/away probabilities."""
        home_win = 0.0
        draw = 0.0
        away_win = 0.0

        for home_goals, row in enumerate(self.probabilities):
            for away_goals, probability in enumerate(row):
                if home_goals > away_goals:
                    home_win += probability
                elif home_goals == away_goals:
                    draw += probability
                else:
                    away_win += probability

        return OutcomeProbabilities(
            home_win=home_win,
            draw=draw,
            away_win=away_win,
            total_probability_mass=home_win + draw + away_win,
        )


@dataclass(frozen=True)
class PredictedScore:
    """An exact score and its probability from a finite probability matrix."""

    home_goals: int
    away_goals: int
    probability: float


@dataclass(frozen=True)
class HalfTimePrediction:
    """Half-time forecast calibrated from observed half-time scoring rates."""

    expected_goals: ExpectedGoals
    score: PredictedScore


@dataclass(frozen=True)
class MarketSelection:
    """A model probability and its corresponding no-margin decimal price."""

    probability: float
    fair_odds: float | None


@dataclass(frozen=True)
class BettingMarkets:
    """Core full-time betting markets derived from the match goal distribution."""

    home_win: MarketSelection
    draw: MarketSelection
    away_win: MarketSelection
    over_2_5_goals: MarketSelection
    under_2_5_goals: MarketSelection
    both_teams_to_score_yes: MarketSelection
    both_teams_to_score_no: MarketSelection


@dataclass(frozen=True)
class FixturePrediction:
    """Score and betting-market forecast for one fixture."""

    competition_code: str
    home_team: str
    away_team: str
    expected_goals: ExpectedGoals
    outcomes: OutcomeProbabilities
    score_probabilities: ScoreProbabilityMatrix
    full_time_score: PredictedScore
    half_time: HalfTimePrediction
    markets: BettingMarkets
    explanation: MatchupExplanation | None = None
    top_scores: tuple[PredictedScore, ...] = ()
    model_id: str = "sequential-poisson-v1"


@dataclass(frozen=True)
class OutcomeEvaluation:
    """Aggregate quality metrics for a set of H/D/A predictions."""

    matches: int
    log_loss: float
    brier_score: float
    accuracy: float
    mean_probability_mass: float


@dataclass(frozen=True)
class CalibrationBin:
    """Reliability curve bucket comparing predicted probability to empirical rate."""

    bin_index: int
    bin_lower: float
    bin_upper: float
    sample_count: int
    mean_predicted_probability: float
    observed_frequency: float


@dataclass(frozen=True)
class OutcomeFrequencySummary:
    """Predicted vs. observed frequencies across Home Win, Draw, and Away Win."""

    predicted_home: float
    predicted_draw: float
    predicted_away: float
    observed_home: float
    observed_draw: float
    observed_away: float


@dataclass(frozen=True)
class CompetitionExperiment:
    """Predictions and metrics for one competition's target seasons."""

    predictions: pd.DataFrame
    evaluation: OutcomeEvaluation
    model_id: str = "sequential-poisson-v1"
