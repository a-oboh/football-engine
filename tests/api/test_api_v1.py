from __future__ import annotations

from collections.abc import Generator
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from football_analytics.api.dependencies import get_db_session
from football_analytics.api.main import create_app
from football_analytics.db.base import Base
from football_analytics.db.repository import FootballRepository


@pytest.fixture
def session() -> Generator[Session]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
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


def _build_client(session: Session, **app_kwargs) -> TestClient:
    app = create_app(enable_background_scheduler=False, **app_kwargs)

    def _override_db() -> Generator[Session]:
        yield session

    app.dependency_overrides[get_db_session] = _override_db
    return TestClient(app)


def test_overview_and_catalogue_endpoints(session: Session) -> None:
    client = _build_client(session)

    overview_res = client.get("/api/v1/overview")
    assert overview_res.status_code == 200
    overview = overview_res.json()
    assert overview["total_matches"] == 4
    assert overview["total_competitions"] == 1
    assert overview["total_seasons"] == 2
    assert overview["total_teams"] == 3
    assert overview["competitions"][0]["code"] == "EPL"
    assert overview["active_model"]["id"] == "sequential-poisson-v1"

    teams_res = client.get(
        "/api/v1/teams",
        params=[
            ("competition_code", "EPL"),
            ("season", "2024-25"),
            ("season", "2025-26"),
        ],
    )
    assert teams_res.status_code == 200
    assert teams_res.json()["teams"] == ["Arsenal", "Chelsea", "Liverpool"]


def test_prediction_hypothetical_and_historical_modes_and_permalink(
    session: Session,
) -> None:
    client = _build_client(session, auth_enforced=False)

    # 1. Hypothetical prediction
    hyp_res = client.post(
        "/api/v1/predictions",
        json={
            "competition_code": "EPL",
            "season_names": ["2024-25", "2025-26"],
            "mode": "hypothetical",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "max_goals": 8,
            "save_snapshot": True,
        },
    )
    assert hyp_res.status_code == 200
    hyp_resp = hyp_res.json()
    assert hyp_resp["slug"] is not None
    assert hyp_resp["slug"].startswith("pred_")
    assert hyp_resp["explanation"]["total_league_matches"] == 4
    assert hyp_resp["score_matrix"]["max_goals"] == 8
    assert len(hyp_resp["top_scores"]) == 6

    # Retrieve by slug
    loaded_res = client.get(f"/api/v1/predictions/{hyp_resp['slug']}")
    assert loaded_res.status_code == 200
    loaded = loaded_res.json()
    assert loaded["slug"] == hyp_resp["slug"]
    assert loaded["expected_goals"]["home"] == pytest.approx(
        hyp_resp["expected_goals"]["home"]
    )

    # 2. Historical prediction on match_id=3 (2025-08-20) uses only prior matches
    hist_res = client.post(
        "/api/v1/predictions",
        json={
            "competition_code": "EPL",
            "season_names": ["2024-25", "2025-26"],
            "mode": "historical",
            "match_id": 3,
            "max_goals": 8,
            "save_snapshot": True,
        },
    )
    assert hist_res.status_code == 200
    hist_resp = hist_res.json()
    assert hist_resp["explanation"]["total_league_matches"] == 2
    assert hist_resp["historical_context"] is not None
    assert hist_resp["historical_context"]["actual_result"] == "D"
    assert hist_resp["bookmaker_comparison"] is not None
    assert hist_resp["bookmaker_comparison"]["source"] == "B365"


def test_walk_forward_evaluation_endpoint_and_bookmaker_benchmark(
    session: Session,
) -> None:
    client = _build_client(session, auth_enforced=False)

    res = client.post(
        "/api/v1/evaluations",
        json={
            "competition_code": "EPL",
            "warmup_seasons": ["2024-25"],
            "evaluation_seasons": ["2025-26"],
            "max_goals": 8,
            "save_snapshot": True,
        },
    )
    assert res.status_code == 200
    resp = res.json()
    assert resp["slug"] is not None
    assert resp["slug"].startswith("eval_")
    assert resp["model_metrics"]["matches"] == 2
    assert resp["league_baseline_metrics"]["matches"] == 2
    assert resp["bookmaker_benchmark"] is not None
    assert resp["bookmaker_benchmark"]["evaluated_matches_with_odds"] == 1
    assert len(resp["calibration_curve"]) == 10
    assert len(resp["predictions"]) == 2

    loaded_res = client.get(f"/api/v1/evaluations/{resp['slug']}")
    assert loaded_res.status_code == 200
    loaded = loaded_res.json()
    assert loaded["slug"] == resp["slug"]
    assert loaded["model_metrics"]["log_loss"] == pytest.approx(
        resp["model_metrics"]["log_loss"]
    )


