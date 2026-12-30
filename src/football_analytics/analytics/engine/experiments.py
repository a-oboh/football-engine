"""Model-agnostic walk-forward competition experiments backed by stored history."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from football_analytics.analytics.domain.ports import (
    CompletedMatchRepository,
    ForecastingModel,
)
from football_analytics.analytics.domain.types import CompetitionExperiment
from football_analytics.analytics.domain.validation import validate_season_names
from football_analytics.analytics.evaluation.metrics import (
    evaluate_outcome_probabilities,
)
from football_analytics.analytics.models.registry import ModelRegistry, default_registry

from .backtest import backtest_completed_matches


class ExperimentRunner:
    """Runs warmup + target-season walk-forward experiments for registered models."""

    def __init__(self, registry: ModelRegistry = default_registry) -> None:
        self.registry = registry

    def run_experiment(
        self,
        repository: CompletedMatchRepository,
        *,
        competition_code: str,
        warmup_season_names: Sequence[str],
        evaluation_season_names: Sequence[str],
        model_id: str | None = None,
        model: ForecastingModel | None = None,
        max_goals: int = 10,
        initial_home_goals: float = 1.5,
        initial_away_goals: float = 1.2,
        **model_kwargs: Any,
    ) -> CompetitionExperiment:
        """Warm up on prior seasons and score only separate target seasons."""
        warmup_seasons = validate_season_names(
            warmup_season_names,
            label="warmup_season_names",
        )
        evaluation_seasons = validate_season_names(
            evaluation_season_names,
            label="evaluation_season_names",
        )
        if set(warmup_seasons) & set(evaluation_seasons):
            raise ValueError("Warm-up and evaluation seasons must not overlap")

        matches = repository.get_completed_matches(
            competition_code=competition_code,
            season_names=warmup_seasons + evaluation_seasons,
        )
        if not matches:
            raise ValueError(
                "No matches found for the selected competition and seasons"
            )

        resolved_model_id = model_id or self.registry.default_model_id
        predictions = backtest_completed_matches(
            matches,
            model=model,
            model_id=resolved_model_id,
            registry=self.registry,
            max_goals=max_goals,
            initial_home_goals=initial_home_goals,
            initial_away_goals=initial_away_goals,
            **model_kwargs,
        )
        predictions = predictions.copy()
        predictions.insert(
            0,
            "competition_code",
            [match.competition_code for match in matches],
        )
        predictions.insert(1, "season_name", [match.season_name for match in matches])
        predictions["match_id"] = [match.match_id for match in matches]
        target_predictions = predictions.loc[
            predictions["season_name"].isin(evaluation_seasons)
        ].reset_index(drop=True)
        if target_predictions.empty:
            raise ValueError("No matches found for the evaluation seasons")

        return CompetitionExperiment(
            predictions=target_predictions,
            evaluation=evaluate_outcome_probabilities(target_predictions),
            model_id=resolved_model_id,
        )


_default_experiment_runner = ExperimentRunner(default_registry)


def run_experiment(
    repository: CompletedMatchRepository,
    *,
    competition_code: str,
    warmup_season_names: Sequence[str],
    evaluation_season_names: Sequence[str],
    model_id: str | None = None,
    model: ForecastingModel | None = None,
    max_goals: int = 10,
    initial_home_goals: float = 1.5,
    initial_away_goals: float = 1.2,
    **model_kwargs: Any,
) -> CompetitionExperiment:
    """Run a walk-forward competition experiment with any registered model."""
    return _default_experiment_runner.run_experiment(
        repository,
        competition_code=competition_code,
        warmup_season_names=warmup_season_names,
        evaluation_season_names=evaluation_season_names,
        model_id=model_id,
        model=model,
        max_goals=max_goals,
        initial_home_goals=initial_home_goals,
        initial_away_goals=initial_away_goals,
        **model_kwargs,
    )


def run_poisson_experiment(
    repository: CompletedMatchRepository,
    *,
    competition_code: str,
    warmup_season_names: Sequence[str],
    evaluation_season_names: Sequence[str],
    max_goals: int = 10,
    initial_home_goals: float = 1.5,
    initial_away_goals: float = 1.2,
) -> CompetitionExperiment:
    """Run a walk-forward experiment using the Sequential Poisson baseline."""
    return run_experiment(
        repository,
        competition_code=competition_code,
        warmup_season_names=warmup_season_names,
        evaluation_season_names=evaluation_season_names,
        model_id="sequential-poisson-v1",
        max_goals=max_goals,
        initial_home_goals=initial_home_goals,
        initial_away_goals=initial_away_goals,
    )
