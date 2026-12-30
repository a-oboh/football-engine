"""Match prediction request and response schemas."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PredictionRequest(BaseModel):
    """Parameters for generating an explainable Sequential Poisson fixture prediction.

    Supports three evaluation modes:
    - `hypothetical`: Forecast any custom home vs away matchup using all completed
      matches in `season_names` (optionally up to `as_of_date`).
    - `historical`: Replay a completed match by `match_id` (or teams + `as_of_date`)
      strictly using matches completed prior to that fixture, and attach the actual
      scoreline and closing bookmaker odds for comparison.
    - `upcoming`: Forecast a scheduled fixture by `fixture_id` (or teams) and attach
      pre-match bookmaker odds if synced.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "competition_code": "EPL",
                    "season_names": ["2024-25", "2025-26"],
                    "mode": "hypothetical",
                    "home_team": "Arsenal",
                    "away_team": "Chelsea",
                    "max_goals": 10,
                    "save_snapshot": True,
                },
                {
                    "competition_code": "EPL",
                    "season_names": ["2024-25", "2025-26"],
                    "mode": "historical",
                    "match_id": 3,
                    "max_goals": 10,
                    "save_snapshot": True,
                },
            ]
        }
    )

    competition_code: str = Field(
        ...,
        min_length=1,
        description=(
            "Competition code to draw historical training matches from (e.g. 'EPL')."
        ),
        examples=["EPL"],
    )
    season_names: list[str] = Field(
        ...,
        min_length=1,
        description=(
            "Ordered list of season names to include in the chronological "
            "training window."
        ),
        examples=[["2024-25", "2025-26"]],
    )
    mode: Literal["hypothetical", "historical", "upcoming"] = Field(
        default="hypothetical",
        description=(
            "Prediction mode: 'hypothetical' (custom matchup), "
            "'historical' (walk-forward replay of a past match), or "
            "'upcoming' (scheduled fixture)."
        ),
        examples=["hypothetical"],
    )
    home_team: str | None = Field(
        default=None,
        description=(
            "Canonical home team name. Required for 'hypothetical' mode; "
            "automatically resolved when `match_id` or `fixture_id` is supplied."
        ),
        examples=["Arsenal"],
    )
    away_team: str | None = Field(
        default=None,
        description="Canonical away team name. Must differ from `home_team`.",
        examples=["Chelsea"],
    )
    match_id: int | None = Field(
        default=None,
        description=(
            "Completed match ID to replay in 'historical' mode. Automatically "
            "sets the walk-forward date cutoff and excludes the target match "
            "from training."
        ),
        examples=[None],
    )
    fixture_id: int | None = Field(
        default=None,
        description="Scheduled fixture ID to forecast in 'upcoming' mode.",
        examples=[None],
    )
    as_of_date: date | None = Field(
        default=None,
        description=(
            "Optional strict date cutoff (YYYY-MM-DD): only matches completed "
            "strictly before this date are used to estimate team strengths."
        ),
        examples=[None],
    )
    model_version: str = Field(
        default="sequential-poisson-v1",
        description="Forecasting model identifier to execute.",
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
            "Whether to persist an immutable prediction snapshot with a "
            "shareable permalink `slug`."
        ),
        examples=[True],
    )

    @model_validator(mode="after")
    def validate_teams_or_ids(self) -> PredictionRequest:
        if self.mode == "historical" and self.match_id is None:
            if not self.home_team or not self.away_team:
                raise ValueError(
                    "historical mode requires either match_id or home_team + away_team"
                )
        if self.mode == "upcoming" and self.fixture_id is None:
            if not self.home_team or not self.away_team:
                raise ValueError(
                    "upcoming mode requires either fixture_id or home_team + away_team"
                )
        if self.mode == "hypothetical":
            if not self.home_team or not self.away_team:
                raise ValueError(
                    "hypothetical mode requires both home_team and away_team"
                )
        if (
            self.home_team
            and self.away_team
            and self.home_team.strip() == self.away_team.strip()
        ):
            raise ValueError("home_team and away_team must be different")
        return self


