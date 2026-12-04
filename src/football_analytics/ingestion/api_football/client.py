"""HTTP client for API-Football v3 (https://v3.football.api-sports.io)."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .schemas import (
    ApiFootballAccountStatus,
    ApiFootballEnvelope,
    ApiFootballFixtureItem,
    ApiFootballOddsItem,
    ApiFootballTeamStatisticsItem,
)

DEFAULT_API_FOOTBALL_BASE_URL = "https://v3.football.api-sports.io"
DEFAULT_MIN_REMAINING_QUOTA = 5
DEFAULT_FREE_TIER_PACE_SECONDS = 6.5


class ApiFootballError(RuntimeError):
    """Raised when api-football.com returns an HTTP or envelope error."""


class ApiFootballQuotaError(ApiFootballError):
    """Raised when daily quota or per-minute rate limit protection stops a call."""


@dataclass(frozen=True)
class ApiFootballResponse:
    """Parsed envelope along with rate-limit quota headers."""

    envelope: ApiFootballEnvelope
    requests_remaining: int | None
    requests_limit: int | None
    minute_remaining: int | None = None
    minute_limit: int | None = None


TransportCallable = Callable[
    [str, Mapping[str, str]],
    tuple[int, Mapping[str, str], bytes],
]


def _default_urllib_transport(
    url: str,
    headers: Mapping[str, str],
) -> tuple[int, Mapping[str, str], bytes]:
    request = Request(url, headers=dict(headers), method="GET")
    try:
        with urlopen(request, timeout=30) as response:
            status_code = int(response.status)
            resp_headers = {k.lower(): v for k, v in response.headers.items()}
            body = response.read()
            return status_code, resp_headers, body
    except HTTPError as error:
        body = error.read() if error.fp is not None else b""
        raise ApiFootballError(
            f"API-Football HTTP {error.code}: {body.decode('utf-8', errors='replace')}"
        ) from error
    except URLError as error:
        raise ApiFootballError(f"API-Football network error: {error.reason}") from error


class ApiFootballClient:
    """Typed client for v3.football.api-sports.io with free-tier quota guards."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        transport: TransportCallable | None = None,
        min_remaining_quota: int = DEFAULT_MIN_REMAINING_QUOTA,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        resolved_key = (
            api_key
            if api_key is not None
            else os.getenv("API_FOOTBALL_KEY", "").strip()
        )
        if not resolved_key:
            raise ApiFootballError(
                "API_FOOTBALL_KEY is not configured. Set API_FOOTBALL_KEY in .env "
                "with your api-football.com key."
            )
        self.api_key = resolved_key
        self.base_url = (
            base_url
            or os.getenv("API_FOOTBALL_BASE_URL", DEFAULT_API_FOOTBALL_BASE_URL)
        ).rstrip("/")
        self._transport = transport or _default_urllib_transport
        self.min_remaining_quota = max(0, min_remaining_quota)
        self._sleep = sleep_fn
        self.last_requests_remaining: int | None = None
        self.last_requests_limit: int | None = None
        self.last_minute_remaining: int | None = None
        self.last_minute_limit: int | None = None
        self.requests_made: int = 0

    def get_envelope(
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        consumes_quota: bool = True,
    ) -> ApiFootballResponse:
        clean_path = "/" + path.lstrip("/")
        if consumes_quota:
            if (
                self.last_requests_remaining is not None
                and self.last_requests_remaining <= self.min_remaining_quota
            ):
                raise ApiFootballQuotaError(
                    f"Stopped before calling {clean_path}: only "
                    f"{self.last_requests_remaining} daily API-Football requests "
                    f"remaining (safety reserve: {self.min_remaining_quota})."
                )
            if (
                self.last_minute_remaining is not None
                and self.last_minute_remaining <= 1
            ):
                self._sleep(DEFAULT_FREE_TIER_PACE_SECONDS)

        query = (
            "?" + urlencode({k: v for k, v in params.items() if v is not None})
            if params
            else ""
        )
        url = f"{self.base_url}{clean_path}{query}"
        headers = {
            "x-apisports-key": self.api_key,
            "Accept": "application/json",
        }
        status_code, resp_headers, raw_body = self._transport(url, headers)
        if status_code >= 400:
            raise ApiFootballError(
                f"API-Football returned HTTP {status_code} for {clean_path}"
            )

        lower_headers = {k.lower(): v for k, v in resp_headers.items()}
        remaining = _parse_optional_int(
            lower_headers.get("x-ratelimit-requests-remaining")
        )
        limit = _parse_optional_int(lower_headers.get("x-ratelimit-requests-limit"))
        minute_remaining = _parse_optional_int(
            lower_headers.get("x-ratelimit-remaining")
        )
        minute_limit = _parse_optional_int(lower_headers.get("x-ratelimit-limit"))

        if consumes_quota:
            self.requests_made += 1
            if remaining is not None:
                self.last_requests_remaining = remaining
            if limit is not None:
                self.last_requests_limit = limit
            if minute_remaining is not None:
                self.last_minute_remaining = minute_remaining
            if minute_limit is not None:
                self.last_minute_limit = minute_limit

        payload = json.loads(raw_body.decode("utf-8"))
        envelope = ApiFootballEnvelope.model_validate(payload)
        if envelope.errors:
            if isinstance(envelope.errors, dict) and envelope.errors:
                error_keys = {k.lower() for k in envelope.errors}
                if error_keys & {"requests", "ratelimit"}:
                    raise ApiFootballQuotaError(
                        f"API-Football quota/rate-limit error: {envelope.errors}"
                    )
                raise ApiFootballError(
                    f"API-Football error response: {envelope.errors}"
                )
            if isinstance(envelope.errors, list) and len(envelope.errors) > 0:
                raise ApiFootballError(
                    f"API-Football error response: {envelope.errors}"
                )

        return ApiFootballResponse(
            envelope=envelope,
            requests_remaining=remaining,
            requests_limit=limit,
            minute_remaining=minute_remaining,
            minute_limit=minute_limit,
        )

    def fetch_status(self) -> ApiFootballAccountStatus:
        """Query `GET /status` (0 quota cost) to inspect plan and daily usage."""
        resp = self.get_envelope("/status", consumes_quota=False)
        body = resp.envelope.response
        if not isinstance(body, dict):
            raise ApiFootballError("Unexpected /status payload from API-Football")
        subscription = body.get("subscription") or {}
        requests_info = body.get("requests") or {}
        status = ApiFootballAccountStatus(
            plan=str(subscription.get("plan") or "Unknown"),
            active=bool(subscription.get("active", True)),
            end=(
                str(subscription["end"])
                if subscription.get("end") is not None
                else None
            ),
            requests_current=int(requests_info.get("current") or 0),
            requests_limit_day=int(requests_info.get("limit_day") or 100),
        )
        self.last_requests_remaining = status.requests_remaining
        self.last_requests_limit = status.requests_limit_day
        return status

    def fetch_fixtures(
        self,
        *,
        league_id: int,
        season_year: int,
    ) -> tuple[list[ApiFootballFixtureItem], int | None]:
        resp = self.get_envelope(
            "/fixtures",
            {"league": league_id, "season": season_year},
        )
        rows = resp.envelope.response if isinstance(resp.envelope.response, list) else []
        items = [ApiFootballFixtureItem.model_validate(row) for row in rows]
        return items, resp.requests_remaining

    def fetch_fixture_statistics(
        self,
        *,
        fixture_id: int,
    ) -> tuple[list[ApiFootballTeamStatisticsItem], int | None]:
        resp = self.get_envelope(
            "/fixtures/statistics",
            {"fixture": fixture_id},
        )
        rows = resp.envelope.response if isinstance(resp.envelope.response, list) else []
        items = [ApiFootballTeamStatisticsItem.model_validate(row) for row in rows]
        return items, resp.requests_remaining

    def fetch_odds(
        self,
        *,
        league_id: int | None = None,
        season_year: int | None = None,
        fixture_id: int | None = None,
        max_pages: int = 2,
    ) -> tuple[list[ApiFootballOddsItem], int | None]:
        all_items: list[ApiFootballOddsItem] = []
        remaining: int | None = self.last_requests_remaining
        page = 1
        page_cap = max(1, max_pages)

        while page <= page_cap:
            params: dict[str, Any] = {
                "league": league_id,
                "season": season_year,
                "fixture": fixture_id,
            }
            if page > 1:
                params["page"] = page
            resp = self.get_envelope("/odds", params)
            remaining = resp.requests_remaining
            rows = (
                resp.envelope.response
                if isinstance(resp.envelope.response, list)
                else []
            )
            all_items.extend(ApiFootballOddsItem.model_validate(row) for row in rows)
            total_pages = max(1, resp.envelope.paging.total)
            if page >= total_pages:
                break
            if (
                remaining is not None
                and remaining <= self.min_remaining_quota
            ):
                break
            page += 1

        return all_items, remaining


def _parse_optional_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None
