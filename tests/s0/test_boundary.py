# SPDX-License-Identifier: AGPL-3.0-only
"""The S0 integration boundary, checked statically. P4a: the S0 package imports nothing of the
application. P4b/S2: the application runs on S0 only (no legacy model layer remains)."""
from __future__ import annotations

import ast
from pathlib import Path

APP = Path("/app")
S0_DIRS = (APP / "s0", APP / "migrations")
# The S0 package stays free of the application layers above it.
LEGACY_TOP_LEVEL = {"models", "db", "deps", "security", "settings", "main", "api", "services", "workers", "schemas",
                    "bank_ops", "jobs_queue", "ai_wrapper", "worker_analysis", "worker_slice", "pviz_engine"}


# Leaf modules (standard library only, no application import) the S0 package may use: the trace component records
# swallowed exceptions the same way in every layer (docs/DEBUGGING.md).
ALLOWED_LEAVES = {"services.trace"}


def _imports(path: Path) -> set[str]:
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[0] for a in node.names if a.name not in ALLOWED_LEAVES}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0 and node.module not in ALLOWED_LEAVES:
            out.add(node.module.split(".")[0])
    return out


def _py(root: Path):
    return [p for p in root.rglob("*.py") if "pviz_engine" not in p.parts]


def test_the_s0_package_imports_nothing_of_the_legacy_application():
    offenders = {str(p.relative_to(APP)): sorted(_imports(p) & LEGACY_TOP_LEVEL)
                 for d in S0_DIRS for p in _py(d) if _imports(p) & LEGACY_TOP_LEVEL}
    assert offenders == {}


def test_the_application_has_no_other_model_layer():
    """P4b/S2 switched the application to S0: there is no legacy models module, no legacy
    Alembic tree, and every application module that uses a model imports it from s0.models."""
    files = [p for p in _py(APP) if not any(p.is_relative_to(d) for d in S0_DIRS)]
    assert len(files) > 50                       # the scan really covers the application
    assert not (APP / "models.py").exists() and not (APP / "alembic").exists()
    assert [str(p.relative_to(APP)) for p in files if "models" in _imports(p)] == []
    users = [p for p in files if "s0" in _imports(p)]
    assert {"db.py", "security.py", "api/auth.py", "api/jobs.py", "workers/analysis_task.py"} <= \
        {str(p.relative_to(APP)) for p in users}


def test_s0_is_the_only_metadata():
    from s0.models import S0Base
    assert set(S0Base.metadata.tables) == {"users", "user_identities", "jobs", "slice_jobs", "usage_events",
                                           "usage_policy_overrides", "system_flags", "admission_slots",
                                           "admission_daily", "admin_audit", "idempotency_records"}


def test_password_hashing_is_the_s0_scheme():
    import security
    from s0.passwords import hash_password, verify_password
    assert security.hash_password is hash_password and security.verify_password is verify_password
    assert verify_password("pw", hash_password("pw")) and not verify_password("pw", None)
