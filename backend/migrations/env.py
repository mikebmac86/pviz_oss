# SPDX-License-Identifier: AGPL-3.0-only
"""Alembic environment for the S0 relaunch schema (s0.models.S0Base.metadata).

Refuses to run against a database that holds the legacy PViz schema: the S0 baseline is
created in a new, empty database (AP-A10-02), never layered onto the old one.
"""
from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, inspect, pool

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from s0.models import S0Base  # noqa: E402

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = S0Base.metadata

# Tables only the legacy commercial schema has.
LEGACY_ONLY_TABLES = frozenset({"token_bank", "token_transactions", "products", "orders",
                                "trial_entitlements", "trial_ledger"})


def _url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL is required for S0 migrations")
    return url


def refuse_legacy_schema(connection) -> None:
    legacy = sorted(set(inspect(connection).get_table_names()) & LEGACY_ONLY_TABLES)
    if legacy:
        raise RuntimeError(
            f"refusing to migrate: the database holds the legacy PViz schema ({', '.join(legacy)}). "
            "The S0 baseline is applied to a new, empty database (AP-A10-02).")


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True,
                      dialect_opts={"paramstyle": "named"}, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        # In its own transaction: Alembic must begin (and commit) the migration transaction
        # itself; one left open by the inspection would make it a nested, never-committed run.
        with connection.begin():
            refuse_legacy_schema(connection)
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
