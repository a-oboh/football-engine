"""Walk-forward evaluation request and response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class EvaluationRequest(BaseModel):
    """Parameters for running a chronological walk-forward backtest evaluation.

    The model is warmed up on `warmup_seasons` and then evaluates every match in
    `evaluation_seasons` strictly in chronological order, updating team and league
    state after each match is scored.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "competition_code": "EPL",
                    "warmup_seasons": ["2024-25"],
                    "evaluation_seasons": ["2025-26"],
                    "model_version": "sequential-poisson-v1",
                    "max_goals": 10,
                    "save_snapshot": True,
                }
            ]
        }
    )

    competition_code: str = Field(
        ...,
        min_length=1,
        description="Competition code to evaluate (e.g. 'EPL').",
        examples=["EPL"],
    )
    warmup_seasons: list[str] = Field(
        ...,
        min_length=1,
        description=(
            "Initial season(s) used strictly to warm up team attack/defence "
            "multipliers before scoring begins. Must not overlap with "
            "`evaluation_seasons`."
        ),
        examples=[["2024-25"]],
    )
    evaluation_seasons: list[str] = Field(
        ...,
        min_length=1,
        description=(
            "Target out-of-sample season(s) evaluated walk-forward match by "
            "match. Must be disjoint from `warmup_seasons`."
        ),
        examples=[["2025-26"]],
    )
    model_version: str = Field(
        default="sequential-poisson-v1",
        description="Forecasting model identifier to backtest.",
        examples=["sequential-poisson-v1"],
    )
    max_goals: int = Field(
        default=10,
        ge=4,
        le=15,
        description=(
            "Maximum goals per team on the discrete score matrix grid [0..max_goals]."
        ),
        examples=[10],
    )
    save_snapshot: bool = Field(
        default=True,
        description=(
            "Whether to persist an immutable evaluation snapshot with a "
            "shareable permalink `slug`."
        ),
        examples=[True],
    )

    @model_validator(mode="after")
    def validate_disjoint_seasons(self) -> EvaluationRequest:
        overlap = set(self.warmup_seasons) & set(self.evaluation_seasons)
        if overlap:
            msg = (
                "warmup_seasons and evaluation_seasons must not overlap: "
                f"{sorted(overlap)}"
            )
            raise ValueError(msg)
        return self


class OutcomeMetricsSchema(BaseModel):
    """Proper scoring rules and classification accuracy over evaluated 1X2 forecasts."""

    matches: int = Field(
        ...,
        description="Number of evaluated matches.",
        examples=[380],
    )
    log_loss: float = Field(
        ...,
        description=(
            "Multi-class logarithmic loss (cross-entropy) on 1X2 outcome "
            "probabilities (lower is better)."
        ),
        examples=[1.012],
    )
    brier_score: float = Field(
        ...,
        description=(
            "Multi-class Brier score (mean squared error across H/D/A "
            "probability vectors; lower is better)."
        ),
        examples=[0.598],
    )
    accuracy: float = Field(
        ...,
        description=(
            "Top-1 classification accuracy (share of matches where the "
            "highest-probability 1X2 outcome occurred)."
        ),
        examples=[0.534],
    )
    mean_probability_mass: float = Field(
        ...,
        description=(
            "Mean probability mass retained on the `[0..max_goals]` score "
            "grid across evaluated matches."
        ),
        examples=[0.9997],
    )


class BookmakerEvaluationBenchmarkSchema(BaseModel):
    """Head-to-head comparison between bookmaker implied probabilities and the model."""

    evaluated_matches_with_odds: int = Field(
        ...,
        description=(
            "Number of evaluated matches that have complete 1X2 bookmaker odds."
        ),
        examples=[380],
    )
    source_summary: str = Field(
        ...,
        description=(
            "Summary of bookmaker sources and phases used in the benchmark "
            "(e.g. 'PS (closing), B365 (closing)')."
        ),
        examples=["PS (closing), B365 (closing)"],
    )
    bookmaker_metrics: OutcomeMetricsSchema = Field(
        ...,
        description=(
            "Scoring metrics achieved by margin-normalized bookmaker implied "
            "probabilities."
        ),
    )
    model_metrics_on_same_matches: OutcomeMetricsSchema = Field(
        ...,
        description=(
            "Scoring metrics achieved by the Sequential Poisson model on the "
            "exact same odds-covered matches."
        ),
    )


