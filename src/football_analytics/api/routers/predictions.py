"""Match prediction routes (/api/v1/predictions)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path

from football_analytics.analytics import default_registry, predict_fixture
from football_analytics.api.dependencies import (
    DbSessionDep,
    RuntimeDep,
    SessionCookieDep,
)
from football_analytics.api.metadata import MODEL_ID
from football_analytics.api.schemas import (
    Bookmaker1X2ComparisonSchema,
    ErrorResponse,
    HistoricalMatchContextSchema,
    PredictionRequest,
    PredictionResponse,
)
from football_analytics.api.serializers import (
    extract_1x2_from_odds_list,
    format_bookmaker_1x2,
    serialize_prediction_response,
)
from football_analytics.core.time import utc_now
from football_analytics.db.repository import FootballRepository

router = APIRouter(prefix="/api/v1/predictions", tags=["Predictions"])


@router.post(
    "",
    response_model=PredictionResponse,
    summary="Generate an explainable Sequential Poisson fixture prediction",
    response_description=(
        "Full fixture forecast with expected goals, score matrix, fair odds, "
        "and strength decomposition."
    ),
    responses={
        400: {
            "model": ErrorResponse,
            "description": (
                "Invalid model version, competition/season parameters, or "
                "insufficient team history."
            ),
        },
        404: {
            "model": ErrorResponse,
            "description": (
                "Referenced historical `match_id` or upcoming `fixture_id` "
                "was not found."
            ),
        },
    },
)
def create_prediction(
    request: PredictionRequest,
    session: DbSessionDep,
    runtime: RuntimeDep,
    fq_session: SessionCookieDep = None,
) -> PredictionResponse:
    """Compute a fixture prediction using the Sequential Independent Poisson model."""
    runtime.enforce_rate_limit(runtime.prediction_limiter, "prediction")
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
        resource_type="prediction",
    )

    repo = FootballRepository(session)
    home_team = request.home_team
    away_team = request.away_team
    as_of_date = request.as_of_date
    historical_context: HistoricalMatchContextSchema | None = None
    bookmaker_comparison: Bookmaker1X2ComparisonSchema | None = None

    if request.mode == "historical" and request.match_id is not None:
        match_detail = repo.get_match_detail(request.match_id)
        if match_detail is None:
            if consumed_quota:
                session.rollback()
            raise HTTPException(
                status_code=404,
                detail=f"Historical match {request.match_id} not found",
            )
        home_team = str(match_detail["home_team"])
        away_team = str(match_detail["away_team"])
        as_of_date = match_detail["match_date"]  # type: ignore[assignment]
        historical_context = HistoricalMatchContextSchema(
            match_id=int(match_detail["id"]),  # type: ignore[arg-type]
            match_date=match_detail["match_date"],  # type: ignore[arg-type]
            season_name=str(match_detail["season_name"]),
            actual_home_goals=int(match_detail["home_goals"]),  # type: ignore[arg-type]
            actual_away_goals=int(match_detail["away_goals"]),  # type: ignore[arg-type]
            actual_result=str(match_detail["result"]),  # type: ignore[arg-type]
            actual_ht_home_goals=match_detail["home_half_time_goals"],  # type: ignore[arg-type]
            actual_ht_away_goals=match_detail["away_half_time_goals"],  # type: ignore[arg-type]
        )
        odds_map = repo.get_match_1x2_odds_map([request.match_id])
        if request.match_id in odds_map:
            bookmaker_comparison = format_bookmaker_1x2(odds_map[request.match_id])

    elif request.mode == "upcoming" and request.fixture_id is not None:
        fixture_detail = repo.get_scheduled_fixture_detail(request.fixture_id)
        if fixture_detail is None:
            if consumed_quota:
                session.rollback()
            raise HTTPException(
                status_code=404,
                detail=f"Scheduled fixture {request.fixture_id} not found",
            )
        home_team = str(fixture_detail["home_team"])
        away_team = str(fixture_detail["away_team"])
        fixture_odds = fixture_detail.get("odds", [])
        if isinstance(fixture_odds, list):
            bm_1x2 = extract_1x2_from_odds_list(fixture_odds)
            if bm_1x2 is not None:
                bookmaker_comparison = format_bookmaker_1x2(bm_1x2)

    assert home_team is not None and away_team is not None

    try:
        forecast = predict_fixture(
            repo,
            competition_code=request.competition_code,
            season_names=request.season_names,
            home_team=home_team,
            away_team=away_team,
            model_id=request.model_version,
            max_goals=request.max_goals,
            as_of_date=as_of_date,
            exclude_match_id=request.match_id,
            allow_neutral_teams=(request.mode in ("historical", "upcoming")),
        )
    except ValueError as error:
        if consumed_quota:
            session.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error

    snapshot_hash = repo.compute_data_snapshot_hash(
        competition_code=request.competition_code,
        season_names=request.season_names,
    )
    response_payload = serialize_prediction_response(
        forecast=forecast,
        mode=request.mode,
        seasons_used=request.season_names,
        as_of_date=as_of_date,
        snapshot_hash=snapshot_hash,
        created_at=utc_now(),
        historical_context=historical_context,
        bookmaker_comparison=bookmaker_comparison,
    )

    if request.save_snapshot:
        saved = repo.save_prediction_snapshot(
            model_version=request.model_version,
            mode=request.mode,
            competition_code=request.competition_code,
            seasons_used=request.season_names,
            home_team=home_team,
            away_team=away_team,
            as_of_date=as_of_date,
            match_id=request.match_id,
            fixture_id=request.fixture_id,
            data_snapshot_hash=snapshot_hash,
            payload=response_payload.model_dump(mode="json"),
        )
        session.commit()
        response_payload.slug = saved.slug
    elif consumed_quota:
        session.commit()

    return response_payload


@router.get(
    "/{slug}",
    response_model=PredictionResponse,
    summary="Retrieve a saved prediction snapshot by permalink slug",
    response_description="Stored immutable prediction snapshot.",
    responses={
        404: {
            "model": ErrorResponse,
            "description": "Saved prediction slug was not found.",
        }
    },
)
def get_prediction_by_slug(
    slug: Annotated[
        str,
        Path(
            description=(
                "Unique permalink slug returned when a prediction was "
                "created with `save_snapshot=True`."
            ),
            examples=["pred_8f3a19c2b4"],
        ),
    ],
    session: DbSessionDep,
) -> PredictionResponse:
    """Load a previously persisted prediction snapshot by its permalink `slug`."""
    saved = FootballRepository(session).get_saved_prediction(slug)
    if saved is None:
        raise HTTPException(
            status_code=404,
            detail=f"Saved prediction '{slug}' not found",
        )
    payload = dict(saved.payload)
    payload["slug"] = saved.slug
    return PredictionResponse.model_validate(payload)
