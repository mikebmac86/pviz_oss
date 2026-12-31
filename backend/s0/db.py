# SPDX-License-Identifier: AGPL-3.0-only
# s0/db.py
"""
Engines and sessions for the S0 schema, and the startup check that replaces create_all.

The relaunch API never creates tables. The schema is created and changed only by the
migration step (`alembic -c migrations/alembic.ini upgrade head`, run before the API and
workers roll); at startup the services call `require_current_schema`, which refuses to run
against a database whose recorded revision is not the code's head revision.
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
ALEMBIC_INI = MIGRATIONS_DIR / "alembic.ini"


class SchemaNotCurrent(RuntimeError):
    """The database is not at the code's migration head."""


def make_s0_engine(url: str, **kw) -> Engine:
    return create_engine(url, future=True, **kw)


def make_s0_sessionmaker(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def head_revision() -> str:
    """The head revision of backend/migrations (one linear history)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    heads = ScriptDirectory.from_config(Config(str(ALEMBIC_INI))).get_heads()
    if len(heads) != 1:
        raise SchemaNotCurrent(f"migrations must have exactly one head, found {heads}")
    return heads[0]


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as conn:
        exists = conn.execute(text("SELECT to_regclass('public.alembic_version') IS NOT NULL")).scalar_one()
        if not exists:
            return None
        rows = conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    if len(rows) > 1:
        raise SchemaNotCurrent(f"alembic_version has {len(rows)} rows")
    return rows[0] if rows else None


def require_current_schema(engine: Engine) -> str:
    """Return the head revision, or raise SchemaNotCurrent if the database is not at it."""
    head, current = head_revision(), current_revision(engine)
    if current != head:
        raise SchemaNotCurrent(
            f"database schema revision is {current!r}, code expects {head!r}: "
            "run `alembic -c migrations/alembic.ini upgrade head` before starting")
    return head