class CalibrationBinSchema(BaseModel):
    """Single probability decile bin on the reliability / calibration curve."""

    bin_index: int = Field(
        ...,
        description="0-based bin index.",
        examples=[5],
    )
    bin_lower: float = Field(
        ...,
        description="Inclusive lower probability bound of the bin.",
        examples=[0.5],
    )
    bin_upper: float = Field(
        ...,
        description="Upper probability bound of the bin.",
        examples=[0.6],
    )
    sample_count: int = Field(
        ...,
        description=(
            "Number of outcome predictions falling inside this probability bin."
        ),
        examples=[142],
    )
    mean_predicted_probability: float = Field(
        ...,
        description="Average predicted probability of samples inside this bin.",
        examples=[0.548],
    )
    observed_frequency: float = Field(
        ...,
        description=(
            "Empirical frequency with which outcomes in this bin actually occurred."
        ),
        examples=[0.535],
    )


class OutcomeFrequencySummarySchema(BaseModel):
    """Comparison between mean predicted 1X2 probabilities and empirical base rates."""

    predicted_home: float = Field(
        ...,
        description="Mean predicted Home Win probability across evaluated matches.",
        examples=[0.452],
    )
    predicted_draw: float = Field(
        ...,
        description="Mean predicted Draw probability across evaluated matches.",
        examples=[0.241],
    )
    predicted_away: float = Field(
        ...,
        description="Mean predicted Away Win probability across evaluated matches.",
        examples=[0.307],
    )
    observed_home: float = Field(
        ...,
        description="Observed fraction of Home Wins across evaluated matches.",
        examples=[0.447],
    )
    observed_draw: float = Field(
        ...,
        description="Observed fraction of Draws across evaluated matches.",
        examples=[0.258],
    )
    observed_away: float = Field(
        ...,
        description="Observed fraction of Away Wins across evaluated matches.",
        examples=[0.295],
    )


class SeasonMetricsItemSchema(BaseModel):
    """Evaluation scoring metrics isolated to a single evaluation season."""

    season_name: str = Field(
        ...,
        description="Season identifier.",
        examples=["2025-26"],
    )
    metrics: OutcomeMetricsSchema = Field(
        ...,
        description="Scoring metrics on matches played within this season.",
    )


class EvaluatedMatchPredictionSchema(BaseModel):
    """Walk-forward prediction and actual result for a single evaluated match."""

    match_id: int | None = Field(
        default=None,
        description="Database ID of the evaluated match.",
        examples=[70],
    )
    season_name: str = Field(
        ...,
        description="Season identifier.",
        examples=["2025-26"],
    )
    match_date: str = Field(
        ...,
        description="Match date formatted as YYYY-MM-DD.",
        examples=["2025-08-20"],
    )
    home_team: str = Field(
        ...,
        description="Canonical home team name.",
        examples=["Liverpool"],
    )
    away_team: str = Field(
        ...,
        description="Canonical away team name.",
        examples=["Arsenal"],
    )
    home_goals: int = Field(
        ...,
        description="Actual full-time home goals.",
        examples=[2],
    )
    away_goals: int = Field(
        ...,
        description="Actual full-time away goals.",
        examples=[2],
    )
    actual_result: Literal["H", "D", "A"] = Field(
        ...,
        description="Actual full-time 1X2 outcome.",
        examples=["D"],
    )
    expected_home_goals: float = Field(
        ...,
        description="Walk-forward predicted home expected goals (λ_home).",
        examples=[1.68],
    )
    expected_away_goals: float = Field(
        ...,
        description="Walk-forward predicted away expected goals (λ_away).",
        examples=[1.31],
    )
    home_win_probability: float = Field(
        ...,
        description="Normalized walk-forward Home Win probability.",
        examples=[0.465],
    )
    draw_probability: float = Field(
        ...,
        description="Normalized walk-forward Draw probability.",
        examples=[0.248],
    )
    away_win_probability: float = Field(
        ...,
        description="Normalized walk-forward Away Win probability.",
        examples=[0.287],
    )
    predicted_result: Literal["H", "D", "A"] = Field(
        ...,
        description="Highest-probability 1X2 outcome predicted by the model.",
        examples=["H"],
    )
    correct: bool = Field(
        ...,
        description="Whether `predicted_result == actual_result`.",
        examples=[False],
    )
    bookmaker_source: str | None = Field(
        default=None,
        description="Bookmaker code if 1X2 odds were available.",
        examples=["B365"],
    )
    bookmaker_home_prob: float | None = Field(
        default=None,
        description="Bookmaker implied Home Win probability, if available.",
        examples=[0.428],
    )
    bookmaker_draw_prob: float | None = Field(
        default=None,
        description="Bookmaker implied Draw probability, if available.",
        examples=[0.277],
    )
    bookmaker_away_prob: float | None = Field(
        default=None,
        description="Bookmaker implied Away Win probability, if available.",
        examples=[0.295],
    )


