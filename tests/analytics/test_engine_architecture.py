"""Tests verifying the modular analytics engine and pluggable ModelRegistry."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

import pandas as pd
import pytest

from football_analytics.analytics import (
    BaseForecastingModel,
    ExpectedGoals,
    ExperimentRunner,
    ForecastingModel,
    ModelRegistry,
    ModelSpec,
    PredictionEngine,
    default_registry,
    run_walk_forward_backtest,
)
from football_analytics.analytics.math import (
    build_betting_markets,
    fair_decimal_odds,
)
from football_analytics.db.repository import CompletedMatch


class ConstantRateTestModel(BaseForecastingModel):
    """Minimal custom model proving the engine is decoupled from Poisson internals."""

    spec = ModelSpec(
        id="constant-test-v1",
        name="Constant Rate Test Model",
        version="0.1.0",
        family="Test",
        description="Emits constant expected goals and counts recorded results.",
    )

    def __init__(self, *, home_rate: float = 1.6, away_rate: float = 1.1) -> None:
        self._home_rate = home_rate
        self._away_rate = away_rate
        self.recorded_count = 0

    def predict(self, home_team: str, away_team: str) -> ExpectedGoals:
        return ExpectedGoals(home=self._home_rate, away=self._away_rate)

    def record_result(
        self,
        home_team: str,
        away_team: str,
        home_goals: int,
        away_goals: int,
    ) -> None:
        self.recorded_count += 1


class _InMemoryRepo:
    def __init__(self, matches: list[CompletedMatch]) -> None:
        self._matches = matches

    def get_completed_matches(
        self,
        *,
        competition_code: str,
        season_names: Sequence[str] | None = None,
    ) -> list[CompletedMatch]:
        allowed = set(season_names) if season_names else None
        return [
            m
            for m in self._matches
            if m.competition_code == competition_code
            and (allowed is None or m.season_name in allowed)
        ]


def test_default_registry_contains_sequential_poisson_and_rejects_unknown() -> None:
    assert default_registry.default_model_id == "sequential-poisson-v1"
    assert default_registry.has("sequential-poisson-v1")
    spec = default_registry.get_spec("sequential-poisson-v1")
    assert spec.name == "Sequential Independent Poisson Baseline"

    model = default_registry.create("sequential-poisson-v1")
    assert isinstance(model, ForecastingModel)

    with pytest.raises(ValueError, match="Unsupported model_version"):
        default_registry.create("does-not-exist")


def test_pluggable_custom_model_works_across_prediction_backtest_and_experiment() -> (
    None
):
    registry = ModelRegistry()
    registry.register(
        ConstantRateTestModel.spec,
        ConstantRateTestModel,
        is_default=True,
    )

    matches = [
        CompletedMatch(
            match_id=1,
            competition_code="EPL",
            season_name="2024-25",
            match_date=date(2024, 9, 1),
            kickoff_time=None,
            home_team="Arsenal",
            away_team="Chelsea",
            home_goals=2,
            away_goals=1,
            result="H",
            home_half_time_goals=1,
            away_half_time_goals=0,
        ),
        CompletedMatch(
            match_id=2,
            competition_code="EPL",
            season_name="2025-26",
            match_date=date(2025, 9, 1),
            kickoff_time=None,
            home_team="Chelsea",
            away_team="Arsenal",
            home_goals=1,
            away_goals=1,
            result="D",
            home_half_time_goals=0,
            away_half_time_goals=1,
        ),
    ]
    repo = _InMemoryRepo(matches)

    engine = PredictionEngine(registry=registry)
    forecast = engine.predict_fixture(
        repo,
        competition_code="EPL",
        season_names=["2024-25", "2025-26"],
        home_team="Arsenal",
        away_team="Chelsea",
        model_id="constant-test-v1",
        home_rate=2.0,
        away_rate=0.8,
    )
    assert forecast.model_id == "constant-test-v1"
    assert forecast.expected_goals == ExpectedGoals(home=2.0, away=0.8)
    assert forecast.explanation is None

    runner = ExperimentRunner(registry=registry)
    exp = runner.run_experiment(
        repo,
        competition_code="EPL",
        warmup_season_names=["2024-25"],
        evaluation_season_names=["2025-26"],
        model_id="constant-test-v1",
    )
    assert exp.model_id == "constant-test-v1"
    assert exp.evaluation.matches == 1

    frame = pd.DataFrame(
        [
            {
                "Date": "01/09/2024",
                "HomeTeam": "Arsenal",
                "AwayTeam": "Chelsea",
                "FTHG": 2,
                "FTAG": 1,
                "FTR": "H",
            }
        ]
    )
    bt = run_walk_forward_backtest(
        frame,
        model_id="constant-test-v1",
        registry=registry,
    )
    assert len(bt) == 1
    assert bt.iloc[0]["expected_home_goals"] == pytest.approx(1.6)


def test_math_markets_and_fair_odds() -> None:
    assert fair_decimal_odds(0.5) == pytest.approx(2.0)
    assert fair_decimal_odds(0.0) is None

    xg = ExpectedGoals(home=1.5, away=1.2)
    outcomes = xg.score_probability_matrix(max_goals=10).outcome_probabilities()
    markets = build_betting_markets(xg, outcomes)

    assert markets.over_2_5_goals.probability + markets.under_2_5_goals.probability == (
        pytest.approx(1.0)
    )
    assert (
        markets.both_teams_to_score_yes.probability
        + markets.both_teams_to_score_no.probability
        == pytest.approx(1.0)
    )
