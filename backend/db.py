# SPDX-License-Identifier: AGPL-3.0-only
# db.py
"""
The application's database engine and sessions, on the S0 schema (s0.models).

Nothing here creates or changes tables. The schema is created and migrated only by the
explicit migration step (`python -m s0.migrate`, see s0/migrate.py); the API and the
workers call `require_schema()` at startup and refuse to run against a database that is
not at the code's migration head.
"""
from __future__ import annotations

import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from s0.db import require_current_schema

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL environment variable is required")

# Bounded connection attempts: an unreachable or silent database fails a request
# (and the readiness probe) after this many seconds instead of hanging a thread.
DB_CONNECT_TIMEOUT_SECONDS = int(os.getenv("PVIZ_DB_CONNECT_TIMEOUT_SECONDS", "10"))


def make_engine(url: str):
    return create_engine(
        url,
        echo=False,
        future=True,
        pool_pre_ping=True,
        connect_args={"connect_timeout": DB_CONNECT_TIMEOUT_SECONDS},
    )


engine = make_engine(DATABASE_URL)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def require_schema() -> str:
    """The migration head the database is at; raises s0.db.SchemaNotCurrent otherwise."""
    return require_current_schema(engine)
