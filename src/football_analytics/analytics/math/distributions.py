"""Statistical distribution primitives for goal-count football models."""

from __future__ import annotations

from math import exp, factorial
from numbers import Integral
from typing import TYPE_CHECKING

from football_analytics.analytics.domain.validation import is_finite_number

if TYPE_CHECKING:
    from football_analytics.analytics.domain.types import (
        PredictedScore,
        ScoreProbabilityMatrix,
    )


def poisson_probability(goals: int, expected_goals: float) -> float:
    """Return the Poisson probability P(X = goals | lambda = expected_goals)."""
    if not isinstance(goals, Integral) or isinstance(goals, bool):
        raise ValueError("goals must be an integer")
    if goals < 0:
        raise ValueError("goals must not be negative")
    if not is_finite_number(expected_goals):
        raise ValueError("expected_goals must be a finite number")
    if expected_goals < 0:
        raise ValueError("expected_goals must not be negative")

    return exp(-expected_goals) * expected_goals**goals / factorial(goals)


def rank_scores(
    matrix: ScoreProbabilityMatrix,
    *,
    limit: int = 6,
) -> tuple[PredictedScore, ...]:
    """Return the top `limit` exact scores ordered by probability descending."""
    from football_analytics.analytics.domain.types import PredictedScore

    all_scores = [
        PredictedScore(
            home_goals=home_goals,
            away_goals=away_goals,
            probability=probability,
        )
        for home_goals, row in enumerate(matrix.probabilities)
        for away_goals, probability in enumerate(row)
    ]
    all_scores.sort(
        key=lambda item: (
            -item.probability,
            item.home_goals + item.away_goals,
            item.home_goals,
        )
    )
    return tuple(all_scores[: max(1, limit)])


def most_likely_score(matrix: ScoreProbabilityMatrix) -> PredictedScore:
    """Return the single modal scoreline from a finite score matrix."""
    from football_analytics.analytics.domain.types import PredictedScore

    home_goals, away_goals, probability = max(
        (
            (home_goals, away_goals, probability)
            for home_goals, row in enumerate(matrix.probabilities)
            for away_goals, probability in enumerate(row)
        ),
        key=lambda score: score[2],
    )
    return PredictedScore(
        home_goals=home_goals,
        away_goals=away_goals,
        probability=probability,
    )
