from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from bachs import BachsApiError
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from football_analytics.api.dependencies import get_db_session
from football_analytics.api.main import create_app
from football_analytics.db.base import Base
from football_analytics.db.models import BachsWebhookEvent, BillingCheckoutOperation
from football_analytics.db.repository import FootballRepository

TEST_WEBHOOK_SECRET = "whsec_test_signing_secret_123456"


def _sign_bachs_webhook(
    payload: dict,
    *,
    secret: str = TEST_WEBHOOK_SECRET,
    timestamp: int | None = None,
) -> tuple[bytes, dict[str, str]]:
    raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ts = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(
        secret.encode("utf-8"),
        f"{ts}.".encode() + raw_body,
        hashlib.sha256,
    ).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-Bachs-Timestamp": str(ts),
        "X-Bachs-Signature": digest,
        "X-Bachs-Signature-V2": f"t={ts},v1={digest}",
    }
    return raw_body, headers


class FakeCheckoutSessions:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.next_error: Exception | None = None
        self.counter = 0

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.next_error is not None:
            err = self.next_error
            self.next_error = None
            raise err
        self.counter += 1
        expires = (datetime.now(UTC) + timedelta(minutes=30)).isoformat()
        return SimpleNamespace(
            checkout_id=f"chk_test_{self.counter}",
            checkout_url=f"https://checkout.bachs.io/c/test_{self.counter}",
            status="open",
            expires_at=expires,
        )


class FakeCustomerPortal:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.counter = 0

    def create_session(self, customer_id: str, **kwargs):
        self.calls.append(customer_id)
        self.counter += 1
        return SimpleNamespace(
            id=f"psn_test_{self.counter}",
            url=f"https://portal.bachs.io/s/test_{customer_id}_{self.counter}",
        )


class FakeBachsClient:
    def __init__(self) -> None:
        self.checkout_sessions = FakeCheckoutSessions()
        self.customer_portal = FakeCustomerPortal()

    def close(self) -> None:
        return None


@pytest.fixture
def seeded_engine():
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

        repo.create_match(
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
        repo.create_match(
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
        session.commit()
    return engine


@pytest.fixture
def env_billing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "")
    monkeypatch.setenv("BACHS_API_KEY", "sk_sandbox_test_key")
    monkeypatch.setenv("BACHS_PRO_PRODUCT_ID", "prod_monthly_test")
    monkeypatch.setenv("BACHS_PRO_YEARLY_PRODUCT_ID", "prod_yearly_test")
    monkeypatch.setenv("BACHS_CHECKOUT_SUCCESS_URL", "http://localhost:5173/account")
    monkeypatch.setenv("BACHS_CHECKOUT_CANCEL_URL", "")


def _make_client(
    engine,
    *,
    fake_bachs: FakeBachsClient,
    pred_limit: int = 2,
    eval_limit: int = 1,
) -> TestClient:
    app = create_app(
        auth_enforced=True,
        auth_secret_key="unit-test-auth-secret-32-bytes-key",
        auth_cookie_secure=False,
        free_daily_predictions_limit=pred_limit,
        free_daily_evaluations_limit=eval_limit,
        auth_rate_limit=100,
        prediction_rate_limit=100,
        evaluation_rate_limit=100,
        bachs_client=fake_bachs,
        bachs_webhook_secret=TEST_WEBHOOK_SECRET,
        enable_background_scheduler=False,
    )

    def _override_db() -> Generator[Session]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    return TestClient(app)


def test_email_auth_lifecycle_and_disabled_google_oauth(
    seeded_engine,
    env_billing,
) -> None:
    client = _make_client(seeded_engine, fake_bachs=FakeBachsClient())

    # Unauthenticated /auth/me reports Google OAuth disabled
    me_anon = client.get("/api/v1/auth/me")
    assert me_anon.status_code == 200
    body = me_anon.json()
    assert body["authenticated"] is False
    assert body["auth_enforced"] is True
    assert body["google_auth_enabled"] is False

    # Google OAuth start & callback strictly disabled (HTTP 503)
    assert client.get("/api/v1/auth/google/start").status_code == 503
    assert (
        client.get("/api/v1/auth/google/callback?code=abc&state=xyz").status_code == 503
    )

    # Username availability & regex validation before signup
    too_short = client.get("/api/v1/auth/username-available?username=ab").json()
    assert too_short["valid"] is False
    assert too_short["available"] is False

    bad_edges = client.get("/api/v1/auth/username-available?username=_alice_").json()
    assert bad_edges["valid"] is False
    assert bad_edges["available"] is False

    bad_chars = client.get("/api/v1/auth/username-available?username=alice!1").json()
    assert bad_chars["valid"] is False
    assert bad_chars["available"] is False

    avail_before = client.get(
        "/api/v1/auth/username-available?username=Alice_Quant"
    ).json()
    assert avail_before["valid"] is True
    assert avail_before["available"] is True
    assert avail_before["username"] == "alice_quant"

    # Invalid username rejected on register (400)
    bad_reg = client.post(
        "/api/v1/auth/register",
        json={
            "username": "-invalid-",
            "email": "invalid@example.com",
            "name": "Invalid Name",
            "password": "securepassword123",
        },
    )
    assert bad_reg.status_code == 400

    # Register new account
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "username": "Alice_Quant",
            "email": "Alice@Example.com",
            "name": "Alice Quant",
            "password": "securepassword123",
        },
    )
    assert reg.status_code == 200
    reg_data = reg.json()
    assert reg_data["authenticated"] is True
    assert reg_data["user"]["username"] == "alice_quant"
    assert reg_data["user"]["email"] == "alice@example.com"
    assert reg_data["user"]["tier"] == "free"
    assert reg_data["usage"]["predictions_limit"] == 2
    assert reg_data["usage"]["evaluations_limit"] == 1

    # Username now unavailable in DB (case-insensitive)
    avail_after = client.get(
        "/api/v1/auth/username-available?username=ALICE_QUANT"
    ).json()
    assert avail_after["valid"] is True
    assert avail_after["available"] is False

    # Duplicate username rejected with 409
    dup_user = client.post(
        "/api/v1/auth/register",
        json={
            "username": "alice_quant",
            "email": "other@example.com",
            "name": "Other User",
            "password": "securepassword123",
        },
    )
    assert dup_user.status_code == 409

    # Duplicate email rejected with 409
    dup = client.post(
        "/api/v1/auth/register",
        json={
            "username": "alice_second",
            "email": "alice@example.com",
            "name": "Alice Duplicate",
            "password": "securepassword123",
        },
    )
    assert dup.status_code == 409

    # Logout revokes session
    logout = client.post("/api/v1/auth/logout")
    assert logout.status_code == 200
    assert client.get("/api/v1/auth/me").json()["authenticated"] is False

    # Wrong password rejected with 401
    bad_login = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "wrongpassword"},
    )
    assert bad_login.status_code == 401

    # Valid login restores session
    good_login = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "securepassword123"},
    )
    assert good_login.status_code == 200
    assert good_login.json()["authenticated"] is True


