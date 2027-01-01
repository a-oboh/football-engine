"""Beta feedback and waitlist routes (/api/v1/feedback)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from football_analytics.api.dependencies import AdminAccessDep, DbSessionDep, RuntimeDep
from football_analytics.api.schemas import (
    ErrorResponse,
    FeedbackItemSchema,
    FeedbackRequest,
    FeedbackResponse,
)
from football_analytics.db.repository import FootballRepository

router = APIRouter(prefix="/api/v1", tags=["Feedback"])


@router.post(
    "/feedback",
    response_model=FeedbackResponse,
    summary="Submit a beta league request, feature idea, or waitlist signup",
    response_description="Confirmation that the feedback was persisted.",
    responses={
        429: {
            "model": ErrorResponse,
            "description": "Per-IP feedback submission rate limit exceeded.",
        }
    },
)
def submit_feedback(
    request: FeedbackRequest,
    session: DbSessionDep,
    runtime: RuntimeDep,
) -> FeedbackResponse:
    """Persist a public beta user's league request, model/feature idea,
    bug report, or waitlist email (rate-limited per IP).
    """
    runtime.enforce_rate_limit(runtime.feedback_limiter, "feedback")
    record = FootballRepository(session).create_feedback_submission(
        category=request.category,
        email=request.email,
        message=request.message,
        page_path=request.page_path,
    )
    session.commit()
    return FeedbackResponse(
        id=record.id,
        status="received",
        message="Thanks! Your request has been saved for the beta roadmap.",
    )


@router.get(
    "/feedback",
    response_model=list[FeedbackItemSchema],
    summary="List submitted beta feedback and waitlist requests (admin only)",
    response_description="Most recent feedback and waitlist submissions.",
)
def list_feedback(
    session: DbSessionDep,
    _admin: AdminAccessDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[FeedbackItemSchema]:
    """Inspect beta league requests, feature ideas, and waitlist emails
    (admin-only endpoint).
    """
    rows = FootballRepository(session).list_feedback_submissions(limit=limit)
    return [
        FeedbackItemSchema(
            id=row.id,
            category=row.category,
            email=row.email,
            message=row.message,
            page_path=row.page_path,
            created_at=row.created_at,
        )
        for row in rows
    ]
