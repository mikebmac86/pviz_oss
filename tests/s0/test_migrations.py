# SPDX-License-Identifier: AGPL-3.0-only
"""S0 migration baseline (AP-A10-01): clean creation, metadata parity, downgrade, re-apply,
repeatability, failure recovery, the legacy-schema refusal and the startup schema check."""
from __future__ import annotations

import json
import os
import re
import subprocess

import pytest
from sqlalchemy import create_engine, text

from conftest import alembic, database_url_env

# The migration history: 0001 (P4a baseline) -> 0002 (P4b, slice output format "both")
# -> 0003 (REMEDIATION Phase 5, slice modes) -> 0004 (the compressed bundle retired) -> 0005 (job error detail)
# -> 0006 (jobs.provider).
HEAD = "0006_job_provider"
REV3 = "0003_slice_modes_phase5"

S0_TABLES = {"users", "user_identities", "jobs", "slice_jobs", "usage_events", "usage_policy_overrides",
             "system_flags", "admission_slots", "admission_daily", "admin_audit", "idempotency_records"}


def catalog(url: str) -> dict:
    """Everything that defines the schema, from pg_catalog (tables, columns with types,
    nullability, defaults and identity, constraints, indexes, triggers, functions)."""
    eng = create_engine(url)
    try:
        with eng.connect() as c:
            q = lambda sql: [tuple(r) for r in c.execute(text(sql))]  # noqa: E731
            return {
                "tables": q("SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                            "AND tablename <> 'alembic_version' ORDER BY 1"),
                "columns": q("SELECT table_name, column_name, data_type, udt_name, is_nullable, column_default, "
                             "is_identity, identity_generation FROM information_schema.columns "
                             "WHERE table_schema = 'public' AND table_name <> 'alembic_version' "
                             "ORDER BY table_name, ordinal_position"),
                "constraints": q("SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) "
                                 "FROM pg_constraint WHERE connamespace = 'public'::regnamespace "
                                 "AND conrelid::regclass::text <> 'alembic_version' ORDER BY 1, 2"),
                "indexes": q("SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' "
                             "AND tablename <> 'alembic_version' ORDER BY 1, 2"),
                "triggers": q("SELECT tgrelid::regclass::text, tgname, pg_get_triggerdef(oid) FROM pg_trigger "
                              "WHERE NOT tgisinternal ORDER BY 1, 2"),
                "functions": q("SELECT proname, prosrc FROM pg_proc WHERE pronamespace = 'public'::regnamespace "
                               "ORDER BY 1"),
            }
    finally:
        eng.dispose()


def _scalar(url: str, sql: str):
    eng = create_engine(url)
    try:
        with eng.connect() as c:
            return c.execute(text(sql)).scalar()
    finally:
        eng.dispose()


def _exec(url: str, sql: str) -> None:
    eng = create_engine(url)
    try:
        with eng.begin() as c:
            c.execute(text(sql))
    finally:
        eng.dispose()


# ------------------------------------------------------------------------------ creation

def test_upgrade_from_empty_creates_exactly_the_s0_tables(empty_db):
    assert catalog(empty_db)["tables"] == []
    alembic("upgrade", empty_db, "head")
    assert {t for (t,) in catalog(empty_db)["tables"]} == S0_TABLES
    assert _scalar(empty_db, "SELECT version_num FROM alembic_version") == HEAD
    assert _scalar(empty_db, "SELECT count(*) FROM alembic_version") == 1


# Names that belong to the retired commercial, LLM and MCP features or to plaintext tokens.
FORBIDDEN = re.compile(r"token_bank|token_trans|^orders?$|^products?$|trial|stripe|payment|pricing|price|"
                       r"^paid_at$|llm|questions|mcp|^plan$|tokens_charged|estimated_tokens|provider_session|"
                       r"repo_size_band|analyzer_engine|slicer_engine|^verification_token$|^reset_token$|"
                       r"download_url")


def test_schema_has_no_commercial_llm_mcp_or_plaintext_token_structures(s0_url):
    cat = catalog(s0_url)
    names = [t for (t,) in cat["tables"]] + [c[1] for c in cat["columns"]]
    assert [n for n in names if FORBIDDEN.search(n)] == []
    enums = _scalar(s0_url, "SELECT count(*) FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
                            "WHERE n.nspname = 'public' AND t.typtype = 'e'")
    assert enums == 0                                       # no native enums (CHECK constraints instead)
    assert _scalar(s0_url, "SELECT count(*) FROM pg_extension WHERE extname = 'btree_gist'") == 0


def test_timestamps_are_utc_aware(s0_url):
    cols = [c for c in catalog(s0_url)["columns"] if c[3].startswith("timestamp") or c[3] == "date"]
    assert cols and all(c[3] in ("timestamptz", "date") for c in cols), [c for c in cols if c[3] != "timestamptz"]


# ------------------------------------------------------------------------------ parity

def test_alembic_check_reports_no_difference(s0_url):
    alembic("check", s0_url)        # raises AutogenerateDiffsDetected on any difference


def test_autogenerate_comparison_is_empty(engine):
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext
    from s0.models import S0Base
    with engine.connect() as c:
        mc = MigrationContext.configure(c, opts={"compare_type": True, "compare_server_default": True})
        assert compare_metadata(mc, S0Base.metadata) == []


def test_migrated_schema_equals_create_all_of_the_metadata(s0_url, empty_db):
    """Covers what autogenerate does not compare: CHECK constraints, partial-index predicates,
    triggers and their functions."""
    from s0.models import S0Base
    eng = create_engine(empty_db)
    S0Base.metadata.create_all(eng)
    eng.dispose()
    assert catalog(empty_db) == catalog(s0_url)


# ------------------------------------------------------------------------------ lifecycle

def test_downgrade_to_base_removes_everything_and_reapply_is_identical(s0_url, empty_db):
    alembic("upgrade", empty_db, "head")
    alembic("downgrade", empty_db, "base")
    cat = catalog(empty_db)
    assert cat["tables"] == [] and cat["functions"] == [] and cat["triggers"] == [] and cat["constraints"] == []
    assert _scalar(empty_db, "SELECT count(*) FROM alembic_version") == 0
    alembic("upgrade", empty_db, "head")
    assert catalog(empty_db) == catalog(s0_url)


def test_upgrade_is_repeatable_and_seeds_once(empty_db):
    alembic("upgrade", empty_db, "head")
    alembic("upgrade", empty_db, "head")            # already at head: no-op
    assert _scalar(empty_db, "SELECT count(*) FROM alembic_version") == 1
    flags = _scalar(empty_db, "SELECT json_object_agg(key, value ORDER BY key) FROM system_flags")
    assert flags == {"slicing_enabled": True, "submissions_enabled": True}


def test_failed_upgrade_leaves_no_partial_schema_and_can_be_retried(s0_url, empty_db):
    """Transactional DDL: a failure midway rolls back every table created before it."""
    _exec(empty_db, "CREATE TABLE usage_events (blocker int)")       # created late in 0001
    with pytest.raises(Exception, match="usage_events"):
        alembic("upgrade", empty_db, "head")
    assert catalog(empty_db)["tables"] == [("usage_events",)]
    assert _scalar(empty_db, "SELECT to_regclass('public.alembic_version')") is None   # rolled back too
    _exec(empty_db, "DROP TABLE usage_events")
    alembic("upgrade", empty_db, "head")
    assert catalog(empty_db) == catalog(s0_url)


def test_refuses_a_database_that_holds_the_legacy_schema(empty_db):
    _exec(empty_db, "CREATE TABLE token_bank (user_id uuid PRIMARY KEY, current_balance bigint)")
    with pytest.raises(RuntimeError, match="legacy PViz schema"):
        alembic("upgrade", empty_db, "head")
    assert catalog(empty_db)["tables"] == [("token_bank",)]


def test_startup_schema_check(empty_db):
    from s0.db import SchemaNotCurrent, head_revision, require_current_schema
    eng = create_engine(empty_db)
    try:
        with pytest.raises(SchemaNotCurrent, match="None"):
            require_current_schema(eng)
        alembic("upgrade", empty_db, "head")
        assert require_current_schema(eng) == head_revision() == HEAD
        alembic("downgrade", empty_db, "base")
        with pytest.raises(SchemaNotCurrent):
            require_current_schema(eng)
    finally:
        eng.dispose()


def test_migrate_command_upgrades_syncs_slots_and_checks(empty_db):
    env = dict(os.environ, DATABASE_URL=empty_db, PVIZ_ADMISSION_SLOTS_ANALYSIS="3", PVIZ_ADMISSION_SLOTS_SLICES="2")
    r = subprocess.run(["python", "-m", "s0.migrate", "--check"], cwd="/app", env=env, capture_output=True, text=True)
    assert r.returncode == 1 and json.loads(r.stdout.strip().splitlines()[-1])["schema"] == "not_current"
    for _ in range(2):                                     # the step is repeatable
        r = subprocess.run(["python", "-m", "s0.migrate"], cwd="/app", env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["revision"] == HEAD
    assert out["admission_slots"]["analysis"]["rows"] == 3 and out["admission_slots"]["slices"]["rows"] == 2
    assert _scalar(empty_db, "SELECT count(*) FROM admission_slots") == 5
    r = subprocess.run(["python", "-m", "s0.migrate", "--check"], cwd="/app", env=env, capture_output=True, text=True)
    assert r.returncode == 0


def test_offline_sql_generation_matches_the_online_baseline():
    """`alembic upgrade head --sql` renders the reviewed DDL without a database."""
    from alembic import command
    from alembic.config import Config
    import io
    buf = io.StringIO()
    cfg = Config("/app/migrations/alembic.ini", output_buffer=buf)
    with database_url_env("postgresql+psycopg://offline@localhost/none"):
        command.upgrade(cfg, "head", sql=True)
    sql = buf.getvalue()
    for t in S0_TABLES:
        assert f"CREATE TABLE {t}" in sql
    assert "CREATE TRIGGER trg_user_identities_immutable" in sql and "INSERT INTO system_flags" in sql


def test_0002_allows_both_output_formats_and_downgrades_safely(empty_db):
    """(Run at revision 0003: 0004 narrows the formats again.) 0002 widens slice_jobs.output_format to 'both'; its downgrade keeps such rows valid
    (they become 'compressed', the 0001 default) before restoring the 0001 constraint."""
    alembic("upgrade", empty_db, REV3)
    _exec(empty_db, "INSERT INTO users (email, email_normalized) VALUES ('a@example.com', 'a@example.com')")
    _exec(empty_db, "INSERT INTO jobs (user_id, repo_url, status, completed_at) SELECT id, "
                    "'https://github.com/o/r', 'completed', now() FROM users")
    _exec(empty_db, "INSERT INTO slice_jobs (user_id, source_job_id, mode, output_format, slices) "
                    "SELECT user_id, id, 'full', 'both', '[]' FROM jobs")
    alembic("downgrade", empty_db, "0001_relaunch_baseline")
    assert _scalar(empty_db, "SELECT output_format FROM slice_jobs") == "compressed"
    with pytest.raises(Exception, match="ck_slice_jobs_output_format_known"):
        _exec(empty_db, "UPDATE slice_jobs SET output_format = 'both'")
    alembic("upgrade", empty_db, REV3)
    _exec(empty_db, "UPDATE slice_jobs SET output_format = 'both'")


def test_0003_allows_the_added_slice_modes_and_downgrades_safely(empty_db):
    """0003 adds four slice modes; its downgrade relabels such rows 'full' before restoring the
    earlier constraint."""
    alembic("upgrade", empty_db, REV3)
    _exec(empty_db, "INSERT INTO users (email, email_normalized) VALUES ('a@example.com', 'a@example.com')")
    _exec(empty_db, "INSERT INTO jobs (user_id, repo_url, status, completed_at) SELECT id, "
                    "'https://github.com/o/r', 'completed', now() FROM users")
    for mode in ("symbol", "code-quality", "dependency-path", "external-deps"):
        _exec(empty_db, "INSERT INTO slice_jobs (user_id, source_job_id, mode, output_format, slices) "
                        f"SELECT user_id, id, '{mode}', 'compressed', '[]' FROM jobs")
    with pytest.raises(Exception, match="ck_slice_jobs_mode_known"):
        _exec(empty_db, "UPDATE slice_jobs SET mode = 'llm-report'")
    alembic("downgrade", empty_db, "0002_slice_output_format_both")
    assert _scalar(empty_db, "SELECT count(*) FROM slice_jobs WHERE mode = 'full'") == 4
    with pytest.raises(Exception, match="ck_slice_jobs_mode_known"):
        _exec(empty_db, "UPDATE slice_jobs SET mode = 'code-quality'")
    alembic("upgrade", empty_db, REV3)
    _exec(empty_db, "UPDATE slice_jobs SET mode = 'code-quality'")


def test_0004_retires_the_compressed_bundle_and_downgrades(empty_db):
    """0004 drops the compressed-bundle columns of jobs, narrows slice_jobs.output_format to 'standard' (existing
    'compressed' / 'both' rows become 'standard') and removes compressed files from stored slice manifests."""
    alembic("upgrade", empty_db, REV3)
    _exec(empty_db, "INSERT INTO users (email, email_normalized) VALUES ('a@example.com', 'a@example.com')")
    _exec(empty_db, "INSERT INTO jobs (user_id, repo_url, status, completed_at, artifact_path, artifact_size_bytes, "
                    "artifact_compressed_path, artifact_compressed_size_bytes, compression_ratio) SELECT id, "
                    "'https://github.com/o/r', 'completed', now(), 'a/b.json', 10, 'a/b.compressed.json', 4, 0.6 FROM users")
    _exec(empty_db, "INSERT INTO slice_jobs (user_id, source_job_id, mode, output_format, slices, manifest) "
                    "SELECT user_id, id, 'full', 'both', '[]', "
                    "'{\"artifacts\": [{\"format\": \"standard\", \"sliceId\": \"x\"}, "
                    "{\"format\": \"compressed\", \"sliceId\": \"x\"}]}'::jsonb FROM jobs")
    alembic("upgrade", empty_db, "head")
    assert _scalar(empty_db, "SELECT count(*) FROM information_schema.columns WHERE table_name = 'jobs' AND "
                             "column_name IN ('artifact_compressed_path', 'artifact_compressed_size_bytes', "
                             "'compression_ratio')") == 0
    assert _scalar(empty_db, "SELECT artifact_path FROM jobs") == "a/b.json"
    assert _scalar(empty_db, "SELECT output_format FROM slice_jobs") == "standard"
    assert _scalar(empty_db, "SELECT jsonb_array_length(manifest->'artifacts') FROM slice_jobs") == 1
    assert _scalar(empty_db, "SELECT manifest->'artifacts'->0->>'format' FROM slice_jobs") == "standard"
    with pytest.raises(Exception, match="ck_slice_jobs_output_format_known"):
        _exec(empty_db, "UPDATE slice_jobs SET output_format = 'compressed'")
    alembic("downgrade", empty_db, REV3)
    assert _scalar(empty_db, "SELECT count(*) FROM information_schema.columns WHERE table_name = 'jobs' AND "
                             "column_name = 'artifact_compressed_path'") == 1
    _exec(empty_db, "UPDATE slice_jobs SET output_format = 'both'")
    alembic("upgrade", empty_db, "head")


def test_0005_adds_the_job_error_detail_and_downgrades(empty_db):
    """0005 adds jobs.error_detail and jobs.result_summary (nullable JSONB). A job written before it reads back with
    neither; the downgrade drops both columns and leaves the failure itself (code and message) alone."""
    alembic("upgrade", empty_db, "0004_retire_compressed_bundle")
    _exec(empty_db, "INSERT INTO users (email, email_normalized) VALUES ('a@example.com', 'a@example.com')")
    _exec(empty_db, "INSERT INTO jobs (user_id, repo_url, status, completed_at, error_code, error_message) SELECT id, "
                    "'https://github.com/o/r', 'failed', now(), 'REPO_TOO_MANY_FILES', 'too many' FROM users")
    alembic("upgrade", empty_db, "head")
    assert _scalar(empty_db, "SELECT data_type FROM information_schema.columns WHERE table_name = 'jobs' "
                             "AND column_name = 'error_detail'") == "jsonb"
    assert _scalar(empty_db, "SELECT data_type FROM information_schema.columns WHERE table_name = 'jobs' "
                             "AND column_name = 'result_summary'") == "jsonb"
    assert _scalar(empty_db, "SELECT result_summary IS NULL FROM jobs") is True
    assert _scalar(empty_db, "SELECT error_detail IS NULL FROM jobs") is True
    _exec(empty_db, "UPDATE jobs SET error_detail = '{\"measured\": {\"kind\": \"files\", \"value\": 9, \"limit\": 7}}'")
    assert _scalar(empty_db, "SELECT error_detail->'measured'->>'value' FROM jobs") == "9"
    alembic("downgrade", empty_db, "0004_retire_compressed_bundle")
    assert _scalar(empty_db, "SELECT count(*) FROM information_schema.columns WHERE table_name = 'jobs' "
                             "AND column_name IN ('error_detail', 'result_summary')") == 0
    assert _scalar(empty_db, "SELECT error_code FROM jobs") == "REPO_TOO_MANY_FILES"
    alembic("upgrade", empty_db, "head")
    assert _scalar(empty_db, "SELECT error_detail IS NULL FROM jobs") is True


def test_0006_adds_the_job_provider_and_downgrades(empty_db):
    """0006 adds jobs.provider (existing rows 'github') and lets each provider's jobs have its own host in repo_url.
    The downgrade restores the GitHub-only check and REFUSES, changing nothing, while another provider's job exists."""
    alembic("upgrade", empty_db, "0005_job_error_detail")
    _exec(empty_db, "INSERT INTO users (email, email_normalized) VALUES ('a@example.com', 'a@example.com')")
    _exec(empty_db, "INSERT INTO jobs (user_id, repo_url) SELECT id, 'https://github.com/o/r' FROM users")
    alembic("upgrade", empty_db, "head")
    assert _scalar(empty_db, "SELECT provider FROM jobs") == "github"            # a job from before 0006
    for provider, url in [("gitlab", "https://gitlab.com/group/sub/proj"), ("bitbucket", "https://bitbucket.org/ws/repo")]:
        _exec(empty_db, f"INSERT INTO jobs (user_id, repo_url, provider) SELECT id, '{url}', '{provider}' FROM users")
    # a host that is not the provider's, an unknown provider, and an over-long URL are all refused
    for provider, url in [("gitlab", "https://github.com/o/r"), ("github", "https://gitlab.com/o/r"),
                          ("bitbucket", "https://gitlab.com/o/r"), ("other", "https://github.com/o/r"),
                          ("github", "https://github.com/" + "a" * 300)]:
        with pytest.raises(Exception):
            _exec(empty_db, f"INSERT INTO jobs (user_id, repo_url, provider) SELECT id, '{url}', '{provider}' FROM users")
    # the downgrade refuses while the new providers' jobs exist ...
    with pytest.raises(Exception):
        alembic("downgrade", empty_db, "0005_job_error_detail")
    assert _scalar(empty_db, "SELECT version_num FROM alembic_version") == HEAD
    assert _scalar(empty_db, "SELECT count(*) FROM jobs") == 3
    # ... and goes through once they are gone
    _exec(empty_db, "DELETE FROM jobs WHERE provider <> 'github'")
    alembic("downgrade", empty_db, "0005_job_error_detail")
    assert _scalar(empty_db, "SELECT count(*) FROM information_schema.columns WHERE table_name = 'jobs' "
                             "AND column_name = 'provider'") == 0
    assert _scalar(empty_db, "SELECT repo_url FROM jobs") == "https://github.com/o/r"
    with pytest.raises(Exception):
        _exec(empty_db, "INSERT INTO jobs (user_id, repo_url) SELECT id, 'https://gitlab.com/o/r' FROM users")
    alembic("upgrade", empty_db, "head")
    assert _scalar(empty_db, "SELECT provider FROM jobs") == "github"
