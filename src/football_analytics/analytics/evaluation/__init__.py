"""Model evaluation metrics, calibration curves, and benchmark baselines."""

from football_analytics.analytics.domain.types import (
    CalibrationBin,
    OutcomeEvaluation,
    OutcomeFrequencySummary,
)

from .baselines import evaluate_naive_league_baseline
from .metrics import (
    compute_calibration_curve,
    compute_outcome_frequencies,
    evaluate_outcome_probabilities,
    validate_predictions_frame,
)

__all__ = [
    "CalibrationBin",
    "OutcomeEvaluation",
    "OutcomeFrequencySummary",
    "compute_calibration_curve",
    "compute_outcome_frequencies",
    "evaluate_naive_league_baseline",
    "evaluate_outcome_probabilities",
    "validate_predictions_frame",
]