def test_public_read_routes_and_freemium_quota_enforcement(
    seeded_engine,
    env_billing,
) -> None:
    client = _make_client(
        seeded_engine,
        fake_bachs=FakeBachsClient(),
        pred_limit=2,
        eval_limit=1,
    )

    # Public read routes work without login
    assert client.get("/api/v1/overview").status_code == 200
    assert client.get("/api/v1/competitions").status_code == 200
    assert client.get("/api/v1/billing/plans").status_code == 200

    pred_payload = {
        "competition_code": "EPL",
        "season_names": ["2024-25", "2025-26"],
        "mode": "hypothetical",
        "home_team": "Arsenal",
        "away_team": "Chelsea",
        "max_goals": 8,
        "save_snapshot": False,
    }
    eval_payload = {
        "competition_code": "EPL",
        "warmup_seasons": ["2024-25"],
        "evaluation_seasons": ["2025-26"],
        "max_goals": 8,
        "save_snapshot": False,
    }

    # Unauthenticated predictions & evaluations return 401
    assert client.post("/api/v1/predictions", json=pred_payload).status_code == 401
    assert client.post("/api/v1/evaluations", json=eval_payload).status_code == 401

    # Sign up as Free user
    client.post(
        "/api/v1/auth/register",
        json={
            "username": "free_user",
            "email": "free@example.com",
            "name": "Free User",
            "password": "password1234",
        },
    )

    # Invalid prediction (400) does NOT consume quota
    bad_pred = dict(pred_payload, home_team="Unknown FC")
    assert client.post("/api/v1/predictions", json=bad_pred).status_code == 400
    assert client.get("/api/v1/auth/me").json()["usage"]["predictions_used"] == 0

    # Consume 2/2 predictions -> 3rd returns 402 QUOTA_EXCEEDED
    assert client.post("/api/v1/predictions", json=pred_payload).status_code == 200
    assert client.post("/api/v1/predictions", json=pred_payload).status_code == 200
    blocked_pred = client.post("/api/v1/predictions", json=pred_payload)
    assert blocked_pred.status_code == 402
    assert blocked_pred.json()["detail"]["code"] == "QUOTA_EXCEEDED"
    assert blocked_pred.json()["detail"]["resource"] == "prediction"

    # Consume 1/1 evaluations -> 2nd returns 402 QUOTA_EXCEEDED
    assert client.post("/api/v1/evaluations", json=eval_payload).status_code == 200
    blocked_eval = client.post("/api/v1/evaluations", json=eval_payload)
    assert blocked_eval.status_code == 402
    assert blocked_eval.json()["detail"]["code"] == "QUOTA_EXCEEDED"
    assert blocked_eval.json()["detail"]["resource"] == "evaluation"


