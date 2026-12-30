"""Walk-forward backtest evaluation routes (/api/v1/evaluations)."""

from __future__ import annotations

from typing import Annotated, Literal

import pandas as pd
from fastapi import APIRouter, HTTPException, Path

from football_analytics.analytics import (
    compute_calibration_curve,
    compute_outcome_frequencies,
    default_registry,
    evaluate_naive_league_baseline,
    evaluate_outcome_probabilities,
    run_experiment,
)
from football_analytics.api.dependencies import (
    DbSessionDep,
    RuntimeDep,
    SessionCookieDep,
)
from football_analytics.api.metadata import MODEL_ID
from football_analytics.api.schemas import (
    CalibrationBinSchema,
    ErrorResponse,
    EvaluatedMatchPredictionSchema,
    EvaluationRequest,
    EvaluationResponse,
    OutcomeFrequencySummarySchema,
    SeasonMetricsItemSchema,
)
from football_analytics.api.serializers import (
    build_bookmaker_benchmark,
    to_metrics_schema,
)
from football_analytics.core.time import utc_now
from football_analytics.db.repository import FootballRepository

router = APIRouter(prefix="/api/v1/evaluations", tags=["Evaluations"])


@router.post(
    "",
    response_model=EvaluationResponse,
    summary="Run a chronological walk-forward backtest evaluation",
    response_description=(
        "Complete walk-forward evaluation metrics, calibration curve, "
        "bookmaker benchmark, and match predictions."
    ),
    responses={
        400: {
            "model": ErrorResponse,
            "description": (
                "Invalid model version, overlapping warmup/evaluation "
                "seasons, or missing season data."
            ),
        }
    },
)
def create_evaluation(
    request: EvaluationRequest,
    session: DbSessionDep,
    runtime: RuntimeDep,
    fq_session: SessionCookieDep = None,
) -> EvaluationResponse:
    """Execute a strict chronological walk-forward backtest across
    `evaluation_seasons` after warming up on `warmup_seasons`.
    """
    if not default_registry.has(request.model_version):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported model_version '{request.model_version}'. "
                f"Active model: {MODEL_ID}"
            ),
        )

    consumed_quota = runtime.enforce_user_allocation(
        session,
        fq_session,
        resource_type="evaluation",
    )

    repo = FootballRepository(session)
    all_seasons = list(request.warmup_seasons) + list(request.evaluation_seasons)
    snapshot_hash = repo.compute_data_snapshot_hash(
        competition_code=request.competition_code,
        season_names=all_seasons,
    )
    cache_key = (
        request.model_version,
        request.competition_code,
        tuple(request.warmup_seasons),
        tuple(request.evaluation_seasons),
        request.max_goals,
        snapshot_hash,
    )

    # 1. Fast in-memory LRU cache hit
    cached_payload = runtime.evaluation_cache.get(cache_key)
    if cached_payload is not None:
        if consumed_quota:
            session.commit()
        return EvaluationResponse.model_validate(cached_payload)

    # 2. Persistent DB snapshot hit for default public grid (survives restarts)
    if request.max_goals == 8:
        existing_saved = repo.find_saved_evaluation_by_signature(
            model_version=request.model_version,
            competition_code=request.competition_code,
            warmup_seasons=request.warmup_seasons,
            evaluation_seasons=request.evaluation_seasons,
            data_snapshot_hash=snapshot_hash,
        )
        if existing_saved is not None:
            persisted_payload = dict(existing_saved.payload)
            persisted_payload["slug"] = existing_saved.slug
            runtime.evaluation_cache.set(cache_key, persisted_payload)
            if consumed_quota:
                session.commit()
            return EvaluationResponse.model_validate(persisted_payload)

    # 3. Cache miss: enforce strict per-IP heavy-compute rate limit
    try:
        runtime.enforce_rate_limit(runtime.evaluation_limiter, "evaluation")
    except HTTPException:
        if consumed_quota:
            session.rollback()
        raise

    try:
        experiment = run_experiment(
            repo,
            competition_code=request.competition_code,
            warmup_season_names=request.warmup_seasons,
            evaluation_season_names=request.evaluation_seasons,
            model_id=request.model_version,
            max_goals=request.max_goals,
        )
    except ValueError as error:
        if consumed_quota:
            session.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error

    preds_df = experiment.predictions
    model_metrics = to_metrics_schema(experiment.evaluation)
    baseline_eval = evaluate_naive_league_baseline(preds_df)
    baseline_metrics = to_metrics_schema(baseline_eval)
    frequencies = compute_outcome_frequencies(preds_df)
    calibration = compute_calibration_curve(preds_df, num_bins=10)

    season_breakdown: list[SeasonMetricsItemSchema] = []
    for season_name in request.evaluation_seasons:
        season_slice = preds_df.loc[preds_df["season_name"] == season_name]
        if not season_slice.empty:
            season_eval = evaluate_outcome_probabilities(season_slice)
            season_breakdown.append(
                SeasonMetricsItemSchema(
                    season_name=season_name,
                    metrics=to_metrics_schema(season_eval),
                )
            )

    match_ids = [
        int(mid)
        for mid in preds_df["match_id"].dropna().tolist()
        if mid is not None
    ]
    odds_map = repo.get_match_1x2_odds_map(match_ids)
    bookmaker_benchmark = build_bookmaker_benchmark(preds_df, odds_map)

    match_predictions: list[EvaluatedMatchPredictionSchema] = []
    for row in preds_df.itertuples(index=False):
        mass = float(row.probability_mass)
        p_h = float(row.home_win_probability) / mass
        p_d = float(row.draw_probability) / mass
        p_a = float(row.away_win_probability) / mass
        outcomes: tuple[Literal["H", "D", "A"], ...] = ("H", "D", "A")
        probs = (p_h, p_d, p_a)
        pred_res = outcomes[probs.index(max(probs))]
        mid = (
            int(row.match_id)
            if getattr(row, "match_id", None) is not None
            and not pd.isna(row.match_id)
            else None
        )
        bm = odds_map.get(mid) if mid is not None else None
        bm_probs = bm.implied_probabilities if bm is not None else None
        match_date_str = (
            row.match_date.strftime("%Y-%m-%d")
            if hasattr(row.match_date, "strftime")
            else str(row.match_date)[:10]
        )
        match_predictions.append(
            EvaluatedMatchPredictionSchema(
                match_id=mid,
                season_name=str(row.season_name),
                match_date=match_date_str,
                home_team=str(row.home_team),
                away_team=str(row.away_team),
                home_goals=int(row.home_goals),
                away_goals=int(row.away_goals),
                actual_result=str(row.result),  # type: ignore[arg-type]
                expected_home_goals=float(row.expected_home_goals),
                expected_away_goals=float(row.expected_away_goals),
                home_win_probability=p_h,
                draw_probability=p_d,
                away_win_probability=p_a,
                predicted_result=pred_res,
                correct=(pred_res == str(row.result)),
                bookmaker_source=bm.source if bm else None,
                bookmaker_home_prob=bm_probs[0] if bm_probs else None,
                bookmaker_draw_prob=bm_probs[1] if bm_probs else None,
                bookmaker_away_prob=bm_probs[2] if bm_probs else None,
            )
        )

    eval_response = EvaluationResponse(
        slug=None,
        status="completed",
        model_version=request.model_version,
        data_snapshot_hash=snapshot_hash,
        created_at=utc_now(),
        competition_code=request.competition_code,
        warmup_seasons=request.warmup_seasons,
        evaluation_seasons=request.evaluation_seasons,
        model_metrics=model_metrics,
        league_baseline_metrics=baseline_metrics,
        bookmaker_benchmark=bookmaker_benchmark,
        outcome_frequencies=OutcomeFrequencySummarySchema(
            predicted_home=frequencies.predicted_home,
            predicted_draw=frequencies.predicted_draw,
            predicted_away=frequencies.predicted_away,
            observed_home=frequencies.observed_home,
            observed_draw=frequencies.observed_draw,
            observed_away=frequencies.observed_away,
        ),
        calibration_curve=[
            CalibrationBinSchema(
                bin_index=b.bin_index,
                bin_lower=b.bin_lower,
                bin_upper=b.bin_upper,
                sample_count=b.sample_count,
                mean_predicted_probability=b.mean_predicted_probability,
                observed_frequency=b.observed_frequency,
            )
            for b in calibration
        ],
        season_breakdown=season_breakdown,
        predictions=match_predictions,
    )

    if request.save_snapshot:
        saved = repo.save_evaluation_snapshot(
            model_version=request.model_version,
            competition_code=request.competition_code,
            warmup_seasons=request.warmup_seasons,
            evaluation_seasons=request.evaluation_seasons,
            data_snapshot_hash=snapshot_hash,
            payload=eval_response.model_dump(mode="json"),
        )
        session.commit()
        eval_response.slug = saved.slug
    elif consumed_quota:
        session.commit()

    runtime.evaluation_cache.set(cache_key, eval_response.model_dump(mode="json"))
    return eval_response


@router.get(
    "/{slug}",
    response_model=EvaluationResponse,
    summary="Retrieve a saved evaluation snapshot by permalink slug",
    response_description="Stored immutable walk-forward evaluation snapshot.",
    responses={
        404: {
            "model": ErrorResponse,
            "description": "Saved evaluation slug was not found.",
        }
    },
)
def get_evaluation_by_slug(
    slug: Annotated[
        str,
        Path(
            description=(
                "Unique permalink slug returned when an evaluation was "
                "created with `save_snapshot=True`."
            ),
            examples=["eval_9c4e12a8f0"],
        ),
    ],
    session: DbSessionDep,
) -> EvaluationResponse:
    """Load a previously persisted walk-forward evaluation report by `slug`."""
    saved = FootballRepository(session).get_saved_evaluation(slug)
    if saved is None:
        raise HTTPException(
            status_code=404,
            detail=f"Saved evaluation '{slug}' not found",
        )
    payload = dict(saved.payload)
    payload["slug"] = saved.slug
    return EvaluationResponse.model_validate(payload)
