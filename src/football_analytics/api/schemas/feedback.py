"""Beta feedback and waitlist schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class FeedbackRequest(BaseModel):
    """Public beta feedback, league request, feature idea, or waitlist signup."""

    category: Literal[
        "league_request",
        "feature_request",
        "beta_waitlist",
        "bug_report",
    ] = Field(
        default="league_request",
        description="Category of the user request.",
        examples=["league_request"],
    )
    email: str | None = Field(
        default=None,
        max_length=255,
        description="Optional email address for beta updates or follow-up.",
        examples=["alex@example.com"],
    )
    message: str = Field(
        ...,
        min_length=3,
        max_length=1000,
        description="League request, model/feature idea, or feedback message.",
        examples=["Please add Eredivisie and Liga Portugal!"],
    )
    page_path: str | None = Field(
        default=None,
        max_length=200,
        description="Optional page path where the request was submitted.",
        examples=["/predict"],
    )


class FeedbackResponse(BaseModel):
    """Confirmation returned after saving a beta feedback/waitlist submission."""

    id: int = Field(..., examples=[1])
    status: Literal["received"] = Field(default="received")
    message: str = Field(
        default="Thanks! Your request has been saved.",
        examples=["Thanks! Your request has been saved."],
    )


class FeedbackItemSchema(BaseModel):
    """Admin view of a stored feedback or waitlist submission."""

    id: int
    category: str
    email: str | None = None
    message: str
    page_path: str | None = None
    created_at: datetime