class EvaluationResponse(BaseModel):
    """Complete walk-forward backtest report with metrics, calibration, and matches."""

    slug: str | None = Field(
        default=None,
        description=(
            "Shareable permalink slug if `save_snapshot=True` was requested "
            "(e.g. 'eval_9c4e12a8f0')."
        ),
        examples=["eval_9c4e12a8f0"],
    )
    status: Literal["queued", "running", "completed", "failed"] = Field(
        default="completed",
        description="Execution status of the evaluation run.",
        examples=["completed"],
    )
    model_version: str = Field(
        ...,
        description="Evaluated forecasting model identifier.",
        examples=["sequential-poisson-v1"],
    )
    data_snapshot_hash: str = Field(
        ...,
        description=(
            "SHA-256 fingerprint of the underlying warmup + evaluation dataset."
        ),
        examples=["7f83b1657ff1fc53"],
    )
    created_at: datetime = Field(
        ...,
        description="UTC timestamp when the evaluation completed.",
    )
    competition_code: str = Field(
        ...,
        description="Evaluated competition code.",
        examples=["EPL"],
    )
    warmup_seasons: list[str] = Field(
        ...,
        description="Seasons used strictly for initial model warm-up.",
        examples=[["2024-25"]],
    )
    evaluation_seasons: list[str] = Field(
        ...,
        description="Out-of-sample seasons evaluated walk-forward.",
        examples=[["2025-26"]],
    )
    model_metrics: OutcomeMetricsSchema = Field(
        ...,
        description=(
            "Overall scoring metrics achieved by the Sequential Poisson model."
        ),
    )
    league_baseline_metrics: OutcomeMetricsSchema = Field(
        ...,
        description=(
            "Scoring metrics of a naive rolling historical league outcome "
            "frequency baseline."
        ),
    )
    bookmaker_benchmark: BookmakerEvaluationBenchmarkSchema | None = Field(
        default=None,
        description=(
            "Comparison against margin-normalized bookmaker implied "
            "probabilities on matches with 1X2 odds."
        ),
    )
    outcome_frequencies: OutcomeFrequencySummarySchema = Field(
        ...,
        description="Predicted vs observed 1X2 outcome frequency summary.",
    )
    calibration_curve: list[CalibrationBinSchema] = Field(
        ...,
        description=(
            "10-bin reliability / calibration curve across all 1X2 probability "
            "predictions."
        ),
    )
    season_breakdown: list[SeasonMetricsItemSchema] = Field(
        ...,
        description="Per-season breakdown of model scoring metrics.",
    )
    predictions: list[EvaluatedMatchPredictionSchema] = Field(
        ...,
        description=(
            "Chronological list of walk-forward match predictions and actual outcomes."
        ),
    )
