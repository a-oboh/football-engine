from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from football_analytics.api.main import create_app
from football_analytics.api.schemas import (
    EvaluationRequest,
    PredictionRequest,
)
from football_analytics.db.base import Base
from football_analytics.db.repository import FootballRepository


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        repo = FootballRepository(session)
        comp = repo.get_or_create_competition(
            name="Premier League",
            code="EPL",
            api_football_id=39,
            country="England",
        )
        s24 = repo.get_or_create_season(competition=comp, name="2024-25")
        s25 = repo.get_or_create_season(competition=comp, name="2025-26")

        arsenal = repo.get_or_create_team("Arsenal")
        chelsea = repo.get_or_create_team("Chelsea")
        liverpool = repo.get_or_create_team("Liverpool")

        m1 = repo.create_match(
            season_id=s24.id,
            home_team_id=arsenal.id,
            away_team_id=chelsea.id,
            referee_id=None,
            match_date=date(2024, 9, 1),
            kickoff_time=None,
            home_goals=3,
            away_goals=1,
            result="H",
            home_half_time_goals=2,
            away_half_time_goals=0,
            half_time_result="H",
        )
        repo.create_odds(m1.id, "PS", "1X2", "H", None, "closing", 1.75)
        repo.create_odds(m1.id, "PS", "1X2", "D", None, "closing", 3.80)
        repo.create_odds(m1.id, "PS", "1X2", "A", None, "closing", 4.60)

        repo.create_match(
            season_id=s24.id,
            home_team_id=chelsea.id,
            away_team_id=liverpool.id,
            referee_id=None,
            match_date=date(2024, 10, 1),
            kickoff_time=None,
            home_goals=1,
            away_goals=2,
            result="A",
            home_half_time_goals=1,
            away_half_time_goals=1,
            half_time_result="D",
        )

        m3 = repo.create_match(
            season_id=s25.id,
            home_team_id=liverpool.id,
            away_team_id=arsenal.id,
            referee_id=None,
            match_date=date(2025, 8, 20),
            kickoff_time=None,
            home_goals=2,
            away_goals=2,
            result="D",
            home_half_time_goals=1,
            away_half_time_goals=1,
            half_time_result="D",
        )
        repo.create_odds(m3.id, "B365", "1X2", "H", None, "closing", 2.20)
        repo.create_odds(m3.id, "B365", "1X2", "D", None, "closing", 3.40)
        repo.create_odds(m3.id, "B365", "1X2", "A", None, "closing", 3.20)

        m4 = repo.create_match(
            season_id=s25.id,
            home_team_id=chelsea.id,
            away_team_id=arsenal.id,
            referee_id=None,
            match_date=date(2025, 9, 15),
            kickoff_time=None,
            home_goals=0,
            away_goals=2,
            result="A",
            home_half_time_goals=0,
            away_half_time_goals=1,
            half_time_result="A",
        )
        repo.create_match_statistics(
            match_id=m4.id,
            home_shots=10,
            away_shots=15,
            home_shots_on_target=3,
            away_shots_on_target=7,
            home_fouls=12,
            away_fouls=9,
            home_corners=4,
            away_corners=8,
            home_yellow_cards=2,
            away_yellow_cards=1,
            home_red_cards=0,
            away_red_cards=0,
        )
        session.commit()
        yield session


def _find_endpoint(app, path: str, method: str):
    for route in app.routes:
        if getattr(route, "path", None) == path and method.upper() in getattr(
            route, "methods", set()
        ):
            return route.endpoint
    raise AssertionError(f"Route {method} {path} not found")


def test_overview_and_catalogue_endpoints(session: Session) -> None:
    app = create_app()
    overview_fn = _find_endpoint(app, "/api/v1/overview", "GET")
    teams_fn = _find_endpoint(app, "/api/v1/teams", "GET")

    overview = overview_fn(session=session)
    assert overview.total_matches == 4
    assert overview.total_competitions == 1
    assert overview.total_seasons == 2
    assert overview.total_teams == 3
    assert overview.competitions[0].code == "EPL"
    assert overview.active_model.id == "sequential-poisson-v1"

    teams = teams_fn(
        competition_code="EPL",
        season=["2024-25", "2025-26"],
        session=session,
    )
    assert teams.teams == ["Arsenal", "Chelsea", "Liverpool"]


