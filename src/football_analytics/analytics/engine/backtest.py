"""Model-agnostic chronological walk-forward backtesting engine."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pandas as pd

from football_analytics.analytics.domain.ports import ForecastingModel
from football_analytics.analytics.domain.validation import (
    sort_match_frame_chronologically,
    validate_match_frame,
)
from football_analytics.analytics.models.registry import ModelRegistry, default_registry
from football_analytics.db.repository import CompletedMatch


def run_walk_forward_backtest(
    matches: pd.DataFrame,
    *,
    model: ForecastingModel | None = None,
    model_id: str | None = None,
    registry: ModelRegistry = default_registry,
    max_goals: int = 10,
    **model_kwargs: Any,
) -> pd.DataFrame:
    """Return leakage-safe walk-forward predictions for any ForecastingModel.

    Matches are stably ordered by `Date` (`dd/mm/YYYY`). Each match is
    predicted strictly before its actual scoreline is recorded into model state.
    """
    validate_match_frame(matches, empty_message="Cannot backtest an empty dataset.")
    work = sort_match_frame_chronologically(matches)

    active_model = (
        model
        if model is not None
        else registry.create(model_id, **model_kwargs)
    )
    predictions: list[dict[str, object]] = []

    for _, match in work.iterrows():
        home_team = match["HomeTeam"]
        away_team = match["AwayTeam"]
        expected_goals = active_model.predict(home_team, away_team)
        outcomes = active_model.predict_score_matrix(
            home_team,
            away_team,
            max_goals=max_goals,
        ).outcome_probabilities()

        predictions.append(
            {
                "match_date": match["_match_date"],
                "home_team": home_team,
                "away_team": away_team,
                "home_goals": int(match["FTHG"]),
                "away_goals": int(match["FTAG"]),
                "result": match["FTR"],
                "expected_home_goals": expected_goals.home,
                "expected_away_goals": expected_goals.away,
                "home_win_probability": outcomes.home_win,
                "draw_probability": outcomes.draw,
                "away_win_probability": outcomes.away_win,
                "probability_mass": outcomes.total_probability_mass,
            }
        )

        active_model.record_result(
            home_team,
            away_team,
            home_goals=int(match["FTHG"]),
            away_goals=int(match["FTAG"]),
        )

    return pd.DataFrame(predictions)


def backtest_sequential_poisson(
    matches: pd.DataFrame,
    *,
    max_goals: int = 10,
    initial_home_goals: float = 1.5,
    initial_away_goals: float = 1.2,
) -> pd.DataFrame:
    """Backtest the default Sequential Poisson baseline on a match DataFrame."""
    return run_walk_forward_backtest(
        matches,
        model_id="sequential-poisson-v1",
        max_goals=max_goals,
        initial_home_goals=initial_home_goals,
        initial_away_goals=initial_away_goals,
    )


def backtest_completed_matches(
    matches: Sequence[CompletedMatch],
    *,
    model: ForecastingModel | None = None,
    model_id: str | None = None,
    registry: ModelRegistry = default_registry,
    max_goals: int = 10,
    initial_home_goals: float = 1.5,
    initial_away_goals: float = 1.2,
    **model_kwargs: Any,
) -> pd.DataFrame:
    """Backtest any registered forecasting model using canonical DB match records."""
    if not matches:
        raise ValueError("Cannot backtest an empty match history.")

    frame = pd.DataFrame(
        [
            {
                "Date": match.match_date.strftime("%d/%m/%Y"),
                "HomeTeam": match.home_team,
                "AwayTeam": match.away_team,
                "FTHG": match.home_goals,
                "FTAG": match.away_goals,
                "FTR": match.result,
            }
            for match in matches
        ]
    )
    resolved_model_id = model_id or registry.default_model_id
    if model is None and resolved_model_id == "sequential-poisson-v1":
        model_kwargs.setdefault("initial_home_goals", initial_home_goals)
        model_kwargs.setdefault("initial_away_goals", initial_away_goals)

    return run_walk_forward_backtest(
        frame,
        model=model,
        model_id=resolved_model_id,
        registry=registry,
        max_goals=max_goals,
        **model_kwargs,
    )