class ExpectedGoalsSchema(BaseModel):
    """Poisson goal rate parameters (λ_home, λ_away) for a fixture."""

    home: float = Field(
        ...,
        description="Expected goals (λ_home) for the home team.",
        examples=[1.82],
    )
    away: float = Field(
        ...,
        description="Expected goals (λ_away) for the away team.",
        examples=[1.14],
    )


class OutcomeProbabilitiesSchema(BaseModel):
    """1X2 match outcome probabilities summed over the [0..max_goals] score grid."""

    home_win: float = Field(
        ...,
        description="Probability that the home team wins (home_goals > away_goals).",
        examples=[0.542],
    )
    draw: float = Field(
        ...,
        description="Probability of a draw (home_goals == away_goals).",
        examples=[0.238],
    )
    away_win: float = Field(
        ...,
        description="Probability that the away team wins (home_goals < away_goals).",
        examples=[0.220],
    )


class PredictedScoreSchema(BaseModel):
    """Exact scoreline and its joint Poisson probability."""

    home_goals: int = Field(
        ...,
        description="Home team goal count.",
        examples=[2],
    )
    away_goals: int = Field(
        ...,
        description="Away team goal count.",
        examples=[1],
    )
    probability: float = Field(
        ...,
        description="Joint probability of this exact scoreline.",
        examples=[0.118],
    )


class HalfTimePredictionSchema(BaseModel):
    """Calibrated half-time expected goals and most likely half-time scoreline."""

    expected_goals: ExpectedGoalsSchema = Field(
        ...,
        description=(
            "Half-time expected goals scaled by the empirical pre-interval goal share."
        ),
    )
    score: PredictedScoreSchema = Field(
        ...,
        description="Most likely exact half-time scoreline (HTHG–HTAG).",
    )


class MarketSelectionSchema(BaseModel):
    """Model probability and margin-free fair decimal odds for a market selection."""

    probability: float = Field(
        ...,
        description="Model probability for this selection in [0, 1].",
        examples=[0.542],
    )
    fair_odds: float | None = Field(
        default=None,
        description=(
            "Margin-free fair decimal odds (`1 / probability`), "
            "or null if probability is 0."
        ),
        examples=[1.845],
    )


class BettingMarketsSchema(BaseModel):
    """Core derived betting markets (1X2, Over/Under 2.5 Goals, BTTS)."""

    home_win: MarketSelectionSchema = Field(
        ...,
        description="Full-time Home Win (1).",
    )
    draw: MarketSelectionSchema = Field(
        ...,
        description="Full-time Draw (X).",
    )
    away_win: MarketSelectionSchema = Field(
        ...,
        description="Full-time Away Win (2).",
    )
    over_2_5_goals: MarketSelectionSchema = Field(
        ...,
        description="Over 2.5 total full-time goals (FTHG + FTAG >= 3).",
    )
    under_2_5_goals: MarketSelectionSchema = Field(
        ...,
        description="Under 2.5 total full-time goals (FTHG + FTAG <= 2).",
    )
    btts_yes: MarketSelectionSchema = Field(
        ...,
        description="Both Teams To Score — Yes (FTHG >= 1 and FTAG >= 1).",
    )
    btts_no: MarketSelectionSchema = Field(
        ...,
        description="Both Teams To Score — No (FTHG == 0 or FTAG == 0).",
    )


class ScoreMatrixSchema(BaseModel):
    """2D joint probability grid `P(FTHG = i, FTAG = j)` on `[0..max_goals]`."""

    max_goals: int = Field(
        ...,
        description="Maximum goals per team on the grid.",
        examples=[10],
    )
    probabilities: list[list[float]] = Field(
        ...,
        description="2D matrix indexed by `[home_goals][away_goals]`.",
    )


