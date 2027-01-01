"""FastAPI dependency providers for DB sessions, API runtime, auth, and admin guards."""

from __future__ import annotations

from collections.abc import Generator
from typing import Annotated

from fastapi import Cookie, Depends, Header, Request
from sqlalchemy.orm import Session

from football_analytics.api.runtime import ApiRuntime
from football_analytics.db.session import SessionLocal
from football_analytics.users import AUTH_COOKIE_NAME


def get_db_session() -> Generator[Session]:
    """Yield a transactional SQLAlchemy session per request."""
    with SessionLocal() as session:
        yield session


def get_runtime(request: Request) -> ApiRuntime:
    """Return the ApiRuntime container attached to the FastAPI application."""
    return request.app.state.runtime  # type: ignore[no-any-return]


DbSessionDep = Annotated[Session, Depends(get_db_session)]
RuntimeDep = Annotated[ApiRuntime, Depends(get_runtime)]
SessionCookieDep = Annotated[str | None, Cookie(alias=AUTH_COOKIE_NAME)]


def require_admin_access(
    runtime: RuntimeDep,
    x_admin_key: Annotated[str | None, Header(alias="X-Admin-Key")] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    """Dependency enforcing admin API key (or local internal dev mode)."""
    runtime.require_admin_access(
        x_admin_key=x_admin_key,
        authorization=authorization,
    )


AdminAccessDep = Annotated[None, Depends(require_admin_access)]


def get_viewer_tier(
    x_viewer_tier: str | None = Header(default=None),
) -> str:
    """Resolve the caller's subscription tier (defaults to 'free')."""
    if x_viewer_tier and x_viewer_tier.lower() in ("free", "pro", "admin"):
        return x_viewer_tier.lower()
    return "free"
