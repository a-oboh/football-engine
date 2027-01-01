"""Domain ports (Protocols) decoupling the analytics engine from storage and models."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from football_analytics.db.repository import CompletedMatch

from .types import (
    ExpectedGoals,
    MatchupExplanation,
    ScoreProbabilityMatrix,
)


class CompletedMatchRepository(Protocol):
    """Repository port required to load chronological match history."""

    def get_completed_matches(
        self,
        *,
        competition_code: str,
        season_names: Sequence[str] | None = None,
    ) -> list[CompletedMatch]: ...


# Alias kept for backward compatibility with older imports.
CompletedHistoryRepository = CompletedMatchRepository


@runtime_checkable
class ForecastingModel(Protocol):
    """Contract implemented by every sequential football forecasting model."""

    def predict(self, home_team: str, away_team: str) -> ExpectedGoals:
        """Estimate expected goals strictly from results recorded so far."""
        ...

    def predict_score_matrix(
        self,
        home_team: str,
        away_team: str,
        *,
        max_goals: int = 10,
    ) -> ScoreProbabilityMatrix:
        """Return a joint score probability grid up to `max_goals` per side."""
        ...

    def explain(self, home_team: str, away_team: str) -> MatchupExplanation | None:
        """Return an optional explainable decomposition of the matchup."""
        ...

    def record_result(
        self,
        home_team: str,
        away_team: str,
        home_goals: int,
        away_goals: int,
    ) -> None:
        """Update internal model state after a completed match."""
        ...
