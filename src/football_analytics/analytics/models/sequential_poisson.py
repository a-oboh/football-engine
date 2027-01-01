"""Sequential Independent Poisson baseline forecasting model."""

from __future__ import annotations

from dataclasses import dataclass, field

from football_analytics.analytics.domain.types import (
    ExpectedGoals,
    MatchupExplanation,
    ModelSpec,
    TeamVenueStrength,
)

from .base import BaseForecastingModel

SEQUENTIAL_POISSON_ID = "sequential-poisson-v1"

SEQUENTIAL_POISSON_SPEC = ModelSpec(
    id=SEQUENTIAL_POISSON_ID,
    name="Sequential Independent Poisson Baseline",
    version="1.0.0",
    family="Poisson / Venue-Conditioned Rate Multiplier",
    description=(
        "Estimates full-time and calibrated half-time expected goals strictly "
        "from chronological prior match results, decomposing scoring rates into "
        "a dynamic league venue baseline, home/away attacking strength, and "
        "home/away defensive weakness."
    ),
    parameters={
        "initial_home_goals": 1.5,
        "initial_away_goals": 1.2,
        "default_max_goals": 10,
        "neutral_strength_multiplier": 1.0,
    },
    assumptions=(
        (
            "Full-time home and away goal counts follow independent Poisson "
            "distributions conditional on expected goals (λ_home, λ_away)."
        ),
        (
            "Venue context is preserved: home attack/defense is estimated "
            "strictly from prior home matches, and away attack/defense strictly "
            "from prior away matches."
        ),
        (
            "Teams without prior venue history in the selected window default "
            "to a neutral multiplier of 1.0 until their first venue result is "
            "recorded."
        ),
        (
            "Half-time expected goals scale full-time expectations by the "
            "empirically observed share of goals scored before half-time in the "
            "training corpus."
        ),
        (
            "Score matrices are evaluated on a finite grid [0..max_goals] "
            "without artificial tail renormalization; retained probability mass "
            "is explicitly reported."
        ),
    ),
    limitations=(
        (
            "Conditional independence under-represents low-score draws "
            "(0–0, 1–1) compared to bivariate extensions such as Dixon–Coles."
        ),
        (
            "All prior matches in the selected window receive equal weight "
            "(no exponential time-decay weighting yet)."
        ),
        (
            "Early-season predictions without warm-up seasons rely on small "
            "sample sizes and can exhibit higher variance."
        ),
        (
            "Does not incorporate player-level lineups, injuries, red-card "
            "suspensions, or shot-level xG."
        ),
        (
            "This model is a transparent statistical baseline for quantitative "
            "research, not a calibrated market-beating betting system."
        ),
    ),
    data_leakage_policy=(
        "Strict chronological ordering: when predicting a historical match or "
        "running a walk-forward evaluation, only matches completed strictly "
        "prior to the target fixture are recorded into the model state."
    ),
)


@dataclass
class _VenueRecord:
    matches: int = 0
    goals_for: int = 0
    goals_against: int = 0

    def record(self, goals_for: int, goals_against: int) -> None:
        self.matches += 1
        self.goals_for += goals_for
        self.goals_against += goals_against

    def goals_for_per_match(self) -> float | None:
        if not self.matches:
            return None
        return self.goals_for / self.matches

    def goals_against_per_match(self) -> float | None:
        if not self.matches:
            return None
        return self.goals_against / self.matches


@dataclass
class _TeamRecord:
    home: _VenueRecord = field(default_factory=_VenueRecord)
    away: _VenueRecord = field(default_factory=_VenueRecord)


