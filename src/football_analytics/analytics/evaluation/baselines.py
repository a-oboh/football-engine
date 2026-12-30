"""Reference benchmark baselines for evaluating match outcome models."""

from __future__ import annotations

import pandas as pd

from football_analytics.analytics.domain.types import OutcomeEvaluation

from .metrics import evaluate_outcome_probabilities, validate_predictions_frame


def evaluate_naive_league_baseline(
    predictions: pd.DataFrame,
    *,
    prior_home_rate: float = 0.45,
    prior_draw_rate: float = 0.25,
    prior_away_rate: float = 0.30,
) -> OutcomeEvaluation:
    """Evaluate a sequential empirical H/D/A baseline on the same match set."""
    validate_predictions_frame(predictions)
    baseline_rows: list[dict[str, object]] = []
    h_count = 0
    d_count = 0
    a_count = 0
    total = 0

    for row in predictions.itertuples(index=False):
        if total == 0:
            p_h, p_d, p_a = prior_home_rate, prior_draw_rate, prior_away_rate
        else:
            p_h = (h_count + 1.5) / (total + 3.5)
            p_d = (d_count + 1.0) / (total + 3.5)
            p_a = (a_count + 1.0) / (total + 3.5)

        baseline_rows.append(
            {
                "result": row.result,
                "home_win_probability": p_h,
                "draw_probability": p_d,
                "away_win_probability": p_a,
                "probability_mass": p_h + p_d + p_a,
            }
        )
        total += 1
        if row.result == "H":
            h_count += 1
        elif row.result == "D":
            d_count += 1
        else:
            a_count += 1

    return evaluate_outcome_probabilities(pd.DataFrame(baseline_rows))
