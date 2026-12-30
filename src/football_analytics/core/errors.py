"""Standardized HTTP error payload builders."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException


def error_detail(code: str, message: str, **extra: Any) -> dict[str, Any]:
    """Build a consistent machine-readable error payload for structured API errors."""
    payload: dict[str, Any] = {"code": code, "message": message}
    payload.update(extra)
    return payload


def http_error(
    status_code: int,
    message: str,
    *,
    code: str | None = None,
    headers: dict[str, str] | None = None,
    **extra: Any,
) -> HTTPException:
    """Create an HTTPException with either a plain message or structured error dict."""
    detail: Any = (
        error_detail(code, message, **extra)
        if code is not None or extra
        else message
    )
    return HTTPException(status_code=status_code, detail=detail, headers=headers)
