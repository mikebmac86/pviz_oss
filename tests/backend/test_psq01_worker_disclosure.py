# SPDX-License-Identifier: AGPL-3.0-only
"""PRE-STAGING-QUAL-01: a complete analysis whose TS/JS files were partly read with syntax recovery completes as
SYNTAX_RECOVERED (the files named in the message), not as a silent complete result and never as partial."""
from __future__ import annotations

import pytest

from test_p3_worker_paths import _slot_free, _submit, _usage, local_clone  # noqa: F401

pytestmark = pytest.mark.current


def _force(monkeypatch, completeness):
    import workers.analysis_task as at
    real = at.validate_artifact

    def wrapped(**kw):
        r = real(**kw)
        r.details["completeness"] = completeness
        return r
    monkeypatch.setattr(at, "validate_artifact", wrapped)


def test_syntax_recovery_is_a_disclosed_complete_result(client, db, verified_user, local_clone, monkeypatch):
    import uuid
    from s0.models import Job
    from workers.analysis_task import run_full_analysis_job
    _force(monkeypatch, {"verdict": "complete", "analysis_health": "complete", "problems": [],
                         "notes": ["typescript/javascript: 2 of 40 files read with syntax recovery"]})
    jid = _submit(client, verified_user)
    run_full_analysis_job(jid, 0)
    db.expire_all()
    job = db.get(Job, uuid.UUID(jid))
    assert (job.status, job.error_code) == ("completed", "SYNTAX_RECOVERED")
    assert "2 of 40 files read with syntax recovery" in job.error_message and job.artifact_path
    assert _usage(db, job_id=jid).state == "consumed" and _slot_free(db, "analysis", jid)


def test_partial_takes_precedence_over_a_syntax_note(client, db, verified_user, local_clone, monkeypatch):
    import uuid
    from s0.models import Job
    from workers.analysis_task import run_full_analysis_job
    _force(monkeypatch, {"verdict": "partial", "analysis_health": "degraded",
                         "problems": ["typescript: 3 of 40 files analyzed partially"],
                         "notes": ["typescript/javascript: 2 of 40 files read with syntax recovery"]})
    jid = _submit(client, verified_user)
    run_full_analysis_job(jid, 0)
    db.expire_all()
    job = db.get(Job, uuid.UUID(jid))
    assert (job.status, job.error_code) == ("completed", "ANALYSIS_PARTIAL")