def test_openapi_schema_generation_and_swagger_metadata() -> None:
    app = create_app(enable_background_scheduler=False)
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
    public_client = _build_client(session, show_internal_details=False)
    assert public_client.app.docs_url is None  # type: ignore[union-attr]
    assert public_client.app.redoc_url is None  # type: ignore[union-attr]
    assert public_client.app.openapi_url is None  # type: ignore[union-attr]

    assert public_client.get("/api/v1/sync/status").status_code == 403

    dev_client = _build_client(session, show_internal_details=True)
    assert dev_client.app.docs_url == "/docs"  # type: ignore[union-attr]
    assert dev_client.app.redoc_url == "/redoc"  # type: ignore[union-attr]
    assert dev_client.app.openapi_url == "/openapi.json"  # type: ignore[union-attr]

    dev_status = dev_client.get("/api/v1/sync/status")
    assert dev_status.status_code == 200
    assert len(dev_status.json()["supported_leagues"]) > 0


def test_admin_api_key_auth_allows_cron_even_in_public_mode(
    session: Session,
) -> None:
    client = _build_client(
        session,
        show_internal_details=False,
        admin_api_key="top-secret-cron-key",
    )

    # Missing or wrong key -> 403
    assert client.get("/api/v1/sync/status").status_code == 403
    assert (
        client.get(
            "/api/v1/sync/status",
            headers={"X-Admin-Key": "wrong-key"},
        ).status_code
        == 403
    )

    # Valid X-Admin-Key -> allowed
    ok1 = client.get(
        "/api/v1/sync/status",
        headers={"X-Admin-Key": "top-secret-cron-key"},
    )
    assert ok1.status_code == 200
    assert len(ok1.json()["supported_leagues"]) > 0

    # Valid Authorization: Bearer -> allowed
    ok2 = client.get(
        "/api/v1/sync/status",
        headers={"Authorization": "Bearer top-secret-cron-key"},
    )
    assert ok2.status_code == 200
    assert len(ok2.json()["supported_leagues"]) > 0


def test_evaluation_caching_and_rate_limiting(session: Session) -> None:
    client = _build_client(session, evaluation_rate_limit=1, auth_enforced=False)

    payload_a = {
        "competition_code": "EPL",
        "warmup_seasons": ["2024-25"],
        "evaluation_seasons": ["2025-26"],
        "max_goals": 8,
        "save_snapshot": True,
    }
    first_res = client.post("/api/v1/evaluations", json=payload_a)
    assert first_res.status_code == 200
    first = first_res.json()
    assert first["slug"] is not None

    # Repeat identical request hits cache and does NOT trigger rate limit
    second_res = client.post("/api/v1/evaluations", json=payload_a)
    assert second_res.status_code == 200
    second = second_res.json()
    assert second["slug"] == first["slug"]
    assert second["model_metrics"]["log_loss"] == pytest.approx(
        first["model_metrics"]["log_loss"]
    )

    # Distinct uncached request (max_goals=10) hits the 1/min compute rate limit -> 429
    payload_b = {
        "competition_code": "EPL",
        "warmup_seasons": ["2024-25"],
        "evaluation_seasons": ["2025-26"],
        "max_goals": 10,
        "save_snapshot": False,
    }
    rate_limited = client.post("/api/v1/evaluations", json=payload_b)
    assert rate_limited.status_code == 429
    assert "Retry-After" in rate_limited.headers


def test_feedback_submission_rate_limit_and_admin_listing(session: Session) -> None:
    client = _build_client(
        session,
        show_internal_details=False,
        admin_api_key="beta-admin",
        feedback_rate_limit=1,
    )

    res = client.post(
        "/api/v1/feedback",
        json={
            "category": "league_request",
            "email": "tester@example.com",
            "message": "Please add Eredivisie!",
            "page_path": "/predict",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "received"
    assert body["id"] > 0

    # Second submission from same IP within 1 minute hits rate limit
    rate_limited = client.post(
        "/api/v1/feedback",
        json={
            "category": "feature_request",
            "message": "Another request too quickly",
        },
    )
    assert rate_limited.status_code == 429

    # Listing feedback requires admin auth
    assert client.get("/api/v1/feedback").status_code == 403

    items_res = client.get(
        "/api/v1/feedback",
        headers={"X-Admin-Key": "beta-admin"},
    )
    assert items_res.status_code == 200
    items = items_res.json()
    assert len(items) == 1
    assert items[0]["category"] == "league_request"
    assert items[0]["email"] == "tester@example.com"
    assert items[0]["message"] == "Please add Eredivisie!"
