"""Tests for production deployment hardening, URL normalization, and data bootstrap."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from football_analytics.db.base import Base
from football_analytics.db.models import BachsWebhookEvent, Match
from football_analytics.db.session import normalize_database_url
from football_analytics.ingestion.bootstrap import bootstrap_historical_data
from football_analytics.users.auth import (
    _DEFAULT_DEV_SECRET,
    get_auth_cookie_domain,
    get_auth_cookie_samesite,
    get_auth_cookie_secure,
    is_production_env,
    validate_production_auth_settings,
)
from football_analytics.users.billing import (
    process_bachs_webhook,
    validate_production_billing_settings,
)


def test_normalize_database_url_converts_managed_postgres_schemes() -> None:
    assert (
        normalize_database_url("postgres://user:pw@host:5432/db")
        == "postgresql+psycopg://user:pw@host:5432/db"
    )
    assert (
        normalize_database_url("postgresql://user:pw@host:5432/db?sslmode=require")
        == "postgresql+psycopg://user:pw@host:5432/db?sslmode=require"
    )
    assert (
        normalize_database_url("postgresql+psycopg://user:pw@host:5432/db")
        == "postgresql+psycopg://user:pw@host:5432/db"
    )
    assert normalize_database_url("sqlite:///:memory:") == "sqlite:///:memory:"


def test_production_auth_settings_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("AUTH_COOKIE_SECURE", raising=False)
    monkeypatch.setenv("AUTH_COOKIE_SAMESITE", "lax")
    monkeypatch.setenv("AUTH_COOKIE_DOMAIN", " .example.com ")

    assert is_production_env() is True
    assert get_auth_cookie_secure() is True
    assert get_auth_cookie_samesite() == "lax"
    assert get_auth_cookie_domain() == ".example.com"

    with pytest.raises(RuntimeError, match="AUTH_SECRET_KEY"):
        validate_production_auth_settings(
            _DEFAULT_DEV_SECRET,
            cookie_secure=True,
            cookie_samesite="lax",
        )

    with pytest.raises(RuntimeError, match="AUTH_SECRET_KEY"):
        validate_production_auth_settings(
            "too-short-secret",
            cookie_secure=True,
            cookie_samesite="lax",
        )

    with pytest.raises(RuntimeError, match="AUTH_COOKIE_SAMESITE"):
        validate_production_auth_settings(
            "a" * 40,
            cookie_secure=False,
            cookie_samesite="none",
        )

    # Valid production configuration passes cleanly.
    validate_production_auth_settings(
        "a" * 40,
        cookie_secure=True,
        cookie_samesite="lax",
    )


def test_production_billing_settings_warns_on_sandbox_and_missing_secret(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("BACHS_API_KEY", "sk_sandbox_test_key")
    monkeypatch.delenv("BACHS_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("BACHS_PRO_PRODUCT_ID", raising=False)
    monkeypatch.delenv("BACHS_PRO_YEARLY_PRODUCT_ID", raising=False)
    monkeypatch.delenv("BACHS_CHECKOUT_SUCCESS_URL", raising=False)
    monkeypatch.delenv("BACHS_CHECKOUT_CANCEL_URL", raising=False)

    with caplog.at_level(logging.WARNING):
        validate_production_billing_settings()

    messages = "\n".join(record.message for record in caplog.records)
    assert "SANDBOX" in messages
    assert "BACHS_WEBHOOK_SECRET" in messages
    assert "BACHS_CHECKOUT_SUCCESS_URL" in messages


def test_process_bachs_webhook_handles_concurrent_duplicate_integrity_error() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    fake_event = SimpleNamespace(
        id="evt_concurrent_dup_1",
        type="invoice.paid",
        created_at="2026-12-30T10:00:00Z",
        organization_id="org_123",
        data={},
    )

    # Simulate another worker inserting the event row before our commit lands.
    with SessionFactory() as session:
        original_commit = session.commit
        call_count = 0

        def racing_commit() -> None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                with SessionFactory() as other_session:
                    other_session.add(
                        BachsWebhookEvent(
                            event_id="evt_concurrent_dup_1",
                            event_type="invoice.paid",
                            organization_id="org_123",
                            event_created_at=datetime(2026, 12, 30, 10, 0, tzinfo=UTC),
                            processed_at=datetime.now(UTC),
                        )
                    )
                    other_session.commit()
                raise IntegrityError(
                    "INSERT INTO bachs_webhook_events",
                    {},
                    Exception("UNIQUE"),
                )
            original_commit()

        with (
            patch(
                "football_analytics.users.billing.webhooks.construct_event",
                return_value=fake_event,
            ),
            patch.object(session, "commit", side_effect=racing_commit),
        ):
            result = process_bachs_webhook(
                session,
                raw_body=b"{}",
                headers={"x-bachs-signature-v2": "t=1,v1=ok"},
                webhook_secret="whsec_test",
            )

    assert result.status == "duplicate"
    assert result.event_id == "evt_concurrent_dup_1"


def test_bootstrap_historical_data_seeds_and_respects_only_if_empty(
    tmp_path: Path,
) -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    epl_dir = tmp_path / "epl"
    epl_dir.mkdir()
    (epl_dir / "epl_2025_26.csv").write_text(
        "Date,HomeTeam,AwayTeam,FTHG,FTAG,FTR,HTHG,HTAG,HTR\n"
        "16/08/2025,Arsenal,Chelsea,2,1,H,1,0,H\n"
        "17/08/2025,Liverpool,Everton,3,0,H,1,0,H\n",
        encoding="utf-8",
    )

    first = bootstrap_historical_data(
        data_dir=tmp_path,
        leagues=["EPL"],
        only_if_empty=True,
        session_factory=SessionFactory,
    )
    assert first.skipped_because_non_empty is False
    assert first.leagues_seeded == 1
    assert first.total_created_matches == 2
    assert first.leagues_failed == 0

    with SessionFactory() as session:
        assert session.scalar(select(func.count(Match.id))) == 2

    # Second run with only_if_empty=True exits immediately without re-ingesting.
    second = bootstrap_historical_data(
        data_dir=tmp_path,
        leagues=["EPL"],
        only_if_empty=True,
        session_factory=SessionFactory,
    )
    assert second.skipped_because_non_empty is True
    assert second.existing_db_matches == 2
    assert second.leagues_attempted == 0

    # Full re-run without only_if_empty is idempotent (0 new, 2 existing).
    third = bootstrap_historical_data(
        data_dir=tmp_path,
        leagues=["EPL"],
        only_if_empty=False,
        session_factory=SessionFactory,
    )
    assert third.skipped_because_non_empty is False
    assert third.total_created_matches == 0
    assert third.total_existing_matches == 2