class TeamVenueStrengthSchema(BaseModel):
    """Venue-specific historical sample and attack/defence multipliers for one team."""

    matches_played: int = Field(
        ...,
        description=(
            "Number of prior completed matches played by this team at this "
            "venue (home or away)."
        ),
        examples=[19],
    )
    goals_for: int = Field(
        ...,
        description="Total goals scored by this team at this venue.",
        examples=[42],
    )
    goals_against: int = Field(
        ...,
        description="Total goals conceded by this team at this venue.",
        examples=[16],
    )
    goals_for_per_match: float | None = Field(
        default=None,
        description=(
            "Average goals scored per match at this venue "
            "(`goals_for / matches_played`)."
        ),
        examples=[2.21],
    )
    goals_against_per_match: float | None = Field(
        default=None,
        description=(
            "Average goals conceded per match at this venue "
            "(`goals_against / matches_played`)."
        ),
        examples=[0.84],
    )
    attack_multiplier: float = Field(
        ...,
        description=(
            "Venue attack strength multiplier relative to the league venue average."
        ),
        examples=[1.41],
    )
    defence_multiplier: float = Field(
        ...,
        description=(
            "Venue defensive weakness multiplier relative to the league venue "
            "average (< 1.0 indicates a stronger-than-average defence)."
        ),
        examples=[0.68],
    )
    used_neutral_fallback: bool = Field(
        ...,
        description=(
            "True if the team had zero prior venue matches in the window and "
            "defaulted to neutral 1.0 multipliers."
        ),
        examples=[False],
    )


class MatchupExplanationSchema(BaseModel):
    """Decomposition of expected goals into league baselines and team multipliers."""

    total_league_matches: int = Field(
        ...,
        description=(
            "Total prior completed league matches used to estimate baseline "
            "scoring rates."
        ),
        examples=[380],
    )
    league_home_goals: float = Field(
        ...,
        description="Average home goals per match across the training corpus.",
        examples=[1.57],
    )
    league_away_goals: float = Field(
        ...,
        description="Average away goals per match across the training corpus.",
        examples=[1.24],
    )
    used_initial_league_rates: bool = Field(
        ...,
        description=(
            "True if no prior league matches existed and prior fallback rates "
            "(1.5 / 1.2) were used."
        ),
        examples=[False],
    )
    home_team_home_strength: TeamVenueStrengthSchema = Field(
        ...,
        description=(
            "Home team's attacking and defensive strength estimated strictly "
            "from prior home matches."
        ),
    )
    away_team_away_strength: TeamVenueStrengthSchema = Field(
        ...,
        description=(
            "Away team's attacking and defensive strength estimated strictly "
            "from prior away matches."
        ),
    )


class HistoricalMatchContextSchema(BaseModel):
    """Actual scoreline and outcome attached when replaying a historical match."""

    match_id: int = Field(
        ...,
        description="Database ID of the historical match.",
        examples=[3],
    )
    match_date: date = Field(
        ...,
        description="Date the match was played.",
        examples=["2025-08-20"],
    )
    season_name: str = Field(
        ...,
        description="Season identifier.",
        examples=["2025-26"],
    )
    actual_home_goals: int = Field(
        ...,
        description="Actual full-time home goals.",
        examples=[2],
    )
    actual_away_goals: int = Field(
        ...,
        description="Actual full-time away goals.",
        examples=[2],
    )
    actual_result: Literal["H", "D", "A"] = Field(
        ...,
        description="Actual full-time 1X2 outcome.",
        examples=["D"],
    )
    actual_ht_home_goals: int | None = Field(
        default=None,
        description="Actual half-time home goals, if recorded.",
        examples=[1],
    )
    actual_ht_away_goals: int | None = Field(
        default=None,
        description="Actual half-time away goals, if recorded.",
        examples=[1],
    )


class Bookmaker1X2ComparisonSchema(BaseModel):
    """Bookmaker 1X2 decimal odds, overround, and normalized implied probabilities."""

    source: str = Field(
        ...,
        description="Bookmaker code (e.g. 'PS', 'B365').",
        examples=["B365"],
    )
    phase: str = Field(
        ...,
        description="Odds phase ('closing', 'opening', or 'prematch').",
        examples=["closing"],
    )
    home_price: float = Field(
        ...,
        description="Decimal odds for Home Win (1).",
        examples=[2.20],
    )
    draw_price: float = Field(
        ...,
        description="Decimal odds for Draw (X).",
        examples=[3.40],
    )
    away_price: float = Field(
        ...,
        description="Decimal odds for Away Win (2).",
        examples=[3.20],
    )
    overround: float = Field(
        ...,
        description="Bookmaker vigorish / overround (`(1/H + 1/D + 1/A) - 1`).",
        examples=[0.0612],
    )
    implied_home_win: float = Field(
        ...,
        description="Margin-normalized implied probability for Home Win.",
        examples=[0.4284],
    )
    implied_draw: float = Field(
        ...,
        description="Margin-normalized implied probability for Draw.",
        examples=[0.2772],
    )
    implied_away_win: float = Field(
        ...,
        description="Margin-normalized implied probability for Away Win.",
        examples=[0.2944],
    )


