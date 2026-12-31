# SPDX-License-Identifier: AGPL-3.0-only
"""P9 (PVIZ-RELAUNCH-013) Gate G: the language-dependent repository size limit (Policy E).

services.usage_policy.sloc_limit_for decides the SLOC limit of one repository from its measured
composition (services.analysis_scope on the worker's own clone, never anything the client sends).
Off unless PVIZ_QUOTA_LANGUAGE_CAPS=1; every cap, both share thresholds and the fallback are
environment settings (no rebuild), read at each decision; an admin's per-user max_sloc replaces
the language caps for that account. The worker enforces it at its existing size check
(REPO_TOO_MANY_SLOC, usage `rejected`, slot released, no analysis); GET /usage reports it."""
from __future__ import annotations

import shutil
import tempfile
import uuid
from pathlib import Path

import pytest

from test_p3_worker_paths import _slot_free, _submit, _usage, local_clone  # noqa: F401

pytestmark = pytest.mark.current

FIXTURE = Path("/tests/engine/fixtures/polyglot-mini")


def _policy(**kw):
    from services.usage_policy import default_policy
    from dataclasses import replace
    return replace(default_policy({}), **kw)


def _caps(enabled=True, **env):
    from services.usage_policy import language_caps
    base = {"PVIZ_QUOTA_LANGUAGE_CAPS": "1" if enabled else "0", **env}
    return language_caps(base, fallback_max_sloc=150_000)


def _limit(mix, policy=None, **env):
    from services.usage_policy import sloc_limit_for
    return sloc_limit_for(mix, policy or _policy(), _caps(**env))


# ------------------------------------------------------------------------------ the rule

def test_off_by_default_one_limit_for_every_language():
    from services.usage_policy import language_caps, sloc_limit_for
    caps = language_caps({}, fallback_max_sloc=150_000)
    assert not caps.enabled
    r = sloc_limit_for({"go": 400_000}, _policy(), caps)
    assert (r.limit, r.rule) == (150_000, "universal")


@pytest.mark.parametrize("lang,cap", [("python", 250_000), ("typescript/javascript", 500_000), ("java", 150_000),
                                      ("kotlin", 250_000), ("go", 500_000), ("rust", 500_000), ("ruby", 150_000)])
def test_single_language_gets_its_policy_e_cap(lang, cap):
    r = _limit({lang: 100_000})
    assert (r.limit, r.rule) == (cap, "predominant")


def test_predominant_threshold_70_percent():
    at = _limit({"go": 70_000, "python": 30_000})             # 70 % Go: Go's cap, then the mix budget
    below = _limit({"go": 69_000, "python": 31_000})          # 69 %: mixed -> the lower (Python) cap
    assert at.rule == "predominant" and below.rule == "mixed"
    assert below.limit == 250_000
    assert at.limit == 384_615                                 # 1 / (0.7 / 500k + 0.3 / 250k): the mix budget


def test_material_threshold_10_percent():
    ten = _limit({"go": 60_000, "rust": 30_000, "ruby": 10_000})      # Ruby exactly 10 %: material
    nine = _limit({"go": 61_000, "rust": 30_000, "ruby": 9_000})      # 9 %: not material
    assert ten.rule == nine.rule == "mixed"
    assert ten.limit <= 150_000                                        # Ruby's cap
    assert nine.limit > 150_000                                        # Go / Rust caps, reduced by the mix


def test_a_low_cap_secondary_language_reduces_a_high_cap_repository():
    """72 % Go / 28 % Ruby: Policy E alone would give Go's 500k to 360k Go + 140k Ruby. The mix budget
    (sum of sloc_l / cap_l <= 1) gives about 302k, so a 500k Go/Ruby repository is refused."""
    r = _limit({"go": 360_000, "ruby": 140_000})
    assert r.rule == "predominant" and 300_000 <= r.limit <= 305_000
    assert "reduced" in r.detail


def test_the_mix_budget_never_raises_the_policy_e_value():
    r = _limit({"python": 75_000, "typescript/javascript": 25_000})    # 75 % Python
    assert r.limit == 250_000                                           # not the 286k the budget alone gives