class SequentialPoissonModel(BaseForecastingModel):
    """Estimate score expectations using only results recorded so far.

    The caller must predict a match before recording its result. New teams use
    neutral strengths of 1.0 until they have venue-specific history.
    """

    spec = SEQUENTIAL_POISSON_SPEC

    def __init__(
        self,
        *,
        initial_home_goals: float = 1.5,
        initial_away_goals: float = 1.2,
    ) -> None:
        if initial_home_goals <= 0 or initial_away_goals <= 0:
            raise ValueError("Initial league goal rates must be positive")

        self._initial_home_goals = initial_home_goals
        self._initial_away_goals = initial_away_goals
        self._teams: dict[str, _TeamRecord] = {}
        self._matches = 0
        self._home_goals = 0
        self._away_goals = 0

    def predict(self, home_team: str, away_team: str) -> ExpectedGoals:
        """Return expected goals from the state before this match."""
        explanation = self.explain(home_team, away_team)
        return ExpectedGoals(
            home=(
                explanation.league_home_goals
                * explanation.home_team_home_strength.attack_multiplier
                * explanation.away_team_away_strength.defence_multiplier
            ),
            away=(
                explanation.league_away_goals
                * explanation.away_team_away_strength.attack_multiplier
                * explanation.home_team_home_strength.defence_multiplier
            ),
        )

    def explain(self, home_team: str, away_team: str) -> MatchupExplanation:
        """Return the transparent rate and multiplier breakdown for a matchup."""
        self._validate_teams(home_team, away_team)

        league_home_goals = self._league_home_goals
        league_away_goals = self._league_away_goals
        home_rec = self._team_record(home_team).home
        away_rec = self._team_record(away_team).away

        home_gf_rate = home_rec.goals_for_per_match()
        home_ga_rate = home_rec.goals_against_per_match()
        away_gf_rate = away_rec.goals_for_per_match()
        away_ga_rate = away_rec.goals_against_per_match()

        home_attack = self._relative_rate(home_gf_rate, league_home_goals)
        home_defence = self._relative_rate(home_ga_rate, league_away_goals)
        away_attack = self._relative_rate(away_gf_rate, league_away_goals)
        away_defence = self._relative_rate(away_ga_rate, league_home_goals)

        return MatchupExplanation(
            total_league_matches=self._matches,
            league_home_goals=league_home_goals,
            league_away_goals=league_away_goals,
            used_initial_league_rates=(self._matches == 0),
            home_team_home_strength=TeamVenueStrength(
                matches_played=home_rec.matches,
                goals_for=home_rec.goals_for,
                goals_against=home_rec.goals_against,
                goals_for_per_match=home_gf_rate,
                goals_against_per_match=home_ga_rate,
                attack_multiplier=home_attack,
                defence_multiplier=home_defence,
                used_neutral_fallback=(home_rec.matches == 0),
            ),
            away_team_away_strength=TeamVenueStrength(
                matches_played=away_rec.matches,
                goals_for=away_rec.goals_for,
                goals_against=away_rec.goals_against,
                goals_for_per_match=away_gf_rate,
                goals_against_per_match=away_ga_rate,
                attack_multiplier=away_attack,
                defence_multiplier=away_defence,
                used_neutral_fallback=(away_rec.matches == 0),
            ),
        )

    def record_result(
        self,
        home_team: str,
        away_team: str,
        home_goals: int,
        away_goals: int,
    ) -> None:
        """Update state after a completed match."""
        self._validate_teams(home_team, away_team)
        if home_goals < 0 or away_goals < 0:
            raise ValueError("Goals must not be negative")

        self._team_record(home_team).home.record(home_goals, away_goals)
        self._team_record(away_team).away.record(away_goals, home_goals)
        self._matches += 1
        self._home_goals += home_goals
        self._away_goals += away_goals

    @property
    def _league_home_goals(self) -> float:
        if not self._matches:
            return self._initial_home_goals
        return self._home_goals / self._matches

    @property
    def _league_away_goals(self) -> float:
        if not self._matches:
            return self._initial_away_goals
        return self._away_goals / self._matches

    def _team_record(self, team: str) -> _TeamRecord:
        if team not in self._teams:
            self._teams[team] = _TeamRecord()
        return self._teams[team]

    @staticmethod
    def _relative_rate(rate: float | None, league_rate: float) -> float:
        if rate is None or league_rate == 0:
            return 1.0
        return rate / league_rate

    @staticmethod
    def _validate_teams(home_team: str, away_team: str) -> None:
        if home_team == away_team:
            raise ValueError("A match cannot have the same home and away team")
