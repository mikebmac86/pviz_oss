# SPDX-License-Identifier: AGPL-3.0-only
# s0/migrate.py
"""
The S0 migration step: the deployment prerequisite that replaces create_all.

    DATABASE_URL=... python -m s0.migrate            # upgrade to head, then sync admission slots
    DATABASE_URL=... python -m s0.migrate --check    # exit 1 unless the database is at head

Run it as a one-off container before the API and workers start; they then check the
revision at startup (s0.db.require_current_schema). Not wired into deploy/ in P4a: the
production database still holds the legacy schema (AP-A10-02, P7).
"""
from __future__ import annotations

import json
import os
import sys

from alembic import command
from alembic.config import Config

from s0.admission import configured_slot_counts, sync_admission_slots
from s0.db import ALEMBIC_INI, SchemaNotCurrent, make_s0_engine, make_s0_sessionmaker, require_current_schema


def main(argv: list[str]) -> int:
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is required", file=sys.stderr)
        return 2
    engine = make_s0_engine(url)
    try:
        if "--check" in argv:
            try:
                print(json.dumps({"schema": "current", "revision": require_current_schema(engine)}))
                return 0
            except SchemaNotCurrent as e:
                print(json.dumps({"schema": "not_current", "error": str(e)}))
                return 1
        counts = configured_slot_counts()
        command.upgrade(Config(str(ALEMBIC_INI)), "head")
        revision = require_current_schema(engine)
        with make_s0_sessionmaker(engine)() as session, session.begin():
            slots = sync_admission_slots(session, counts)
        print(json.dumps({"schema": "current", "revision": revision, "admission_slots": slots}))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
