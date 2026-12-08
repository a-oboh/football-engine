"""HTTP client for football-data.org v4 (https://api.football-data.org/v4)."""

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

from .schemas import FootballDataMatchesResponse

DEFAULT_FOOTBALL_DATA_BASE_URL = "https://api.football-data.org/v4"
DEFAULT_MINUTE_PACE_SECONDS = 6.5


class FootballDataError(RuntimeError):
    """Raised when football-data.org returns an HTTP or network error."""


class FootballDataAccessError(FootballDataError):
    """Raised when football-data.org rejects access (e.g. 403 tier/season restriction)."""


class FootballDataRateLimitError(FootballDataError):
    """Raised when football-data.org returns HTTP 429 or minute budget is exhausted."""


@dataclass(frozen=True)
class FootballDataResponse:
    """Parsed JSON payload along with minute rate-limit headers."""

    payload: dict[str, Any]
    requests_available_minute: int | None
    request_counter_reset: int | None


TransportCallable = Callable[
    [str, Mapping[str, str]],
    tuple[int, Mapping[str, str], bytes],
]


def get_football_data_api_key() -> str:
    """Return the configured football-data.org API token from environment variables."""
    return (
        os.getenv("FOOTBALL_DATA_API_KEY", "").strip()
        or os.getenv("FOOTBALL_DATA_TOKEN", "").strip()
    )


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
        detail = _extract_error_message(body)
        if error.code == 429:
            raise FootballDataRateLimitError(
                f"football-data.org rate limit exceeded (HTTP 429): {detail}"
            ) from error
        if error.code in (401, 403):
            raise FootballDataAccessError(
                f"football-data.org access denied (HTTP {error.code}): {detail}"
            ) from error
        raise FootballDataError(
            f"football-data.org HTTP {error.code}: {detail}"
        ) from error
    except URLError as error:
        raise FootballDataError(
            f"football-data.org network error: {error.reason}"
        ) from error


class FootballDataClient:
    """Typed HTTP client for https://api.football-data.org/v4."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        transport: TransportCallable | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        resolved_key = (
            api_key.strip() if api_key is not None else get_football_data_api_key()
        )
        if not resolved_key:
            raise FootballDataError(
                "FOOTBALL_DATA_API_KEY is not configured. Set FOOTBALL_DATA_API_KEY "
                "in .env with your football-data.org API token."
            )
        self.api_key = resolved_key
        self.base_url = (
            base_url
            or os.getenv("FOOTBALL_DATA_BASE_URL", DEFAULT_FOOTBALL_DATA_BASE_URL)
        ).rstrip("/")
        self._transport = transport or _default_urllib_transport
        self._sleep = sleep_fn
        self.last_requests_available_minute: int | None = None
        self.last_request_counter_reset: int | None = None
        self.requests_made: int = 0

    def get_json(
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
    ) -> FootballDataResponse:
        clean_path = "/" + path.lstrip("/")
        if (
            self.last_requests_available_minute is not None
            and self.last_requests_available_minute <= 1
        ):
            wait_seconds = (
                float(self.last_request_counter_reset)
                if self.last_request_counter_reset is not None
                and self.last_request_counter_reset > 0
                else DEFAULT_MINUTE_PACE_SECONDS
            )
            self._sleep(min(wait_seconds, 65.0))

        query = (
            "?" + urlencode({k: v for k, v in params.items() if v is not None})
            if params
            else ""
        )
        url = f"{self.base_url}{clean_path}{query}"
        headers = {
            "X-Auth-Token": self.api_key,
            "Accept": "application/json",
        }
        status_code, resp_headers, raw_body = self._transport(url, headers)
        if status_code == 429:
            raise FootballDataRateLimitError(
                f"football-data.org rate limit exceeded (HTTP 429): "
                f"{_extract_error_message(raw_body)}"
            )
        if status_code in (401, 403):
            raise FootballDataAccessError(
                f"football-data.org access denied (HTTP {status_code}): "
                f"{_extract_error_message(raw_body)}"
            )
        if status_code >= 400:
            raise FootballDataError(
                f"football-data.org returned HTTP {status_code} for {clean_path}: "
                f"{_extract_error_message(raw_body)}"
            )

        lower_headers = {k.lower(): v for k, v in resp_headers.items()}
        available = _parse_optional_int(
            lower_headers.get("x-requests-available-minute")
        )
        reset_secs = _parse_optional_int(lower_headers.get("x-requestcounter-reset"))

        self.requests_made += 1
        if available is not None:
            self.last_requests_available_minute = available
        if reset_secs is not None:
            self.last_request_counter_reset = reset_secs

        payload = json.loads(raw_body.decode("utf-8"))
        if not isinstance(payload, dict):
            raise FootballDataError(
                f"Unexpected non-object JSON payload from {clean_path}"
            )
        return FootballDataResponse(
            payload=payload,
            requests_available_minute=available,
            request_counter_reset=reset_secs,
        )

    def fetch_competition_matches(
        self,
        *,
        competition_code: str,
        season_year: int | None = None,
    ) -> tuple[FootballDataMatchesResponse, int | None]:
        """Fetch all matches (completed + scheduled) for a competition season."""
        params: dict[str, Any] = {}
        if season_year is not None:
            params["season"] = season_year
        resp = self.get_json(
            f"/competitions/{competition_code.strip().upper()}/matches",
            params=params or None,
        )
        parsed = FootballDataMatchesResponse.model_validate(resp.payload)
        return parsed, resp.requests_available_minute


def _extract_error_message(body: bytes) -> str:
    text = body.decode("utf-8", errors="replace").strip()
    if not text:
        return "empty response"
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict) and parsed.get("message"):
            return str(parsed["message"])
    except json.JSONDecodeError:
        pass
    return text


def _parse_optional_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None
