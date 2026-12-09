"""add feedback_submissions table for beta waitlist and feature requests

Revision ID: a1e5c9d03f22
Revises: 9d4f2a8b7c01
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1e5c9d03f22"
down_revision: str | Sequence[str] | None = "9d4f2a8b7c01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create feedback_submissions table."""
    op.create_table(
        "feedback_submissions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("page_path", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_feedback_submissions_created_at",
        "feedback_submissions",
        ["created_at"],
    )


def downgrade() -> None:
    """Drop feedback_submissions table."""
    op.drop_index(
        "ix_feedback_submissions_created_at",
        table_name="feedback_submissions",
    )
    op.drop_table("feedback_submissions")
