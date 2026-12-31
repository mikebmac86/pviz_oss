# SPDX-License-Identifier: AGPL-3.0-only
"""What a failed job means for the user (services/job_outcomes.py, jobs.error_detail, the `failure` object of GET /jobs/{id}).

The API says, in one table, whose side each failure is on, whether submitting again could help and what to do next, and
for a size failure it returns the numbers the worker measured. The table has to cover every code a job can end with, so a
new code cannot ship without a meaning (test_every_code_a_job_can_end_with_has_a_meaning)."""
from __future__ import annotations

import inspect
import re
import uuid

import pytest

from helpers import make_job
from test_p3_worker_paths import _slot_free, _submit, local_clone  # noqa: F401
from test_p9_language_limits import _cap_env_for, fixture_scope  # noqa: F401

pytestmark = pytest.mark.current


# --------------------------------------------------------------------------------------------- the table
def _codes_in(*modules) -> set[str]:
    """Every error code a module can end a job (or requeue it) with: Outcome("status", "usage", "CODE", ...),
    error_code="CODE" and code="CODE"."""
    found: set[str] = set()
    for m in modules:
        src = inspect.getsource(m)
        found |= set(re.findall(r'Outcome\(\s*"[a-z_]+",\s*"[a-z_]+",\s*"([A-Z][A-Z_]+)"', src))
        found |= set(re.findall(r'\berror_code\s*=\s*"([A-Z][A-Z_]+)"', src))
        found |= set(re.findall(r'\bcode\s*=\s*"([A-Z][A-Z_]+)"', src))
        found |= set(re.findall(r'\bjob\.error_code\s*=\s*"([A-Z][A-Z_]+)"', src))
    return found


def test_every_code_a_job_can_end_with_has_a_meaning():
    import api.jobs
    import services.job_lifecycle
    import services.reconciler
    import workers.analysis_task
    from services.job_outcomes import OUTCOMES

    codes = _codes_in(workers.analysis_task, services.reconciler, services.job_lifecycle, api.jobs)
    # slice outputs have their own codes (not analysis jobs); a completed job's notes are not failures
    codes -= {"ARTIFACT_EXPIRED", "SLICE_OUTPUT_EXPIRED", "VALIDATION_WARNING", "ANALYSIS_PARTIAL", "SYNTAX_RECOVERED"}
    assert codes, "the scan found no codes: the patterns need updating"
    assert {"REPO_TOO_MANY_SLOC", "CLONE_FAILED", "WORKER_LOST", "CANCELED"} <= codes
    assert codes - set(OUTCOMES) == set(), f"codes with no meaning in services.job_outcomes.OUTCOMES: {sorted(codes - set(OUTCOMES))}"


def test_the_table_only_uses_known_categories_and_steps():
    from services.job_outcomes import CATEGORIES, NEXT_STEPS, OUTCOMES
    for code, (category, retryable, step) in OUTCOMES.items():
        assert category in CATEGORIES and step in NEXT_STEPS and isinstance(retryable, bool), code
    # a failure the user's own repository causes is never offered as "try again"
    for code, (category, retryable, step) in OUTCOMES.items():
        if category in ("limits", "repository"):
            assert not retryable and step != "try_again", code
        if category == "service":
            assert retryable, code


def test_describe_a_known_a_stored_and_an_unknown_code():
    from services.job_outcomes import describe, size_detail
    assert describe(None) is None
    assert describe("CLONE_FAILED") == {"category": "service", "retryable": True, "next_step": "try_again", "measured": None}
    d = describe("REPO_TOO_MANY_FILES", size_detail("files", 8000, 7000, "files"))
    assert d["category"] == "limits" and d["next_step"] == "see_limits"
    assert d["measured"] == {"kind": "files", "value": 8000, "limit": 7000, "unit": "files"}
    odd = describe("A_NEW_CODE_NOBODY_ADDED")           # not presumed to be the user's doing, not presumed retryable
    assert odd["category"] == "service" and odd["retryable"] is False and odd["next_step"] == "send_feedback"


@pytest.mark.parametrize("bad", [None, {}, {"measured": None}, {"measured": {"kind": "sloc"}},
                                 {"measured": {"kind": "weird", "value": 1, "limit": 2}},
                                 {"measured": {"kind": "files", "value": "many", "limit": 2}}, "text", 5])
def test_a_malformed_stored_detail_never_breaks_the_job(bad):
    from services.job_outcomes import describe
    assert describe("REPO_TOO_MANY_FILES", bad)["measured"] is None


