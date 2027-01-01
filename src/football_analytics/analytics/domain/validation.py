"""Shared validation and chronological ordering helpers for the analytics engine."""

from __future__ import annotations

from collections.abc import Sequence
from math import isfinite
from numbers import Integral, Real

import pandas as pd

REQUIRED_MATCH_COLUMNS = frozenset(
    {"Date", "HomeTeam", "AwayTeam", "FTHG", "FTAG", "FTR"}
)
VALID_RESULTS = frozenset({"H", "D", "A"})


def is_finite_number(value: object) -> bool:
    """Return True when value is a finite real number (excluding booleans)."""
    return isinstance(value, Real) and not isinstance(value, bool) and isfinite(value)


def validate_non_negative_int(value: int, *, label: str) -> None:
    if not isinstance(value, Integral) or isinstance(value, bool):
        raise ValueError(f"{label} must be an integer")
    if value < 0:
        raise ValueError(f"{label} must not be negative")


def validate_score_index(goals: int, max_goals: int, *, label: str) -> None:
    validate_non_negative_int(goals, label=label)
    if goals > max_goals:
        raise ValueError(f"{label} must be within the finite score matrix")


def validate_fixture_teams(*, home_team: str, away_team: str) -> None:
    if not home_team.strip() or not away_team.strip():
        raise ValueError("Fixture teams must not be blank")
    if home_team == away_team:
        raise ValueError("A fixture cannot have the same home and away team")


def validate_season_names(
    season_names: Sequence[str],
    *,
    label: str = "season_names",
) -> tuple[str, ...]:
    if isinstance(season_names, str) or not season_names:
        raise ValueError(f"{label} must contain at least one season name")
    selected = tuple(season_names)
    if any(not season_name.strip() for season_name in selected):
        raise ValueError(f"{label} must not contain blank values")
    return selected


def validate_match_frame(matches: pd.DataFrame, *, empty_message: str) -> None:
    """Validate canonical match DataFrame columns, teams, and results."""
    missing = REQUIRED_MATCH_COLUMNS - set(matches.columns)
    if missing:
        raise ValueError(f"Missing required columns: {sorted(missing)}")
    if matches.empty:
        raise ValueError(empty_message)
    if matches["HomeTeam"].eq(matches["AwayTeam"]).any():
        raise ValueError("A match cannot have the same home and away team.")
    if not matches["FTR"].isin(VALID_RESULTS).all():
        raise ValueError("FTR must contain only H, D, or A.")


def sort_match_frame_chronologically(matches: pd.DataFrame) -> pd.DataFrame:
    """Return a copy sorted stably by Date (`dd/mm/YYYY`), preserving same-day order."""
    work = matches.copy()
    work["_match_date"] = pd.to_datetime(
        work["Date"], format="%d/%m/%Y", errors="raise"
    )
    work["_input_order"] = range(len(work))
    return work.sort_values(
        ["_match_date", "_input_order"], kind="mergesort"
    ).reset_index(drop=True)
