"""Compatibility facade re-exporting prediction types and engine."""

from .domain.ports import CompletedHistoryRepository, CompletedMatchRepository
from .domain.types import (
    BettingMarkets,
    FixturePrediction,
    HalfTimePrediction,
    MarketSelection,
    PredictedScore,
)
from .engine.predictions import PredictionEngine, predict_fixture

__all__ = [
    "BettingMarkets",
    "CompletedHistoryRepository",
    "CompletedMatchRepository",
    "FixturePrediction",
    "HalfTimePrediction",
    "MarketSelection",
    "PredictedScore",
    "PredictionEngine",
    "predict_fixture",
]
