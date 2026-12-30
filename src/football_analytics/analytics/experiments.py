"""Compatibility facade re-exporting competition experiment runners."""

from .domain.ports import CompletedMatchRepository
from .domain.types import CompetitionExperiment
from .engine.experiments import (
    ExperimentRunner,
    run_experiment,
    run_poisson_experiment,
)

__all__ = [
    "CompetitionExperiment",
    "CompletedMatchRepository",
    "ExperimentRunner",
    "run_experiment",
    "run_poisson_experiment",
]
