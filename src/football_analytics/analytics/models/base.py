"""Base class for sequential football forecasting models."""

from __future__ import annotations

from abc import ABC, abstractmethod

from football_analytics.analytics.domain.types import (
    ExpectedGoals,
    MatchupExplanation,
    ModelSpec,
    ScoreProbabilityMatrix,
)


class BaseForecastingModel(ABC):
    """Abstract base class implementing default score-matrix projection."""

    spec: ModelSpec

    @abstractmethod
    def predict(self, home_team: str, away_team: str) -> ExpectedGoals:
        """Estimate expected goals strictly from results recorded so far."""

    def predict_score_matrix(
        self,
        home_team: str,
        away_team: str,
        *,
        max_goals: int = 10,
    ) -> ScoreProbabilityMatrix:
        """Project expected goals onto a finite score matrix.

        Models with correlated low-score adjustments (e.g. Dixon-Coles) can
        override this method while reusing the rest of the prediction engine.
        """
        return self.predict(home_team, away_team).score_probability_matrix(
            max_goals=max_goals
        )

    def explain(self, home_team: str, away_team: str) -> MatchupExplanation | None:
        """Return an optional explainable rate decomposition for a matchup."""
        return None

    @abstractmethod
    def record_result(
        self,
        home_team: str,
        away_team: str,
        home_goals: int,
        away_goals: int,
    ) -> None:
        """Update internal model state after a completed match."""
