# SPDX-License-Identifier: AGPL-3.0-only
"""Negative architecture tests: the removed commercial, LLM and MCP features, the legacy schema
and analyzer selection must not come back (PVIZ-RELAUNCH-007 Gate B and F)."""
from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.current

APP = Path("/app")
REPO_TESTS = Path("/tests")

REMOVED_MODULES = [
    "ai_wrapper", "api.billing", "api.stripe_webhooks", "api.tokens", "api.estimate", "api.llm_questions",
    "api.internal_llm_report", "bank_ops", "models", "session_check", "services.tokens", "services.trial",
    "services.products", "services.catalog_seed", "services.estimate", "services.auth", "services.repo_bands",
    "services.job_reconciler", "services.retry_policy", "services.user_rate_limit", "schemas.billing",
    "schemas.tokens", "schemas.estimate", "schemas.llm_questions",
]
FORBIDDEN_IMPORTS = {"stripe", "google", "genai", "openai", "anthropic", "ai_wrapper", "bank_ops", "models"}
FORBIDDEN_NAMES = re.compile(r"\b(TokenBank|TokenTransaction|TrialEntitlement|TrialLedger|PlanEnum|pricing_choice|"
                             r"tokens_charged|estimated_tokens|llm_report|questions_json|mcp_token|"
                             r"MCP_TOKEN_ROUTES|PVIZ_ANALYZER_ENGINE|PVIZ_SLICER_ENGINE|Base\.metadata\.create_all)\b")


def _app_sources():
    for p in APP.rglob("*.py"):
        rel = p.relative_to(APP)
        if rel.parts[0] in ("pviz_engine",) or "__pycache__" in rel.parts:
            continue
        yield rel, p


@pytest.mark.parametrize("module", REMOVED_MODULES)
def test_removed_module_is_absent(module):
    assert importlib.util.find_spec(module) is None


@pytest.mark.parametrize("package", ["stripe", "google.genai", "google.generativeai"])
def test_payment_and_llm_sdks_are_not_installed(package):
    try:
        found = importlib.util.find_spec(package) is not None
    except ModuleNotFoundError:
        found = False
    assert not found


def test_no_application_module_imports_a_removed_feature():
    offenders = []
    for rel, p in _app_sources():
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module.split(".")[0]]
            offenders += [f"{rel}: {n}" for n in names if n in FORBIDDEN_IMPORTS]
    assert offenders == []


def test_no_application_code_names_retired_structures():
    offenders = [f"{rel}:{i}" for rel, p in _app_sources() if rel.parts[0] not in ("migrations",)
                 for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
                 if FORBIDDEN_NAMES.search(line) and not line.lstrip().startswith("#")
                 and "removed" not in line.lower() and "retired" not in line.lower()]
    assert offenders == []


def test_the_application_uses_only_the_s0_metadata():
    from s0.models import S0Base
    import db
    assert set(S0Base.metadata.tables) == {"users", "user_identities", "jobs", "slice_jobs", "usage_events",
                                           "usage_policy_overrides", "system_flags", "admission_slots",
                                           "admission_daily", "admin_audit", "idempotency_records"}
    assert not hasattr(db, "init_db") and not (APP / "alembic").exists() and not (APP / "alembic.ini").exists()


def test_startup_never_creates_tables_and_refuses_an_unmigrated_database(tmp_path):
    """The API's startup only checks the schema: against an empty database it fails clearly and
    creates nothing (no legacy commercial tables silently recreated)."""
    from sqlalchemy import create_engine, inspect, text
    admin = create_engine(os.environ["DATABASE_URL"], isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text("DROP DATABASE IF EXISTS s2_empty WITH (FORCE)"))
        c.execute(text("CREATE DATABASE s2_empty"))
    url = os.environ["DATABASE_URL"].rsplit("/", 1)[0] + "/s2_empty"
    code = ("from fastapi.testclient import TestClient\nimport main\n"
            "try:\n    TestClient(main.app).__enter__()\n    print('STARTED')\n"
            "except Exception as e:\n    print('REFUSED', type(e).__name__, e)\n")
    r = subprocess.run([sys.executable, "-c", code], cwd="/app", env={**os.environ, "DATABASE_URL": url},
                       capture_output=True, text=True, timeout=120)
    try:
        assert "REFUSED RuntimeError Database schema not ready" in r.stdout, r.stdout + r.stderr
        assert inspect(create_engine(url)).get_table_names() == []
    finally:
        with admin.connect() as c:
            c.execute(text("DROP DATABASE IF EXISTS s2_empty WITH (FORCE)"))


def test_application_starts_without_payment_llm_or_mcp_settings():
    """The suite's own environment carries none of them; prove it and import the workers too."""
    for var in ("STRIPE_API_KEY", "PVIZ_STRIPE_WEBHOOK_SECRET", "GEMINI_API_KEY", "PVIZ_INTERNAL_API_KEY",
                "PVIZ_MCP_TOKEN_EXPIRE_DAYS", "PVIZ_SIGNUP_BONUS_TOKENS", "PVIZ_ANALYZER_ENGINE", "PVIZ_SLICER_ENGINE"):
        assert var not in os.environ
    code = "import main, worker_analysis, worker_slice, services.reconciler, workers.analysis_task, workers.slice_task"
    r = subprocess.run([sys.executable, "-c", code], cwd="/app", capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr


def test_rq_payloads_carry_no_credentials():
    import inspect
    import jobs_queue
    assert "github_token" not in inspect.getsource(jobs_queue)


def test_settings_have_no_retired_configuration():
    from settings import Settings
    fields = set(Settings.model_fields)
    assert not {f for f in fields if re.search(r"stripe|mcp|llm|signup_bonus|internal_api|gemini", f)}



@pytest.mark.parametrize("entry", ["worker_analysis.py", "worker_slice.py"])
def test_worker_preflight_refuses_before_needing_the_database(entry):
    """A preflight refusal (exit 78, explicit message) comes before anything that needs
    DATABASE_URL or Valkey: found by the start-up fault suites on the P4b image."""
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    env["PVIZ_ANALYZER_ENGINE" if entry == "worker_analysis.py" else "PVIZ_SLICER_ENGINE"] = "legacy"
    r = subprocess.run([sys.executable, entry], cwd="/app", env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 78, r.stdout[-500:] + r.stderr[-1500:]
    assert "DATABASE_URL" not in r.stderr