def test_unknown_language_and_empty_scope_use_the_fallback():
    assert _limit({"elixir": 100_000}).limit == 150_000
    r = _limit({})
    assert (r.limit, r.rule) == (150_000, "fallback")


def test_admin_override_replaces_language_caps():
    p = _policy(max_sloc=40_000, overridden=("max_sloc",))
    r = _limit({"go": 100_000}, policy=p)
    assert (r.limit, r.rule) == (40_000, "override")


def test_every_setting_is_an_environment_value():
    r = _limit({"go": 100_000}, PVIZ_QUOTA_MAX_SLOC_GO="200000")
    assert r.limit == 200_000
    r = _limit({"typescript/javascript": 100_000}, PVIZ_QUOTA_MAX_SLOC_JS_TS="300000")
    assert r.limit == 300_000
    r = _limit({"go": 65_000, "python": 35_000}, PVIZ_QUOTA_PREDOMINANT_SHARE_PCT="60")
    assert r.rule == "predominant"
    r = _limit({"go": 85_000, "ruby": 15_000}, PVIZ_QUOTA_MATERIAL_SHARE_PCT="20", PVIZ_QUOTA_PREDOMINANT_SHARE_PCT="90")
    assert r.rule == "mixed" and r.limit > 150_000                    # Ruby 15 % is no longer material


def test_a_negative_setting_is_refused():
    from services.usage_policy import language_caps
    with pytest.raises(ValueError):
        language_caps({"PVIZ_QUOTA_LANGUAGE_CAPS": "1", "PVIZ_QUOTA_MAX_SLOC_GO": "-1"}, fallback_max_sloc=150_000)


# --------------------------------------------------------------------------- GET /usage

def test_usage_reports_language_limits_only_when_enabled(client, verified_user, monkeypatch):
    monkeypatch.delenv("PVIZ_QUOTA_LANGUAGE_CAPS", raising=False)
    off = client.get("/usage", headers=verified_user.headers).json()
    assert off["language_limits"]["enabled"] is False and off["language_limits"]["by_language"] == {}
    assert off["limits"]["max_sloc"] == 150_000
    monkeypatch.setenv("PVIZ_QUOTA_LANGUAGE_CAPS", "1")
    monkeypatch.setenv("PVIZ_QUOTA_MAX_SLOC_GO", "450000")
    on = client.get("/usage", headers=verified_user.headers).json()["language_limits"]
    assert on["enabled"] is True and on["by_language"]["go"] == 450_000
    assert on["by_language"]["typescript/javascript"] == 500_000 and on["fallback_max_sloc"] == 150_000
    assert (on["predominant_share_pct"], on["material_share_pct"]) == (70, 10)
    monkeypatch.delenv("PVIZ_QUOTA_MAX_SLOC_GO")                      # restored: back to the default
    assert client.get("/usage", headers=verified_user.headers).json()["language_limits"]["by_language"]["go"] == 500_000


def test_usage_shows_the_override_not_the_language_caps(client, db, verified_user, monkeypatch):
    from s0.models import UsagePolicyOverride
    monkeypatch.setenv("PVIZ_QUOTA_LANGUAGE_CAPS", "1")
    db.add(UsagePolicyOverride(user_id=uuid.UUID(verified_user.id), max_sloc=80_000))
    db.commit()
    u = client.get("/usage", headers=verified_user.headers).json()
    assert u["limits"]["max_sloc"] == 80_000 and u["language_limits"]["enabled"] is False
    assert u["overridden"] == ["max_sloc"]


# ------------------------------------------------------------------- worker enforcement

@pytest.fixture
def fixture_scope():
    """The polyglot fixture's measured composition (the same measurement the worker makes)."""
    from workers.analysis_task import _analysis_scope
    d = Path(tempfile.mkdtemp(prefix="pviz-scope-"))
    shutil.copytree(FIXTURE, d, dirs_exist_ok=True)
    scope = _analysis_scope(str(d))
    shutil.rmtree(d)
    return scope