# --------------------------------------------------------------------------------------------- the API
def _get(client, user, jid):
    r = client.get(f"/jobs/{jid}", headers=user.headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_failed_job_returns_what_it_means_and_the_numbers(client, db, verified_user):
    from services.job_outcomes import size_detail
    detail = size_detail("sloc", 592_310, 480_000, "lines", language_mix={"javascript": 61.0, "python": 24.0}, rule="mixed")
    job = make_job(db, verified_user.id, status="failed", error_code="REPO_TOO_MANY_SLOC",
                   error_message="over the limit", error_detail=detail)
    body = _get(client, verified_user, str(job.id))
    assert (body["error_code"], body["error_message"]) == ("REPO_TOO_MANY_SLOC", "over the limit")   # unchanged
    assert body["failure"] == {"category": "limits", "retryable": False, "next_step": "see_limits",
                               "measured": {"kind": "sloc", "value": 592_310, "limit": 480_000, "unit": "lines",
                                            "language_mix": {"javascript": 61.0, "python": 24.0}, "rule": "mixed"}}


def test_a_failure_recorded_before_this_change_still_reads(client, db, verified_user):
    job = make_job(db, verified_user.id, status="failed", error_code="REPO_TOO_MANY_FILES", error_message="too many")
    body = _get(client, verified_user, str(job.id))
    assert body["failure"]["category"] == "limits" and body["failure"]["measured"] is None


def test_a_service_failure_is_retryable_and_a_canceled_job_says_so(client, db, verified_user):
    lost = make_job(db, verified_user.id, status="failed", error_code="WORKER_LOST", error_message="stopped")
    assert _get(client, verified_user, str(lost.id))["failure"] == {
        "category": "service", "retryable": True, "next_step": "try_again", "measured": None}
    canceled = make_job(db, verified_user.id, status="canceled", error_code="CANCELED", error_message="by the user")
    assert _get(client, verified_user, str(canceled.id))["failure"]["category"] == "canceled"


def test_jobs_that_did_not_fail_have_no_failure(client, db, verified_user):
    done = make_job(db, verified_user.id, status="completed", artifact_path="a/b.json")
    noted = make_job(db, verified_user.id, status="completed", artifact_path="a/c.json", error_code="ANALYSIS_PARTIAL",
                     error_message="Completed with reduced coverage")
    queued = make_job(db, verified_user.id, status="queued")
    for j in (done, noted, queued):
        assert _get(client, verified_user, str(j.id))["failure"] is None, j.status


def test_the_list_carries_it_too(client, db, verified_user):
    make_job(db, verified_user.id, status="failed", error_code="CLONE_FAILED", error_message="x")
    rows = client.get("/jobs", headers=verified_user.headers).json()
    rows = rows if isinstance(rows, list) else rows.get("items", rows.get("jobs", []))
    assert any((r.get("failure") or {}).get("category") == "service" for r in rows)


# --------------------------------------------------------------------------------------------- the worker
def _run(client, db, user):
    from s0.models import Job
    from workers.analysis_task import run_full_analysis_job
    jid = _submit(client, user)
    run_full_analysis_job(jid, 0)
    db.expire_all()
    return jid, db.get(Job, uuid.UUID(jid))


def test_the_worker_stores_the_lines_of_code_and_the_limit_that_applied(client, db, verified_user, local_clone,
                                                                         replayed_engine, fixture_scope, monkeypatch):
    _cap_env_for(fixture_scope, monkeypatch, -1)
    jid, job = _run(client, db, verified_user)
    assert (job.status, job.error_code) == ("failed", "REPO_TOO_MANY_SLOC")
    m = job.error_detail["measured"]
    assert (m["kind"], m["value"], m["limit"], m["unit"]) == ("sloc", fixture_scope.sloc, fixture_scope.sloc - 1, "lines")
    assert m["language_mix"] and abs(sum(m["language_mix"].values()) - 100) < 1.0
    assert m["rule"]
    body = _get(client, verified_user, jid)
    assert body["failure"]["measured"]["value"] == fixture_scope.sloc
    assert body["failure"]["next_step"] == "see_limits"
    assert _slot_free(db, "analysis", jid)


def test_the_worker_stores_the_file_count_and_the_limit(client, db, verified_user, local_clone, replayed_engine,
                                                         fixture_scope):
    from s0.models import UsagePolicyOverride
    db.add(UsagePolicyOverride(user_id=uuid.UUID(verified_user.id), max_files=1))
    db.commit()
    jid, job = _run(client, db, verified_user)
    assert (job.status, job.error_code) == ("failed", "REPO_TOO_MANY_FILES")
    assert job.error_detail["measured"] == {"kind": "files", "value": fixture_scope.files, "limit": 1, "unit": "files"}
    assert _get(client, verified_user, jid)["failure"]["measured"]["limit"] == 1


def test_the_worker_stores_the_checkout_size_and_the_limit(client, db, verified_user, local_clone, replayed_engine):
    from s0.models import UsagePolicyOverride
    db.add(UsagePolicyOverride(user_id=uuid.UUID(verified_user.id), max_repo_bytes=1))
    db.commit()
    jid, job = _run(client, db, verified_user)
    assert (job.status, job.error_code) == ("failed", "REPO_TOO_LARGE_BYTES")
    m = job.error_detail["measured"]
    assert (m["kind"], m["limit"], m["unit"]) == ("bytes", 1, "bytes") and m["value"] > 1


def test_a_job_that_completes_has_no_detail(client, db, verified_user, local_clone, replayed_engine):
    jid, job = _run(client, db, verified_user)
    assert job.status == "completed" and job.error_detail is None
    assert _get(client, verified_user, jid)["failure"] is None
