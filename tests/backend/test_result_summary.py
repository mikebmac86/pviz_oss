# SPDX-License-Identifier: AGPL-3.0-only
"""The summary kept on a finished job (services/result_summary.py, jobs.result_summary, `summary` of GET /jobs/{id}): a few
numbers of what the analysis found, so the job page can say so without opening a bundle of many megabytes."""
from __future__ import annotations

import uuid

import pytest

from helpers import make_job
from test_p3_worker_paths import _submit, local_clone  # noqa: F401

pytestmark = pytest.mark.current


def _bundle(production=None, combined=None, cycles=None):
    scope = {}
    if production is not None:
        scope["production"] = production
    if combined is not None:
        scope["combined"] = combined
    b = {"call_graph": {"metrics": {"by_scope": scope}}, "summary": {}}
    if cycles is not None:
        b["summary"]["cycles"] = cycles
    return b


PROD = {"sites": 1427, "RESOLVED_INTERNAL": 350, "AMBIGUOUS": 225, "UNRESOLVED": 150, "EXTERNAL": 668, "DYNAMIC": 34, "MACRO": 0}
CYC = {"scc_conceptual": {"scc_count": 2, "largest_scc_size": 20, "cycle_nodes": 22}}


# --------------------------------------------------------------------------------------------- the summary
def test_the_percentage_is_of_the_calls_that_could_reach_the_repository():
    from services.result_summary import summarize_bundle
    s = summarize_bundle(_bundle(production=PROD, cycles=CYC))
    assert s["calls"] == {"scope": "production", "sites": 1427, "resolved": 350, "external": 668, "ambiguous": 225,
                          "unresolved": 150, "dynamic": 34, "macro": 0, "in_repo_pct": 48}   # 350 / (350 + 225 + 150)
    assert s["cycles"] == {"groups": 2, "largest": 20}


def test_production_code_is_the_scope_and_all_code_is_the_fallback():
    from services.result_summary import summarize_bundle
    combined = {"sites": 4015, "RESOLVED_INTERNAL": 1490, "AMBIGUOUS": 491, "UNRESOLVED": 362, "EXTERNAL": 1599}
    assert summarize_bundle(_bundle(production={"sites": 0}, combined=combined))["calls"]["scope"] == "combined"
    assert summarize_bundle(_bundle(production=PROD, combined=combined))["calls"]["scope"] == "production"


def test_no_calls_means_no_percentage_not_a_division_by_zero():
    from services.result_summary import summarize_bundle
    only_libraries = {"sites": 10, "EXTERNAL": 10}
    assert summarize_bundle(_bundle(production=only_libraries))["calls"]["in_repo_pct"] is None


def test_a_missing_or_odd_section_is_left_out_and_nothing_raises():
    from services.result_summary import summarize_bundle
    assert summarize_bundle(_bundle(cycles=CYC)) == {"cycles": {"groups": 2, "largest": 20}}
    assert summarize_bundle(_bundle(production=PROD)).keys() == {"calls"}
    for bad in (None, {}, [], "x", 5, {"call_graph": None, "summary": None}, {"summary": {"cycles": "no"}},
                {"call_graph": {"metrics": {"by_scope": {"production": {"sites": "many"}}}}}):
        assert summarize_bundle(bad) is None


def test_flat_cycle_fields_are_read_too():
    from services.result_summary import summarize_bundle
    assert summarize_bundle(_bundle(cycles={"scc_count": 1, "largest_scc_size": 7}))["cycles"] == {"groups": 1, "largest": 7}


# --------------------------------------------------------------------------------------------- the API
def _get(client, user, jid):
    r = client.get(f"/jobs/{jid}", headers=user.headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_completed_job_returns_its_summary(client, db, verified_user):
    summary = {"cycles": {"groups": 2, "largest": 20},
               "calls": {"scope": "production", "sites": 1427, "resolved": 350, "external": 668, "ambiguous": 225,
                         "unresolved": 150, "dynamic": 34, "macro": 0, "in_repo_pct": 48}}
    job = make_job(db, verified_user.id, status="completed", artifact_path="a/b.json", result_summary=summary)
    body = _get(client, verified_user, str(job.id))
    assert body["summary"] == summary
    assert body["failure"] is None


def test_a_job_without_a_summary_has_none_and_a_bad_row_never_breaks_it(client, db, verified_user):
    old = make_job(db, verified_user.id, status="completed", artifact_path="a/b.json")
    assert _get(client, verified_user, str(old.id))["summary"] is None
    bad = make_job(db, verified_user.id, status="completed", artifact_path="a/c.json",
                   result_summary={"calls": {"scope": "weird", "sites": "x"}})
    assert _get(client, verified_user, str(bad.id))["summary"] is None
    junk = make_job(db, verified_user.id, status="completed", artifact_path="a/d.json", result_summary={"cycles": [1]})
    assert _get(client, verified_user, str(junk.id))["summary"] is None


def test_only_a_completed_job_shows_one(client, db, verified_user):
    failed = make_job(db, verified_user.id, status="failed", error_code="CLONE_FAILED", error_message="x",
                      result_summary={"cycles": {"groups": 1, "largest": 2}})
    assert _get(client, verified_user, str(failed.id))["summary"] is None


# --------------------------------------------------------------------------------------------- the worker
def test_the_worker_stores_the_summary_of_the_bundle_it_published(client, db, verified_user, local_clone, replayed_engine,
                                                                   monkeypatch):
    import workers.analysis_task as at
    from s0.models import Job
    seen = []
    real = at.summarize_bundle

    def spy(bundle):
        out = real(bundle)
        seen.append((bundle, out))
        return out
    monkeypatch.setattr(at, "summarize_bundle", spy)
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    db.expire_all()
    job = db.get(Job, uuid.UUID(jid))
    assert job.status == "completed"
    assert len(seen) == 1
    bundle, out = seen[0]
    assert out is not None and job.result_summary == out
    calls = out["calls"]
    assert calls["sites"] == sum(calls[k] for k in ("resolved", "external", "ambiguous", "unresolved", "dynamic", "macro"))
    body = _get(client, verified_user, jid)
    assert body["summary"]["calls"]["sites"] == calls["sites"]
    assert body["summary"]["cycles"]["groups"] >= 0


def test_a_summary_that_cannot_be_made_does_not_fail_the_job(client, db, verified_user, local_clone, replayed_engine,
                                                              monkeypatch):
    import workers.analysis_task as at
    from s0.models import Job
    monkeypatch.setattr(at, "summarize_bundle", lambda b: None)
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    db.expire_all()
    job = db.get(Job, uuid.UUID(jid))
    assert job.status == "completed" and job.result_summary is None