def _run(client, db, user):
    from s0.models import Job
    from workers.analysis_task import run_full_analysis_job
    jid = _submit(client, user)
    run_full_analysis_job(jid, 0)
    db.expire_all()
    return jid, db.get(Job, uuid.UUID(jid))


def _cap_env_for(scope, monkeypatch, delta):
    """Set every language cap and the fallback to (the fixture's SLOC + delta): below, at or above."""
    from services.usage_policy import LANGUAGE_CAP_DEFAULTS, LANGUAGE_CAP_ENV_KEY
    monkeypatch.setenv("PVIZ_QUOTA_LANGUAGE_CAPS", "1")
    for lang in LANGUAGE_CAP_DEFAULTS:
        monkeypatch.setenv(f"PVIZ_QUOTA_MAX_SLOC_{LANGUAGE_CAP_ENV_KEY.get(lang, lang).upper()}", str(scope.sloc + delta))
    monkeypatch.setenv("PVIZ_QUOTA_MAX_SLOC", str(scope.sloc + delta))


@pytest.mark.parametrize("delta,admitted", [(-1, False), (0, True), (1, True)])
def test_worker_enforces_the_language_limit_below_at_and_above_the_boundary(client, db, verified_user, local_clone,
                                                                           replayed_engine, fixture_scope, monkeypatch,
                                                                           delta, admitted):
    _cap_env_for(fixture_scope, monkeypatch, delta)
    jid, job = _run(client, db, verified_user)
    if admitted:
        assert job.status == "completed", (job.error_code, job.error_message)
    else:
        assert (job.status, job.error_code) == ("failed", "REPO_TOO_MANY_SLOC")
        assert f"{fixture_scope.sloc:,} lines of code in scope" in job.error_message
        assert "limit for this language mix is" in job.error_message and job.artifact_path is None
        assert _usage(db, job_id=jid).state == "rejected"
    assert _slot_free(db, "analysis", jid)


def test_a_cap_change_applies_to_jobs_that_start_after_it(client, db, verified_user, local_clone, replayed_engine,
                                                          fixture_scope, monkeypatch):
    """The worker decides when the job starts (after its clone), with the settings it has then:
    a job submitted under one setting and run under a lower one is refused, and restoring the
    setting restores the behaviour."""
    from workers.analysis_task import run_full_analysis_job
    from s0.models import Job
    _cap_env_for(fixture_scope, monkeypatch, 0)
    jid = _submit(client, verified_user)
    _cap_env_for(fixture_scope, monkeypatch, -1)                      # lowered while the job is queued
    run_full_analysis_job(jid, 0)
    db.expire_all()
    assert db.get(Job, uuid.UUID(jid)).error_code == "REPO_TOO_MANY_SLOC"
    _cap_env_for(fixture_scope, monkeypatch, 0)                       # restored
    jid2, job2 = _run(client, db, verified_user)
    assert job2.status == "completed", job2.error_message


def test_override_admits_what_the_language_cap_refuses(client, db, verified_user, local_clone, replayed_engine,
                                                       fixture_scope, monkeypatch):
    from s0.models import UsagePolicyOverride
    _cap_env_for(fixture_scope, monkeypatch, -1)
    db.add(UsagePolicyOverride(user_id=uuid.UUID(verified_user.id), max_sloc=fixture_scope.sloc))
    db.commit()
    jid, job = _run(client, db, verified_user)
    assert job.status == "completed", job.error_message


def test_the_limit_does_not_relax_memory_or_time_limits(monkeypatch):
    """Language caps only change which repositories are admitted; the analyzer's hard limits
    (worker deadline, bundle size) are the same objects whatever the caps say."""
    import workers.analysis_task as at
    before = (at.MAX_BUNDLE_BYTES, at._analyzer_deadline.__code__.co_code)
    monkeypatch.setenv("PVIZ_QUOTA_LANGUAGE_CAPS", "1")
    monkeypatch.setenv("PVIZ_QUOTA_MAX_SLOC_GO", "5000000")
    assert (at.MAX_BUNDLE_BYTES, at._analyzer_deadline.__code__.co_code) == before
