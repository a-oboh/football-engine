"""HTTP middleware for correlation request IDs, client IP tracking, and access logs."""

from __future__ import annotations

import secrets
import time

from fastapi import Request
from starlette.responses import Response

from football_analytics.api.security import current_client_ip, extract_client_ip
from football_analytics.core.logging import current_request_id, get_logger

logger = get_logger("football_analytics.api.http")

_MAX_REQUEST_ID_LENGTH = 64
_NO_STORE_PREFIXES = ("/api/v1/auth", "/api/v1/billing")


def _resolve_request_id(request: Request) -> str:
    incoming = request.headers.get("x-request-id", "").strip()
    if incoming and len(incoming) <= _MAX_REQUEST_ID_LENGTH:
        return incoming
    return secrets.token_hex(8)


async def request_context_and_logging_middleware(
    request: Request,
    call_next,
) -> Response:
    """Attach request ID & client IP contextvars, log timing, and echo X-Request-ID."""
    request_id = _resolve_request_id(request)
    client_ip = extract_client_ip(request)

    req_token = current_request_id.set(request_id)
    ip_token = current_client_ip.set(client_ip)
    started = time.perf_counter()

    try:
        response: Response = await call_next(request)
    except Exception:
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        logger.exception(
            "Unhandled API error: %s %s (%.2fms)",
            request.method,
            request.url.path,
            duration_ms,
            extra={
                "method": request.method,
                "path": request.url.path,
                "client_ip": client_ip,
                "duration_ms": duration_ms,
            },
        )
        raise
    else:
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        response.headers["X-Request-ID"] = request_id
        if request.url.path.startswith(_NO_STORE_PREFIXES):
            response.headers.setdefault("Cache-Control", "private, no-store")
            existing_vary = response.headers.get("Vary", "")
            vary_tokens = [t.strip() for t in existing_vary.split(",") if t.strip()]
            if "Cookie" not in vary_tokens:
                vary_tokens.append("Cookie")
                response.headers["Vary"] = ", ".join(vary_tokens)
        log_fn = (
            logger.debug
            if request.url.path == "/api/v1/health" and response.status_code < 400
            else logger.info
        )
        log_fn(
            "%s %s -> %s (%.2fms)",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            extra={
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "client_ip": client_ip,
                "duration_ms": duration_ms,
            },
        )
        return response
    finally:
        current_client_ip.reset(ip_token)
        current_request_id.reset(req_token)
