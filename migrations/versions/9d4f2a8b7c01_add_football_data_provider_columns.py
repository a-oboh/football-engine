"""add football-data.org provider columns

Revision ID: 9d4f2a8b7c01
Revises: 8c3e12f9a1b2
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9d4f2a8b7c01"
down_revision: str | Sequence[str] | None = "8c3e12f9a1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add football-data.org external ID columns and allow nullable api_football_fixture_id."""
    op.add_column(
        "competitions",
        sa.Column("football_data_code", sa.String(length=20), nullable=True),
    )
    op.create_unique_constraint(
        "uq_competitions_football_data_code",
        "competitions",
        ["football_data_code"],
    )

    op.add_column(
        "teams",
        sa.Column("football_data_id", sa.Integer(), nullable=True),
    )
    op.create_unique_constraint(
        "uq_teams_football_data_id",
        "teams",
        ["football_data_id"],
    )

    op.add_column(
        "matches",
        sa.Column("football_data_match_id", sa.Integer(), nullable=True),
    )
    op.create_unique_constraint(
        "uq_matches_football_data_match_id",
        "matches",
        ["football_data_match_id"],
    )

    op.alter_column(
        "scheduled_fixtures",
        "api_football_fixture_id",
        existing_type=sa.Integer(),
        nullable=True,
    )
    op.add_column(
        "scheduled_fixtures",
        sa.Column("football_data_match_id", sa.Integer(), nullable=True),
    )
    op.create_unique_constraint(
        "uq_scheduled_fixtures_football_data_match_id",
        "scheduled_fixtures",
        ["football_data_match_id"],
    )


def downgrade() -> None:
    """Remove football-data.org provider columns."""
    op.drop_constraint(
        "uq_scheduled_fixtures_football_data_match_id",
        "scheduled_fixtures",
        type_="unique",
    )
    op.drop_column("scheduled_fixtures", "football_data_match_id")
    op.alter_column(
        "scheduled_fixtures",
        "api_football_fixture_id",
        existing_type=sa.Integer(),
        nullable=False,
    )

    op.drop_constraint(
        "uq_matches_football_data_match_id",
        "matches",
        type_="unique",
    )
    op.drop_column("matches", "football_data_match_id")

    op.drop_constraint(
        "uq_teams_football_data_id",
        "teams",
        type_="unique",
    )
    op.drop_column("teams", "football_data_id")

    op.drop_constraint(
        "uq_competitions_football_data_code",
        "competitions",
        type_="unique",
    )
    op.drop_column("competitions", "football_data_code")
