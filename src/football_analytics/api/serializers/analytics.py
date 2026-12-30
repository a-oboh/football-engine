"""Serializers mapping Poisson forecasts, evaluations, and odds to API schemas."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

import pandas as pd

from football_analytics.analytics import (
    FixturePrediction,
    OutcomeEvaluation,
    evaluate_outcome_probabilities,
)
from football_analytics.api.schemas import (
    BettingMarketsSchema,
    Bookmaker1X2ComparisonSchema,
    BookmakerEvaluationBenchmarkSchema,
    ExpectedGoalsSchema,
    HalfTimePredictionSchema,
    HistoricalMatchContextSchema,
    MarketSelectionSchema,
    MatchupExplanationSchema,
    OutcomeMetricsSchema,
    OutcomeProbabilitiesSchema,
    PredictedScoreSchema,
    PredictionResponse,
    ScoreMatrixSchema,
    TeamVenueStrengthSchema,
)
from football_analytics.db.repository import Match1X2Odds


def serialize_prediction_response(
    *,
    forecast: FixturePrediction,
    mode: Literal["hypothetical", "historical", "upcoming"],
    seasons_used: list[str],
    as_of_date: date | None,
    snapshot_hash: str,
    created_at: datetime,
    historical_context: HistoricalMatchContextSchema | None,
    bookmaker_comparison: Bookmaker1X2ComparisonSchema | None,
) -> PredictionResponse:
    assert forecast.explanation is not None
    exp = forecast.explanation
    h_str = exp.home_team_home_strength
    a_str = exp.away_team_away_strength

    return PredictionResponse(
        slug=None,
        model_version=forecast.model_id,
        data_snapshot_hash=snapshot_hash,
        created_at=created_at,
        mode=mode,
        competition_code=forecast.competition_code,
        seasons_used=seasons_used,
        home_team=forecast.home_team,
        away_team=forecast.away_team,
        as_of_date=as_of_date,
        expected_goals=ExpectedGoalsSchema(
            home=forecast.expected_goals.home,
            away=forecast.expected_goals.away,
        ),
        outcome_probabilities=OutcomeProbabilitiesSchema(
            home_win=forecast.outcomes.home_win,
            draw=forecast.outcomes.draw,
            away_win=forecast.outcomes.away_win,
        ),
        probability_mass=forecast.outcomes.total_probability_mass,
        full_time_score=PredictedScoreSchema(
            home_goals=forecast.full_time_score.home_goals,
            away_goals=forecast.full_time_score.away_goals,
            probability=forecast.full_time_score.probability,
        ),
        top_scores=[
            PredictedScoreSchema(
                home_goals=s.home_goals,
                away_goals=s.away_goals,
                probability=s.probability,
            )
            for s in forecast.top_scores
        ],
        half_time=HalfTimePredictionSchema(
            expected_goals=ExpectedGoalsSchema(
                home=forecast.half_time.expected_goals.home,
                away=forecast.half_time.expected_goals.away,
            ),
            score=PredictedScoreSchema(
                home_goals=forecast.half_time.score.home_goals,
                away_goals=forecast.half_time.score.away_goals,
                probability=forecast.half_time.score.probability,
            ),
        ),
        markets=BettingMarketsSchema(
            home_win=MarketSelectionSchema(
                probability=forecast.markets.home_win.probability,
                fair_odds=forecast.markets.home_win.fair_odds,
            ),
            draw=MarketSelectionSchema(
                probability=forecast.markets.draw.probability,
                fair_odds=forecast.markets.draw.fair_odds,
            ),
            away_win=MarketSelectionSchema(
                probability=forecast.markets.away_win.probability,
                fair_odds=forecast.markets.away_win.fair_odds,
            ),
            over_2_5_goals=MarketSelectionSchema(
                probability=forecast.markets.over_2_5_goals.probability,
                fair_odds=forecast.markets.over_2_5_goals.fair_odds,
            ),
            under_2_5_goals=MarketSelectionSchema(
                probability=forecast.markets.under_2_5_goals.probability,
                fair_odds=forecast.markets.under_2_5_goals.fair_odds,
            ),
            btts_yes=MarketSelectionSchema(
                probability=forecast.markets.both_teams_to_score_yes.probability,
                fair_odds=forecast.markets.both_teams_to_score_yes.fair_odds,
            ),
            btts_no=MarketSelectionSchema(
                probability=forecast.markets.both_teams_to_score_no.probability,
                fair_odds=forecast.markets.both_teams_to_score_no.fair_odds,
            ),
        ),
        score_matrix=ScoreMatrixSchema(
            max_goals=forecast.score_probabilities.max_goals,
            probabilities=[
                list(row) for row in forecast.score_probabilities.probabilities
            ],
        ),
        explanation=MatchupExplanationSchema(
            total_league_matches=exp.total_league_matches,
            league_home_goals=exp.league_home_goals,
            league_away_goals=exp.league_away_goals,
            used_initial_league_rates=exp.used_initial_league_rates,
            home_team_home_strength=TeamVenueStrengthSchema(
                matches_played=h_str.matches_played,
                goals_for=h_str.goals_for,
                goals_against=h_str.goals_against,
                goals_for_per_match=h_str.goals_for_per_match,
                goals_against_per_match=h_str.goals_against_per_match,
                attack_multiplier=h_str.attack_multiplier,
                defence_multiplier=h_str.defence_multiplier,
                used_neutral_fallback=h_str.used_neutral_fallback,
            ),
            away_team_away_strength=TeamVenueStrengthSchema(
                matches_played=a_str.matches_played,
                goals_for=a_str.goals_for,
                goals_against=a_str.goals_against,
                goals_for_per_match=a_str.goals_for_per_match,
                goals_against_per_match=a_str.goals_against_per_match,
                attack_multiplier=a_str.attack_multiplier,
                defence_multiplier=a_str.defence_multiplier,
                used_neutral_fallback=a_str.used_neutral_fallback,
            ),
        ),
        historical_context=historical_context,
        bookmaker_comparison=bookmaker_comparison,
    )


def to_metrics_schema(evaluation: OutcomeEvaluation) -> OutcomeMetricsSchema:
    return OutcomeMetricsSchema(
        matches=evaluation.matches,
        log_loss=evaluation.log_loss,
        brier_score=evaluation.brier_score,
        accuracy=evaluation.accuracy,
        mean_probability_mass=evaluation.mean_probability_mass,
    )


def format_bookmaker_1x2(odds: Match1X2Odds) -> Bookmaker1X2ComparisonSchema:
    imp_h, imp_d, imp_a = odds.implied_probabilities
    return Bookmaker1X2ComparisonSchema(
        source=odds.source,
        phase=odds.phase,
        home_price=odds.home_price,
        draw_price=odds.draw_price,
        away_price=odds.away_price,
        overround=odds.overround,
        implied_home_win=imp_h,
        implied_draw=imp_d,
        implied_away_win=imp_a,
    )


def extract_1x2_from_odds_list(
    odds_list: list[dict[str, object]],
) -> Match1X2Odds | None:
    by_source: dict[str, dict[str, float]] = {}
    for item in odds_list:
        if item.get("market") != "1X2":
            continue
        src = str(item.get("source", "BOOKMAKER")).upper()
        sel = str(item.get("selection", "")).upper()
        price = float(item.get("price", 0.0))  # type: ignore[arg-type]
        if sel in ("H", "D", "A") and price > 1.0:
            by_source.setdefault(src, {})[sel] = price
    for src, prices in by_source.items():
        if {"H", "D", "A"}.issubset(prices.keys()):
            return Match1X2Odds(
                source=src,
                phase="prematch",
                home_price=prices["H"],
                draw_price=prices["D"],
                away_price=prices["A"],
            )
    return None


def build_bookmaker_benchmark(
    predictions_df: pd.DataFrame,
    odds_map: dict[int, Match1X2Odds],
) -> BookmakerEvaluationBenchmarkSchema | None:
    if not odds_map:
        return None

    bm_rows: list[dict[str, object]] = []
    model_subset_rows: list[dict[str, object]] = []
    sources_used: set[str] = set()

    for row in predictions_df.itertuples(index=False):
        mid = (
            int(row.match_id)
            if getattr(row, "match_id", None) is not None and not pd.isna(row.match_id)
            else None
        )
        if mid is None or mid not in odds_map:
            continue
        odds = odds_map[mid]
        sources_used.add(f"{odds.source} ({odds.phase})")
        imp_h, imp_d, imp_a = odds.implied_probabilities
        bm_rows.append(
            {
                "result": row.result,
                "home_win_probability": imp_h,
                "draw_probability": imp_d,
                "away_win_probability": imp_a,
                "probability_mass": imp_h + imp_d + imp_a,
            }
        )
        model_subset_rows.append(
            {
                "result": row.result,
                "home_win_probability": float(row.home_win_probability),
                "draw_probability": float(row.draw_probability),
                "away_win_probability": float(row.away_win_probability),
                "probability_mass": float(row.probability_mass),
            }
        )

    if not bm_rows:
        return None

    bm_eval = evaluate_outcome_probabilities(pd.DataFrame(bm_rows))
    model_sub_eval = evaluate_outcome_probabilities(pd.DataFrame(model_subset_rows))
    return BookmakerEvaluationBenchmarkSchema(
        evaluated_matches_with_odds=len(bm_rows),
        source_summary=", ".join(sorted(sources_used)),
        bookmaker_metrics=to_metrics_schema(bm_eval),
        model_metrics_on_same_matches=to_metrics_schema(model_sub_eval),
    )
