"""Compatibility facade re-exporting walk-forward backtest helpers."""

from .engine.backtest import (
    backtest_completed_matches,
    backtest_sequential_poisson,
    run_walk_forward_backtest,
)

__all__ = [
    "backtest_completed_matches",
    "backtest_sequential_poisson",
    "run_walk_forward_backtest",
]
