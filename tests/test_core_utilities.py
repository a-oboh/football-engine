"""Tests for standardized core utilities and HTTP request-ID middleware."""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from football_analytics.api.main import create_app
from football_analytics.core.cache import BoundedLRUCache, TTLCache
from football_analytics.core.config import (
    env_bool,
    env_csv,
    env_float,
    env_int,
    env_str,
)
from football_analytics.core.errors import error_detail, http_error
from football_analytics.core.logging import (
    JsonLogFormatter,
    RequestContextFilter,
    TextLogFormatter,
    configure_logging,
    current_request_id,
    get_logger,
)
from football_analytics.core.time import as_utc, parse_iso_datetime, utc_now


def test_env_config_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_STR", "  hello  ")
    monkeypatch.setenv("TEST_BOOL_TRUE", "YES")
    monkeypatch.setenv("TEST_BOOL_FALSE", "off")
    monkeypatch.setenv("TEST_INT", "42")
    monkeypatch.setenv("TEST_INT_BAD", "abc")
    monkeypatch.setenv("TEST_FLOAT", "3.5")
    monkeypatch.setenv("TEST_CSV", " a , b , , c ")

    assert env_str("TEST_STR") == "hello"
    assert env_str("TEST_MISSING", "fallback") == "fallback"
    assert env_bool("TEST_BOOL_TRUE", default=False) is True
    assert env_bool("TEST_BOOL_FALSE", default=True) is False
    assert env_int("TEST_INT", 1, minimum=10, maximum=100) == 42
    assert env_int("TEST_INT", 1, maximum=20) == 20
    assert env_int("TEST_INT_BAD", 7) == 7
    assert env_float("TEST_FLOAT", 1.0, minimum=2.0) == 3.5
    assert env_csv("TEST_CSV") == ["a", "b", "c"]


def test_bounded_lru_and_ttl_caches() -> None:
    lru: BoundedLRUCache[str, int] = BoundedLRUCache(max_size=2)
    lru.set("a", 1)
    lru.set("b", 2)
    assert lru.get("a") == 1  # refreshes "a" as MRU
    lru.set("c", 3)  # evicts "b"
    assert lru.get("b") is None
    assert lru.get("a") == 1
    assert lru.get("c") == 3
    assert len(lru) == 2

    ttl: TTLCache[str, str | None] = TTLCache(ttl_seconds=10.0)
    ttl.set("k", None, now=100.0)
    assert ttl.get("k", now=105.0) == (True, None)
    assert ttl.get("k", now=111.0) == (False, None)


def test_time_and_error_utilities() -> None:
    now = utc_now()
    assert now.tzinfo is not None

    parsed = parse_iso_datetime("2026-12-30T10:15:00Z")
    assert parsed is not None
    assert parsed.utcoffset().total_seconds() == 0  # type: ignore[union-attr]
    assert as_utc(parsed.replace(tzinfo=None)) == parsed
    assert parse_iso_datetime("not-a-date") is None

    assert error_detail("BAD_INPUT", "Invalid", field="x") == {
        "code": "BAD_INPUT",
        "message": "Invalid",
        "field": "x",
    }
    exc = http_error(400, "Oops", code="E_OOPS")
    assert exc.status_code == 400
    assert exc.detail == {"code": "E_OOPS", "message": "Oops"}


def test_structured_logging_formatters_and_request_id() -> None:
    token = current_request_id.set("req-test-42")
    try:
        record = logging.LogRecord(
            name="football_analytics.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Processed %s",
            args=("event",),
            exc_info=None,
        )
        record.status_code = 200
        assert RequestContextFilter().filter(record) is True

        json_line = JsonLogFormatter().format(record)
        decoded = json.loads(json_line)
        assert decoded["request_id"] == "req-test-42"
        assert decoded["message"] == "Processed event"
        assert decoded["status_code"] == 200

        text_line = TextLogFormatter().format(record)
        assert "[req=req-test-42]" in text_line
        assert "status_code=200" in text_line
    finally:
        current_request_id.reset(token)

    configure_logging(level="INFO", log_format="text", force=True)
    assert get_logger("football_analytics.test").name == "football_analytics.test"


def test_request_id_middleware_echoes_and_generates_header() -> None:
    app = create_app(enable_background_scheduler=False)
    client = TestClient(app)

    res_auto = client.get("/api/v1/models")
    assert res_auto.status_code == 200
    assert res_auto.headers.get("X-Request-ID")

    res_custom = client.get("/api/v1/models", headers={"X-Request-ID": "trace-abc-99"})
    assert res_custom.status_code == 200
    assert res_custom.headers.get("X-Request-ID") == "trace-abc-99"

    res_billing = client.get("/api/v1/billing/plans")
    assert res_billing.status_code == 200
    assert res_billing.headers.get("Cache-Control") == "private, no-store"
    assert "Cookie" in res_billing.headers.get("Vary", "")