def test_prediction_hypothetical_and_historical_modes_and_permalink(
    session: Session,
) -> None:
    app = create_app(auth_enforced=False)
    create_pred_fn = _find_endpoint(app, "/api/v1/predictions", "POST")
    get_pred_fn = _find_endpoint(app, "/api/v1/predictions/{slug}", "GET")

    # 1. Hypothetical prediction
    hyp_req = PredictionRequest(
        competition_code="EPL",
        season_names=["2024-25", "2025-26"],
        mode="hypothetical",
        home_team="Arsenal",
        away_team="Chelsea",
        max_goals=8,
        save_snapshot=True,
    )
    hyp_resp = create_pred_fn(request=hyp_req, session=session)
    assert hyp_resp.slug is not None
    assert hyp_resp.slug.startswith("pred_")
    assert hyp_resp.explanation.total_league_matches == 4
    assert hyp_resp.score_matrix.max_goals == 8
    assert len(hyp_resp.top_scores) == 6

    # Retrieve by slug
    loaded = get_pred_fn(slug=hyp_resp.slug, session=session)
    assert loaded.slug == hyp_resp.slug
    assert loaded.expected_goals.home == pytest.approx(hyp_resp.expected_goals.home)

    # 2. Historical prediction on match_id=3 (2025-08-20) uses only prior matches
    hist_req = PredictionRequest(
        competition_code="EPL",
        season_names=["2024-25", "2025-26"],
        mode="historical",
        match_id=3,
        max_goals=8,
        save_snapshot=True,
    )
    hist_resp = create_pred_fn(request=hist_req, session=session)
    assert hist_resp.explanation.total_league_matches == 2
    assert hist_resp.historical_context is not None
    assert hist_resp.historical_context.actual_result == "D"
    assert hist_resp.bookmaker_comparison is not None
    assert hist_resp.bookmaker_comparison.source == "B365"


def test_walk_forward_evaluation_endpoint_and_bookmaker_benchmark(
    session: Session,
) -> None:
    app = create_app(auth_enforced=False)
    create_eval_fn = _find_endpoint(app, "/api/v1/evaluations", "POST")
    get_eval_fn = _find_endpoint(app, "/api/v1/evaluations/{slug}", "GET")

    req = EvaluationRequest(
        competition_code="EPL",
        warmup_seasons=["2024-25"],
        evaluation_seasons=["2025-26"],
        max_goals=8,
        save_snapshot=True,
    )
    resp = create_eval_fn(request=req, session=session)
    assert resp.slug is not None
    assert resp.slug.startswith("eval_")
    assert resp.model_metrics.matches == 2
    assert resp.league_baseline_metrics.matches == 2
    assert resp.bookmaker_benchmark is not None
    assert resp.bookmaker_benchmark.evaluated_matches_with_odds == 1
    assert len(resp.calibration_curve) == 10
    assert len(resp.predictions) == 2

    loaded = get_eval_fn(slug=resp.slug, session=session)
    assert loaded.slug == resp.slug
    assert loaded.model_metrics.log_loss == pytest.approx(resp.model_metrics.log_loss)


def test_openapi_schema_generation_and_swagger_metadata() -> None:
    app = create_app()
    schema = app.openapi()

    assert schema["info"]["title"] == "Football Engine Lab API"
    assert schema["info"]["version"] == "1.0.0"

    tag_names = [tag["name"] for tag in schema.get("tags", [])]
    assert tag_names == [
        "System",
        "Catalogue",
        "Explorer",
        "Predictions",
        "Evaluations",
        "Live API Sync",
        "Feedback",
        "Authentication",
        "Billing",
    ]

    expected_paths = {
        "/api/v1/health",
        "/api/v1/models",
        "/api/v1/overview",
        "/api/v1/competitions",
        "/api/v1/teams",
        "/api/v1/matches",
        "/api/v1/matches/{match_id}",
        "/api/v1/fixtures/upcoming",
        "/api/v1/predictions",
        "/api/v1/predictions/{slug}",
        "/api/v1/evaluations",
        "/api/v1/evaluations/{slug}",
        "/api/v1/sync",
        "/api/v1/sync/status",
        "/api/v1/sync/football-data",
        "/api/v1/sync/api-football",
        "/api/v1/sync/csvs",
        "/api/v1/sync/all",
        "/api/v1/feedback",
        "/api/v1/auth/username-available",
        "/api/v1/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
        "/api/v1/auth/me",
        "/api/v1/auth/google/start",
        "/api/v1/auth/google/callback",
        "/api/v1/billing/plans",
        "/api/v1/billing/status",
        "/api/v1/billing/checkout",
        "/api/v1/billing/portal",
        "/api/v1/webhooks/bachs",
    }
    assert set(schema["paths"].keys()) == expected_paths

    for path, methods in schema["paths"].items():
        for method, operation in methods.items():
            assert operation.get("summary"), f"Missing summary on {method} {path}"
            assert operation.get("description"), (
                f"Missing description on {method} {path}"
            )
            assert operation.get("tags"), f"Missing tags on {method} {path}"

    components = schema["components"]["schemas"]
    assert "PredictionRequest" in components
    assert "PredictionResponse" in components
    assert "EvaluationRequest" in components
    assert "EvaluationResponse" in components
    assert "ErrorResponse" in components