def test_bachs_checkout_idempotency_webhooks_and_access_transitions(
    seeded_engine,
    env_billing,
) -> None:
    fake_bachs = FakeBachsClient()
    client = _make_client(
        seeded_engine,
        fake_bachs=fake_bachs,
        pred_limit=1,
        eval_limit=1,
    )

    reg = client.post(
        "/api/v1/auth/register",
        json={
            "username": "pro_candidate",
            "email": "pro@example.com",
            "name": "Pro Candidate",
            "password": "password1234",
        },
    )
    user_id = reg.json()["user"]["id"]

    # 1. Uncertain write retains Idempotency-Key and reuses it on retry
    fake_bachs.checkout_sessions.next_error = BachsApiError(
        503,
        {"detail": "Temporary upstream outage", "error_code": "SERVICE_UNAVAILABLE"},
        outcome_unknown=True,
    )
    first_try = client.post("/api/v1/billing/checkout", json={"plan": "yearly"})
    assert first_try.status_code == 503

    second_try = client.post("/api/v1/billing/checkout", json={"plan": "yearly"})
    assert second_try.status_code == 200
    assert second_try.json()["action"] == "checkout"
    assert second_try.json()["url"] == "https://checkout.bachs.io/c/test_1"
    assert len(fake_bachs.checkout_sessions.calls) == 2
    assert (
        fake_bachs.checkout_sessions.calls[0]["idempotency_key"]
        == fake_bachs.checkout_sessions.calls[1]["idempotency_key"]
    )
    # Localhost success_url was stripped; server selected yearly product ID
    sent = fake_bachs.checkout_sessions.calls[1]
    assert sent["product_cart"] == [{"product_id": "prod_yearly_test", "quantity": 1}]
    assert sent["billing_currency"] == "USD"
    assert sent["metadata"]["user_id"] == str(user_id)
    assert "success_url" not in sent

    # 2. Invalid webhook signature returns 400
    bad_raw, bad_headers = _sign_bachs_webhook(
        {"id": "evt_bad", "type": "customer.subscription.created", "data": {}},
        secret="whsec_wrong_secret",
    )
    assert (
        client.post(
            "/api/v1/webhooks/bachs",
            content=bad_raw,
            headers=bad_headers,
        ).status_code
        == 400
    )

    # 3. Verified customer.subscription.created activates Pro access
    t1 = "2026-12-24T12:00:00Z"
    created_payload = {
        "id": "evt_sub_created_1",
        "type": "customer.subscription.created",
        "created_at": t1,
        "organization_id": "acct_test",
        "data": {
            "subscription_id": "sub_pro_1",
            "customer": {
                "customer_id": "cust_pro_1",
                "email": "pro@example.com",
                "name": "Pro Candidate",
            },
            "product_id": "prod_yearly_test",
            "status": "active",
            "currency": "USD",
            "amount": "100.00",
            "billing_cycle": {"interval": "year", "frequency": 1},
            "current_period_start": "2026-12-24T12:00:00Z",
            "current_period_end": "2027-12-24T12:00:00Z",
            "cancel_at_period_end": False,
            "metadata": {"user_id": str(user_id), "plan": "yearly"},
        },
    }
    raw1, headers1 = _sign_bachs_webhook(created_payload)
    wh1 = client.post("/api/v1/webhooks/bachs", content=raw1, headers=headers1)
    assert wh1.status_code == 200
    assert wh1.json()["status"] == "processed"

    # Duplicate event delivery is idempotent
    wh1_dup = client.post("/api/v1/webhooks/bachs", content=raw1, headers=headers1)
    assert wh1_dup.status_code == 200
    assert wh1_dup.json()["status"] == "duplicate"

    # User now has unlimited Pro access (can run >1 prediction)
    pred_payload = {
        "competition_code": "EPL",
        "season_names": ["2024-25", "2025-26"],
        "mode": "hypothetical",
        "home_team": "Arsenal",
        "away_team": "Chelsea",
        "max_goals": 8,
        "save_snapshot": False,
    }
    assert client.post("/api/v1/predictions", json=pred_payload).status_code == 200
    assert client.post("/api/v1/predictions", json=pred_payload).status_code == 200

    # Active subscriber clicking checkout again is routed to Customer Portal
    re_checkout = client.post("/api/v1/billing/checkout", json={"plan": "monthly"})
    assert re_checkout.status_code == 200
    assert re_checkout.json()["action"] == "portal"
    assert "portal.bachs.io" in re_checkout.json()["url"]

    # Direct portal endpoint uses user's own customer_id
    portal_resp = client.post("/api/v1/billing/portal")
    assert portal_resp.status_code == 200
    assert fake_bachs.customer_portal.calls[-1] == "cust_pro_1"

    # 4. Renewal failure (past_due) immediately reverts to Free tier limits!
    t2 = "2026-12-24T13:00:00Z"
    past_due_payload = {
        "id": "evt_sub_past_due_2",
        "type": "customer.subscription.updated",
        "created_at": t2,
        "organization_id": "acct_test",
        "data": {
            **created_payload["data"],
            "status": "past_due",
        },
    }
    raw2, headers2 = _sign_bachs_webhook(past_due_payload)
    assert (
        client.post(
            "/api/v1/webhooks/bachs", content=raw2, headers=headers2
        ).status_code
        == 200
    )

    status_past_due = client.get("/api/v1/billing/status").json()
    assert status_past_due["has_pro_access"] is False
    assert status_past_due["tier"] == "free"
    assert status_past_due["needs_payment_update"] is True

    # Already used 2 predictions today (limit 1) -> immediately blocked with 402
    assert client.post("/api/v1/predictions", json=pred_payload).status_code == 402

    # 5. Out-of-order older event (t1 < t2) must NOT overwrite past_due back to active
    stale_payload = {
        **created_payload,
        "id": "evt_stale_older_3",
        "created_at": "2026-12-24T11:30:00Z",
    }
    raw_stale, headers_stale = _sign_bachs_webhook(stale_payload)
    assert (
        client.post(
            "/api/v1/webhooks/bachs",
            content=raw_stale,
            headers=headers_stale,
        ).status_code
        == 200
    )
    assert client.get("/api/v1/billing/status").json()["has_pro_access"] is False

    # 6. Recovery -> active + cancel_at_period_end keeps access until deleted
    t3 = "2026-12-24T14:00:00Z"
    cancel_scheduled = {
        "id": "evt_sub_cancel_sched_4",
        "type": "customer.subscription.updated",
        "created_at": t3,
        "organization_id": "acct_test",
        "data": {
            **created_payload["data"],
            "status": "active",
            "cancel_at_period_end": True,
        },
    }
    raw3, headers3 = _sign_bachs_webhook(cancel_scheduled)
    assert (
        client.post(
            "/api/v1/webhooks/bachs", content=raw3, headers=headers3
        ).status_code
        == 200
    )
    assert client.get("/api/v1/billing/status").json()["has_pro_access"] is True
    assert client.post("/api/v1/predictions", json=pred_payload).status_code == 200

    # Period ends -> customer.subscription.deleted revokes access
    t4 = "2026-12-24T15:00:00Z"
    deleted_payload = {
        "id": "evt_sub_deleted_5",
        "type": "customer.subscription.deleted",
        "created_at": t4,
        "organization_id": "acct_test",
        "data": {
            **created_payload["data"],
            "status": "canceled",
            "cancel_at_period_end": True,
            "canceled_at": t4,
        },
    }
    raw4, headers4 = _sign_bachs_webhook(deleted_payload)
    assert (
        client.post(
            "/api/v1/webhooks/bachs", content=raw4, headers=headers4
        ).status_code
        == 200
    )
    assert client.get("/api/v1/billing/status").json()["has_pro_access"] is False
    assert client.post("/api/v1/predictions", json=pred_payload).status_code == 402

    # Verify durable webhook event & checkout operation logs exist
    with Session(seeded_engine) as verify_session:
        events = verify_session.scalars(select(BachsWebhookEvent)).all()
        ops = verify_session.scalars(select(BillingCheckoutOperation)).all()
        assert len(events) == 5
        assert len(ops) == 1
        assert ops[0].status == "created"


def test_webhook_processing_error_returns_500_for_redelivery(
    seeded_engine,
    env_billing,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from football_analytics.users import billing as billing_mod

    client = _make_client(seeded_engine, fake_bachs=FakeBachsClient())

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated database outage")

    monkeypatch.setattr(billing_mod, "_apply_subscription_event", _boom)

    payload = {
        "id": "evt_fail_retry_1",
        "type": "customer.subscription.created",
        "created_at": "2026-12-24T16:00:00Z",
        "organization_id": "acct_test",
        "data": {"subscription_id": "sub_retry_1", "status": "active"},
    }
    raw, headers = _sign_bachs_webhook(payload)
    resp = client.post("/api/v1/webhooks/bachs", content=raw, headers=headers)
    assert resp.status_code == 500

    # Failed event must NOT be marked processed, leaving it eligible for redelivery
    with Session(seeded_engine) as verify_session:
        saved = verify_session.scalar(
            select(BachsWebhookEvent).where(
                BachsWebhookEvent.event_id == "evt_fail_retry_1"
            )
        )
        assert saved is None
