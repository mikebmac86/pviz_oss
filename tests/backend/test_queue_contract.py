# SPDX-License-Identifier: AGPL-3.0-only
"""Worker dispatch contract: jobs_queue (queues, RQ ids, idempotency, timeouts). S2: the RQ
arguments carry ids only — never a credential (AP-A02-07)."""
from __future__ import annotations

import uuid

import pytest

from helpers import rq_fetch, rq_queue_ids

pytestmark = pytest.mark.current


def test_queue_names_and_task_paths():
    import jobs_queue
    assert jobs_queue.analysis_queue.name == "analysis"
    assert jobs_queue.slice_queue.name == "slices"
    assert jobs_queue.ANALYSIS_TASK == "workers.analysis_task.run_full_analysis_job"
    assert jobs_queue.SLICE_TASK == "workers.slice_task.run_slice_job"
    assert jobs_queue.ANALYSIS_JOB_TIMEOUT == 1800
    assert jobs_queue.LIVE_RQ_STATES == {"created", "queued", "started", "deferred", "scheduled"}


def test_rq_job_ids_are_deterministic():
    import jobs_queue
    assert jobs_queue.analysis_rq_job_id("abc") == "pviz-analysis-abc-0"
    assert jobs_queue.analysis_rq_job_id("abc", 2) == "pviz-analysis-abc-2"
    assert jobs_queue.slice_rq_job_id("s1") == "pviz-slice-s1"


def test_task_functions_importable_with_expected_signature():
    """The dotted paths resolve in the image (the worker imports them; the API never does)."""
    import inspect
    from rq.utils import import_attribute
    import jobs_queue

    analysis = import_attribute(jobs_queue.ANALYSIS_TASK)
    assert list(inspect.signature(analysis).parameters) == ["job_id", "attempt"]
    sl = import_attribute(jobs_queue.SLICE_TASK)
    assert list(inspect.signature(sl).parameters) == ["slice_job_id"]


def test_enqueue_analysis_idempotent_per_attempt(redis_conn):
    import jobs_queue
    jid = str(uuid.uuid4())
    assert jobs_queue.rq_job_state(f"pviz-analysis-{jid}-0") is None
    assert jobs_queue.enqueue_analysis_job(jid) is True
    assert jobs_queue.enqueue_analysis_job(jid) is False                 # same attempt: no duplicate
    assert jobs_queue.enqueue_analysis_job(jid, attempt=1) is True       # retry attempt: new RQ job
    assert rq_queue_ids("analysis") == [f"pviz-analysis-{jid}-0", f"pviz-analysis-{jid}-1"]
    assert jobs_queue.rq_job_state(f"pviz-analysis-{jid}-0") == "queued"

    job = rq_fetch(f"pviz-analysis-{jid}-1")
    assert job.func_name == jobs_queue.ANALYSIS_TASK
    assert job.args == (jid, 1) and job.kwargs == {}                    # ids only
    assert job.timeout == 1800 and job.origin == "analysis"


def test_enqueue_analysis_after_job_finished_is_still_deduplicated(redis_conn):
    """Any RQ state (not only live ones) blocks re-enqueueing the same attempt id."""
    import jobs_queue
    jid = str(uuid.uuid4())
    jobs_queue.enqueue_analysis_job(jid)
    job = rq_fetch(f"pviz-analysis-{jid}-0")
    job.set_status("failed")
    assert jobs_queue.rq_job_state(f"pviz-analysis-{jid}-0") == "failed"
    assert jobs_queue.enqueue_analysis_job(jid) is False


def test_enqueue_slice_idempotent():
    import jobs_queue
    sid = str(uuid.uuid4())
    assert jobs_queue.enqueue_slice_job(sid) is True
    assert jobs_queue.enqueue_slice_job(sid) is False
    job = rq_fetch(f"pviz-slice-{sid}")
    assert job.func_name == jobs_queue.SLICE_TASK and job.args == (sid,)
    assert job.origin == "slices" and job.timeout == 900
    assert rq_queue_ids("slices") == [f"pviz-slice-{sid}"]


def test_discard_removes_only_a_queued_entry():
    import jobs_queue
    jid = str(uuid.uuid4())
    jobs_queue.enqueue_analysis_job(jid)
    assert jobs_queue.discard_rq_job(f"pviz-analysis-{jid}-0") is True
    assert rq_queue_ids("analysis") == []
    assert jobs_queue.discard_rq_job(f"pviz-analysis-{jid}-0") is False      # already gone


def test_enqueue_raises_when_redis_unavailable(monkeypatch):
    import jobs_queue

    def down(*a, **kw):
        raise ConnectionError("valkey down")
    monkeypatch.setattr(jobs_queue, "rq_job_state", down)
    with pytest.raises(ConnectionError):
        jobs_queue.enqueue_analysis_job(str(uuid.uuid4()))
