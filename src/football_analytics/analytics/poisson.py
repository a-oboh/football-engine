"""Compatibility facade re-exporting Poisson types, math, and model."""

from .domain.types import (
    ExpectedGoals,
    MatchupExplanation,
    OutcomeProbabilities,
    ScoreProbabilityMatrix,
    TeamVenueStrength,
)
from .math.distributions import poisson_probability
from .models.sequential_poisson import (
    SEQUENTIAL_POISSON_ID,
    SEQUENTIAL_POISSON_SPEC,
    SequentialPoissonModel,
)

__all__ = [
    "ExpectedGoals",
    "MatchupExplanation",
    "OutcomeProbabilities",
    "SEQUENTIAL_POISSON_ID",
    "SEQUENTIAL_POISSON_SPEC",
    "ScoreProbabilityMatrix",
    "SequentialPoissonModel",
    "TeamVenueStrength",
    "poisson_probability",
]