class PredictionResponse(BaseModel):
    """Full fixture forecast with expected goals, markets, matrix, and explanation."""

    slug: str | None = Field(
        default=None,
        description=(
            "Shareable permalink slug if `save_snapshot=True` was requested "
            "(e.g. 'pred_a1b2c3d4e5')."
        ),
        examples=["pred_8f3a19c2b4"],
    )
    model_version: str = Field(
        ...,
        description="Identifier of the forecasting model used.",
        examples=["sequential-poisson-v1"],
    )
    data_snapshot_hash: str = Field(
        ...,
        description=(
            "SHA-256 fingerprint of the underlying competition/season training dataset."
        ),
        examples=["e3b0c44298fc1c14"],
    )
    created_at: datetime = Field(
        ...,
        description="UTC timestamp when the prediction was computed.",
    )
    mode: Literal["hypothetical", "historical", "upcoming"] = Field(
        ...,
        description="Prediction mode executed.",
        examples=["hypothetical"],
    )
    competition_code: str = Field(
        ...,
        description="Competition code.",
        examples=["EPL"],
    )
    seasons_used: list[str] = Field(
        ...,
        description="Seasons included in the training window.",
        examples=[["2024-25", "2025-26"]],
    )
    home_team: str = Field(
        ...,
        description="Canonical home team name.",
        examples=["Arsenal"],
    )
    away_team: str = Field(
        ...,
        description="Canonical away team name.",
        examples=["Chelsea"],
    )
    as_of_date: date | None = Field(
        default=None,
        description=(
            "Strict walk-forward cutoff date applied to training matches, if any."
        ),
    )
    expected_goals: ExpectedGoalsSchema = Field(
        ...,
        description="Full-time expected goals (λ_home, λ_away).",
    )
    outcome_probabilities: OutcomeProbabilitiesSchema = Field(
        ...,
        description="Full-time 1X2 outcome probabilities.",
    )
    probability_mass: float = Field(
        ...,
        description=(
            "Total probability mass retained within the `[0..max_goals]` "
            "score grid (typically > 0.999)."
        ),
        examples=[0.9998],
    )
    full_time_score: PredictedScoreSchema = Field(
        ...,
        description=(
            "Most likely exact full-time scoreline (mode of the score matrix)."
        ),
    )
    top_scores: list[PredictedScoreSchema] = Field(
        ...,
        description=(
            "Top-ranked exact full-time scorelines ordered by descending probability."
        ),
    )
    half_time: HalfTimePredictionSchema = Field(
        ...,
        description=(
            "Calibrated half-time expected goals and most likely half-time score."
        ),
    )
    markets: BettingMarketsSchema = Field(
        ...,
        description=(
            "Derived betting market probabilities and margin-free fair decimal odds."
        ),
    )
    score_matrix: ScoreMatrixSchema = Field(
        ...,
        description=(
            "Full 2D joint probability matrix over `[0..max_goals] x [0..max_goals]`."
        ),
    )
    explanation: MatchupExplanationSchema = Field(
        ...,
        description=(
            "Transparent decomposition of league baselines and "
            "venue-conditioned attack/defence multipliers."
        ),
    )
    historical_context: HistoricalMatchContextSchema | None = Field(
        default=None,
        description=(
            "Actual match outcome when replaying a completed fixture in "
            "'historical' mode."
        ),
    )
    bookmaker_comparison: Bookmaker1X2ComparisonSchema | None = Field(
        default=None,
        description=(
            "Closing or pre-match bookmaker 1X2 odds comparison when available."
        ),
    )
