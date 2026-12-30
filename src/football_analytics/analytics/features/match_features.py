"""Leakage-safe, match-level rolling feature engineering."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from football_analytics.analytics.domain.validation import (
    REQUIRED_MATCH_COLUMNS,
    sort_match_frame_chronologically,
    validate_match_frame,
)

REQUIRED_COLUMNS = set(REQUIRED_MATCH_COLUMNS)
_RESULT_POINTS = {"H": (3, 0), "D": (1, 1), "A": (0, 3)}


@dataclass
class _TeamHistory:
    matches: int = 0
    points: int = 0
    goals_for: int = 0
    goals_against: int = 0
    recent_points: deque[int] = field(default_factory=deque)
    recent_goal_differences: deque[int] = field(default_factory=deque)

    def snapshot(self) -> dict[str, float | int]:
        matches = self.matches
        recent_matches = len(self.recent_points)
        return {
            "matches_played": matches,
            "points_per_match": self.points / matches if matches else 0.0,
            "goals_for_per_match": self.goals_for / matches if matches else 0.0,
            "goals_against_per_match": (
                self.goals_against / matches if matches else 0.0
            ),
            "form_points": sum(self.recent_points),
            "form_points_per_match": (
                sum(self.recent_points) / recent_matches if recent_matches else 0.0
            ),
            "form_goal_difference": sum(self.recent_goal_differences),
        }

    def record(self, points: int, goals_for: int, goals_against: int) -> None:
        self.matches += 1
        self.points += points
        self.goals_for += goals_for
        self.goals_against += goals_against
        self.recent_points.append(points)
        self.recent_goal_differences.append(goals_for - goals_against)


def build_match_features(
    df: pd.DataFrame,
    *,
    form_window: int = 5,
) -> pd.DataFrame:
    """Return one leakage-safe feature row per match.

    Features are calculated strictly from prior matches. Current match targets
    are appended so the frame feeds directly into analysis or training code.
    """
    validate_match_frame(
        df,
        empty_message="Cannot build features from an empty dataset.",
    )
    if form_window < 1:
        raise ValueError("form_window must be at least 1.")

    work = sort_match_frame_chronologically(df)
    histories: dict[str, _TeamHistory] = {}
    rows: list[dict[str, Any]] = []

    def history_for(team: str) -> _TeamHistory:
        if team not in histories:
            histories[team] = _TeamHistory(
                recent_points=deque(maxlen=form_window),
                recent_goal_differences=deque(maxlen=form_window),
            )
        return histories[team]

    for _, match in work.iterrows():
        home_team = match["HomeTeam"]
        away_team = match["AwayTeam"]
        home_history = history_for(home_team)
        away_history = history_for(away_team)

        row: dict[str, Any] = {
            "match_date": match["_match_date"],
            "home_team": home_team,
            "away_team": away_team,
            "home_goals": int(match["FTHG"]),
            "away_goals": int(match["FTAG"]),
            "result": match["FTR"],
            "total_goals": int(match["FTHG"]) + int(match["FTAG"]),
            "goal_difference": int(match["FTHG"]) - int(match["FTAG"]),
        }

        for name, value in home_history.snapshot().items():
            row[f"home_{name}"] = value
        for name, value in away_history.snapshot().items():
            row[f"away_{name}"] = value

        rows.append(row)

        home_points, away_points = _RESULT_POINTS[match["FTR"]]
        home_history.record(home_points, int(match["FTHG"]), int(match["FTAG"]))
        away_history.record(away_points, int(match["FTAG"]), int(match["FTHG"]))

    return pd.DataFrame(rows)