def test_internal_details_gate_hides_docs_and_blocks_sync_in_public_mode(
    session: Session,
) -> None:
    from fastapi import HTTPException

    public_app = create_app(show_internal_details=False)
    assert public_app.docs_url is None
    assert public_app.redoc_url is None
    assert public_app.openapi_url is None

    sync_status_public = _find_endpoint(public_app, "/api/v1/sync/status", "GET")
    with pytest.raises(HTTPException) as exc_info:
        sync_status_public(session=session)
    assert exc_info.value.status_code == 403

    dev_app = create_app(show_internal_details=True)
    assert dev_app.docs_url == "/docs"
    assert dev_app.redoc_url == "/redoc"
    assert dev_app.openapi_url == "/openapi.json"

    sync_status_dev = _find_endpoint(dev_app, "/api/v1/sync/status", "GET")
    status_resp = sync_status_dev(session=session)
    assert len(status_resp.supported_leagues) > 0


def test_admin_api_key_auth_allows_cron_even_in_public_mode(
    session: Session,
) -> None:
    from fastapi import HTTPException

    app = create_app(show_internal_details=False, admin_api_key="top-secret-cron-key")
    sync_status = _find_endpoint(app, "/api/v1/sync/status", "GET")

    # Missing or wrong key -> 403
    with pytest.raises(HTTPException) as exc1:
        sync_status(session=session)
    assert exc1.value.status_code == 403

    with pytest.raises(HTTPException) as exc2:
        sync_status(session=session, x_admin_key="wrong-key")
    assert exc2.value.status_code == 403

    # Valid X-Admin-Key -> allowed
    ok1 = sync_status(session=session, x_admin_key="top-secret-cron-key")
    assert len(ok1.supported_leagues) > 0

    # Valid Authorization: Bearer -> allowed
    ok2 = sync_status(session=session, authorization="Bearer top-secret-cron-key")
    assert len(ok2.supported_leagues) > 0


def test_evaluation_caching_and_rate_limiting(session: Session) -> None:
    from fastapi import HTTPException

    app = create_app(evaluation_rate_limit=1, auth_enforced=False)
    create_eval_fn = _find_endpoint(app, "/api/v1/evaluations", "POST")

    req_a = EvaluationRequest(
        competition_code="EPL",
        warmup_seasons=["2024-25"],
        evaluation_seasons=["2025-26"],
        max_goals=8,
        save_snapshot=True,
    )
    first = create_eval_fn(request=req_a, session=session)
    assert first.slug is not None

    # Repeat identical request hits cache and does NOT trigger rate limit
    second = create_eval_fn(request=req_a, session=session)
    assert second.slug == first.slug
    assert second.model_metrics.log_loss == pytest.approx(first.model_metrics.log_loss)

    # Distinct uncached request (max_goals=10) hits the 1/min compute rate limit -> 429
    req_b = EvaluationRequest(
        competition_code="EPL",
        warmup_seasons=["2024-25"],
        evaluation_seasons=["2025-26"],
        max_goals=10,
        save_snapshot=False,
    )
    with pytest.raises(HTTPException) as exc_info:
        create_eval_fn(request=req_b, session=session)
    assert exc_info.value.status_code == 429
    assert exc_info.value.headers is not None
    assert "Retry-After" in exc_info.value.headers


def test_feedback_submission_rate_limit_and_admin_listing(session: Session) -> None:
    from fastapi import HTTPException

    from football_analytics.api.schemas import FeedbackRequest

    app = create_app(
        show_internal_details=False,
        admin_api_key="beta-admin",
        feedback_rate_limit=1,
    )
    submit_fn = _find_endpoint(app, "/api/v1/feedback", "POST")
    list_fn = _find_endpoint(app, "/api/v1/feedback", "GET")

    res = submit_fn(
        request=FeedbackRequest(
            category="league_request",
            email="tester@example.com",
            message="Please add Eredivisie!",
            page_path="/predict",
        ),
        session=session,
    )
    assert res.status == "received"
    assert res.id > 0

    # Second submission from same IP within 1 minute hits rate limit
    with pytest.raises(HTTPException) as rl_exc:
        submit_fn(
            request=FeedbackRequest(
                category="feature_request",
                message="Another request too quickly",
            ),
            session=session,
        )
    assert rl_exc.value.status_code == 429

    # Listing feedback requires admin auth
    with pytest.raises(HTTPException) as auth_exc:
        list_fn(session=session)
    assert auth_exc.value.status_code == 403

    items = list_fn(session=session, x_admin_key="beta-admin")
    assert len(items) == 1
    assert items[0].category == "league_request"
    assert items[0].email == "tester@example.com"
    assert items[0].message == "Please add Eredivisie!"
