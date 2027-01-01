"""Model-agnostic fixture prediction service backed by chronological match history."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

from football_analytics.analytics.domain.ports import (
    CompletedMatchRepository,
    ForecastingModel,
)
from football_analytics.analytics.domain.types import (
    FixturePrediction,
    HalfTimePrediction,
)
from football_analytics.analytics.domain.validation import (
    validate_fixture_teams,
    validate_season_names,
)
from football_analytics.analytics.math.distributions import (
    most_likely_score,
    rank_scores,
)
from football_analytics.analytics.math.markets import (
    build_betting_markets,
    calibrate_half_time_expected_goals,
)
from football_analytics.analytics.models.registry import ModelRegistry, default_registry


class PredictionEngine:
    """Orchestrates leakage-safe fixture predictions across registered models."""

    def __init__(self, registry: ModelRegistry = default_registry) -> None:
        self.registry = registry

    def predict_fixture(
        self,
        repository: CompletedMatchRepository,
        *,
        competition_code: str,
        season_names: Sequence[str],
        home_team: str,
        away_team: str,
        model_id: str | None = None,
        model: ForecastingModel | None = None,
        max_goals: int = 10,
        initial_home_goals: float = 1.5,
        initial_away_goals: float = 1.2,
        as_of_date: date | None = None,
        exclude_match_id: int | None = None,
        allow_neutral_teams: bool = False,
        top_n_scores: int = 6,
        **model_kwargs: Any,
    ) -> FixturePrediction:
        """Predict a fixture using only completed results prior to `as_of_date`."""
        validate_fixture_teams(home_team=home_team, away_team=away_team)
        selected_seasons = validate_season_names(season_names)
        all_matches = repository.get_completed_matches(
            competition_code=competition_code,
            season_names=selected_seasons,
        )
        if not all_matches:
            raise ValueError("No completed matches found for the selected seasons")

        known_teams = {
            team for match in all_matches for team in (match.home_team, match.away_team)
        }
        unknown_teams = {home_team, away_team} - known_teams
        if unknown_teams and not allow_neutral_teams:
            raise ValueError(
                "Fixture contains teams absent from match history: "
                f"{sorted(unknown_teams)}"
            )

        matches = [
            match
            for match in all_matches
            if (as_of_date is None or match.match_date < as_of_date)
            and (exclude_match_id is None or match.match_id != exclude_match_id)
        ]

        resolved_model_id = model_id or self.registry.default_model_id
        if model is not None:
            active_model = model
        else:
            if resolved_model_id == "sequential-poisson-v1":
                model_kwargs.setdefault("initial_home_goals", initial_home_goals)
                model_kwargs.setdefault("initial_away_goals", initial_away_goals)
            active_model = self.registry.create(resolved_model_id, **model_kwargs)

        for match in matches:
            active_model.record_result(
                match.home_team,
                match.away_team,
                match.home_goals,
                match.away_goals,
            )

        explanation = active_model.explain(home_team, away_team)
        expected_goals = active_model.predict(home_team, away_team)
        score_probabilities = active_model.predict_score_matrix(
            home_team,
            away_team,
            max_goals=max_goals,
        )
        half_time_expected_goals = calibrate_half_time_expected_goals(
            matches,
            full_time_expected_goals=expected_goals,
            allow_fallback=(as_of_date is not None or allow_neutral_teams),
        )
        half_time_scores = half_time_expected_goals.score_probability_matrix(
            max_goals=max_goals
        )
        outcomes = score_probabilities.outcome_probabilities()
        ranked_scores = rank_scores(score_probabilities, limit=max(1, top_n_scores))

        return FixturePrediction(
            competition_code=competition_code,
            home_team=home_team,
            away_team=away_team,
            expected_goals=expected_goals,
            outcomes=outcomes,
            score_probabilities=score_probabilities,
            full_time_score=ranked_scores[0],
            half_time=HalfTimePrediction(
                expected_goals=half_time_expected_goals,
                score=most_likely_score(half_time_scores),
            ),
            markets=build_betting_markets(expected_goals, outcomes),
            explanation=explanation,
            top_scores=ranked_scores,
            model_id=resolved_model_id,
        )


_default_prediction_engine = PredictionEngine(default_registry)


def predict_fixture(
    repository: CompletedMatchRepository,
    *,
    competition_code: str,
    season_names: Sequence[str],
    home_team: str,
    away_team: str,
    model_id: str | None = None,
    model: ForecastingModel | None = None,
    max_goals: int = 10,
    initial_home_goals: float = 1.5,
    initial_away_goals: float = 1.2,
    as_of_date: date | None = None,
    exclude_match_id: int | None = None,
    allow_neutral_teams: bool = False,
    top_n_scores: int = 6,
    **model_kwargs: Any,
) -> FixturePrediction:
    """Predict a fixture using the default PredictionEngine and ModelRegistry."""
    return _default_prediction_engine.predict_fixture(
        repository,
        competition_code=competition_code,
        season_names=season_names,
        home_team=home_team,
        away_team=away_team,
        model_id=model_id,
        model=model,
        max_goals=max_goals,
        initial_home_goals=initial_home_goals,
        initial_away_goals=initial_away_goals,
        as_of_date=as_of_date,
        exclude_match_id=exclude_match_id,
        allow_neutral_teams=allow_neutral_teams,
        top_n_scores=top_n_scores,
        **model_kwargs,
    )
