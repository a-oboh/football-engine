"""add unique username column to users table

Revision ID: c3a7e1f25b44
Revises: b2f6d0e14a33
Create Date: 2026-12-25
"""

from collections.abc import Sequence
import re

import sqlalchemy as sa
from alembic import op

revision: str = "c3a7e1f25b44"
down_revision: str | Sequence[str] | None = "b2f6d0e14a33"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _sanitize_username(email: str, user_id: int) -> str:
    local = email.split("@", 1)[0].lower()
    cleaned = re.sub(r"[^a-z0-9_-]", "", local).strip("_-")
    if len(cleaned) < 3:
        cleaned = f"user{user_id}"
    suffix = f"_{user_id}"
    max_prefix = 30 - len(suffix)
    candidate = f"{cleaned[:max_prefix].rstrip('_-')}{suffix}"
    if not re.match(r"^[a-z0-9]", candidate):
        candidate = f"u{candidate}"[:30]
    return candidate


def upgrade() -> None:
    """Add unique lowercase username column and backfill any existing users."""
    op.add_column(
        "users",
        sa.Column("username", sa.String(length=30), nullable=True),
    )

    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, email FROM users")).fetchall()
    for user_id, email in rows:
        username = _sanitize_username(str(email), int(user_id))
        conn.execute(
            sa.text("UPDATE users SET username = :username WHERE id = :id"),
            {"username": username, "id": user_id},
        )

    op.alter_column("users", "username", nullable=False)
    op.create_index("ix_users_username", "users", ["username"], unique=True)


def downgrade() -> None:
    """Drop username index and column from users."""
    op.drop_index("ix_users_username", table_name="users")
    op.drop_column("users", "username")
