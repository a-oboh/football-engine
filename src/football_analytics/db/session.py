from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import sessionmaker

from football_analytics.core.config import env_int

load_dotenv()


def normalize_database_url(url: str) -> str:
    """Normalize managed Postgres URLs (`postgres://`, `postgresql://`) for psycopg3."""
    cleaned = url.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


def create_db_engine(database_url: str) -> Engine:
    """Build a SQLAlchemy engine with production-safe pooling for PostgreSQL."""
    normalized = normalize_database_url(database_url)
    kwargs: dict[str, Any] = {"pool_pre_ping": True}
    if normalized.startswith("postgresql"):
        kwargs["pool_size"] = env_int("DB_POOL_SIZE", 5, minimum=1)
        kwargs["max_overflow"] = env_int("DB_MAX_OVERFLOW", 10, minimum=0)
        kwargs["pool_recycle"] = env_int("DB_POOL_RECYCLE_SECONDS", 300, minimum=1)
    return create_engine(normalized, **kwargs)


DATABASE_URL = normalize_database_url(os.environ["DATABASE_URL"])

engine = create_db_engine(DATABASE_URL)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)
