# SPDX-License-Identifier: AGPL-3.0-only
"""P7-optimize Gates D/E on S0: the analysis worker with its supervised analyzer child
(workers/analysis_task.py, services/analyzer_process.py, worker_analysis.AnalysisWorker).

Cancellation at every stage (queued, clone, analysis, upload, near completion), the race between a
cancel and a child failure, the child's OOM kill, crash and start-up failure, the RQ main process's
handling of a dead work-horse, fencing while the child runs, and repeated jobs on one worker. Each
test checks the settled state: job status and code, usage state, the admission slot, one usage
event per job, published objects, and that no process of the analyzer is left.

Stand-in children (small Python programs) replace the engine where a test needs a specific
behaviour; the real engine child runs in the other cases (tests/engine/fixtures/polyglot-mini)."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text

from helpers import job_payload, rq_queue_ids

pytestmark = pytest.mark.current

FIXTURE = Path("/tests/engine/fixtures/polyglot-mini")
BUCKET = os.environ["PVIZ_ARTIFACTS_BUCKET"]   # one per xdist worker (conftest.py)


@pytest.fixture
def local_clone(monkeypatch):
    import workers.analysis_task as at
    clones = []

    def fake_clone(repo_url, branch=None, **kw):
        d = Path(tempfile.mkdtemp(prefix="pviz-repo-"))
        shutil.copytree(FIXTURE, d, dirs_exist_ok=True)
        clones.append(d)
        return str(d)
    monkeypatch.setattr(at, "clone_repo_to_temp", fake_clone)
    return clones


@pytest.fixture
def fast_supervisor(monkeypatch, tmp_path):
    import services.analyzer_process as ap
    monkeypatch.setattr(ap, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(ap, "STOP_CHECK_SECONDS", 0.2)
    monkeypatch.setattr(ap, "TERM_GRACE_SECONDS", 1.0)
    events = tmp_path / "memory.events"
    events.write_text("low 0\nhigh 0\nmax 0\noom 0\noom_kill 0\n")
    monkeypatch.setattr(ap, "CGROUP_MEMORY_EVENTS", events)
    return ap


@pytest.fixture
def stand_in(monkeypatch, tmp_path, fast_supervisor):
    """stand_in(body): the analyzer child becomes a Python program running `body` (RESULT = the
    result path; note(pid) records pids; started marks the child as running)."""
    ap = fast_supervisor
    pids = tmp_path / "pids"
    started = tmp_path / "started"

    def install(body: str):
        script = tmp_path / "child.py"
        script.write_text("import json, os, signal, subprocess, sys, time\n"
                          f"PIDS, STARTED = {str(pids)!r}, {str(started)!r}\n"
                          "RESULT = sys.argv[-1]\n"
                          "def note(pid):\n    open(PIDS, 'a').write(f'{pid}\\n')\n"
                          "note(os.getpid())\nopen(STARTED, 'w').write('1')\n" + body)
        monkeypatch.setattr(ap, "_child_argv", lambda repo, job_id, result: [sys.executable, str(script), str(result)])
    install.pids = lambda: [int(x) for x in pids.read_text().split()] if pids.exists() else []
    install.started = started
    install.events = ap.CGROUP_MEMORY_EVENTS
    return install


SLEEP_WITH_HELPER = """
h = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
note(h.pid)
print("EXPORT:llm_bundle_standard (stand-in)", flush=True)
time.sleep(600)
"""


def _alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] not in ("Z", "X")
    except (OSError, IndexError):
        return False


def _submit(client, user, repo="octo-org/hello-world"):
    r = client.post("/jobs/github", json=job_payload(repo), headers=user.headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _state(db, jid):
    db.expire_all()
    return db.execute(text(
        "SELECT j.status, j.error_code, u.state, (SELECT count(*) FROM admission_slots s WHERE s.job_id = j.id), "
        "j.artifact_path FROM jobs j LEFT JOIN usage_events u ON u.job_id = j.id WHERE j.id = :j"), {"j": jid}).one()


def _usage_events(db, jid) -> int:
    return db.execute(text("SELECT count(*) FROM usage_events WHERE job_id = :j"), {"j": jid}).scalar()


def _no_retries(db, jid):
    """The job has no retry left, so a lost worker ends it (REMEDIATION Phase 2 item 4 retries otherwise)."""
    db.execute(text("UPDATE jobs SET max_retries = 0 WHERE id = :j"), {"j": jid})
    db.commit()


def _objects(prefix):
    from services.artifacts import s3_internal
    try:
        return [o["Key"] for o in s3_internal.list_objects_v2(Bucket=BUCKET, Prefix=prefix).get("Contents", [])]
    except s3_internal.exceptions.NoSuchBucket:          # nothing was ever uploaded in this session
        return []


def _wait(cond, timeout=60.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return False


def _cancel(client, user, jid):
    return client.post(f"/jobs/{jid}/cancel", headers=user.headers).json()


def _run_in_thread(jid, attempt=0):
    import workers.analysis_task as at
    t = threading.Thread(target=at.run_full_analysis_job, args=(jid, attempt), daemon=True)
    t.start()
    return t


# ------------------------------------------------------------------------------ cancellation

def test_cancel_during_analysis_stops_the_child_within_seconds(client, db, verified_user, local_clone, stand_in):
    """F-2: the cancel no longer waits for a checkpoint after the engine; the child group is stopped."""
    stand_in(SLEEP_WITH_HELPER)
    jid = _submit(client, verified_user)
    worker = _run_in_thread(jid)
    assert _wait(lambda: stand_in.started.exists() and len(stand_in.pids()) == 2)
    t0 = time.monotonic()
    assert _cancel(client, verified_user, jid) == {"status": "cancel_requested"}
    worker.join(60)
    latency = time.monotonic() - t0
    assert not worker.is_alive()
    assert _state(db, jid) == ("canceled", "CANCELED", "released", 0, None)
    assert latency < 5, latency                                    # poll 0.2 s + SIGTERM; was ~191 s in P7
    assert not any(_alive(p) for p in stand_in.pids())
    assert _usage_events(db, jid) == 1 and _objects(f"artifacts/{verified_user.id}/{jid}") == []
    assert not local_clone[0].exists()


def test_cancel_during_export_of_the_real_engine(client, db, verified_user, local_clone, fast_supervisor, monkeypatch):
    """The real engine child, canceled as soon as its export starts (the stage that held the CPU
    for minutes in P7): the job ends canceled and no engine process is left."""
    import services.analyzer_process as ap
    seen = {}
    real_popen = ap.subprocess.Popen

    def popen(*a, **kw):
        p = real_popen(*a, **kw)
        seen.setdefault("pid", p.pid)                 # the first Popen of the job is the analyzer child
        return p
    monkeypatch.setattr(ap.subprocess, "Popen", popen)
    jid = _submit(client, verified_user)
    from services.analyzer import job_work_root
    exported = job_work_root(jid) / "bundle.json"
    worker = _run_in_thread(jid)
    assert _wait(lambda: "pid" in seen, 60)
    assert _wait(lambda: exported.exists() or not _alive(seen["pid"]), 120)
    assert _cancel(client, verified_user, jid) in ({"status": "cancel_requested"}, {"status": "canceled"})
    worker.join(60)
    st = _state(db, jid)
    # either canceled during the child, or (tiny fixture) at the checkpoint after it: never completed
    assert st == ("canceled", "CANCELED", "released", 0, None), st
    assert not ap.group_members(seen["pid"]) and _objects(f"artifacts/{verified_user.id}/{jid}") == []


def test_cancel_during_clone_ends_before_the_analyzer_starts(client, db, verified_user, stand_in, monkeypatch):
    import workers.analysis_task as at
    stand_in(SLEEP_WITH_HELPER)
    jid = _submit(client, verified_user)

    def slow_clone(repo_url, branch=None, **kw):
        assert _cancel(client, verified_user, jid) == {"status": "cancel_requested"}
        d = Path(tempfile.mkdtemp(prefix="pviz-repo-"))
        shutil.copytree(FIXTURE, d, dirs_exist_ok=True)
        return str(d)
    monkeypatch.setattr(at, "clone_repo_to_temp", slow_clone)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid) == ("canceled", "CANCELED", "released", 0, None)
    assert not stand_in.started.exists()                       # the analyzer never ran


def test_cancel_during_artifact_upload_publishes_nothing(client, db, verified_user, local_clone, monkeypatch):
    import workers.analysis_task as at
    real = at.save_artifacts
    jid = _submit(client, verified_user)

    def upload_while_user_cancels(**kw):
        out = real(**kw)
        assert _cancel(client, verified_user, jid) == {"status": "cancel_requested"}
        return out
    monkeypatch.setattr(at, "save_artifacts", upload_while_user_cancels)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid) == ("canceled", "CANCELED", "released", 0, None)
    assert _objects(f"artifacts/{verified_user.id}/{jid}") == []          # uploaded objects deleted
    assert _usage_events(db, jid) == 1


def test_cancel_near_completion_wins_and_publishes_nothing(client, db, verified_user, local_clone, monkeypatch):
    import workers.analysis_task as at
    real = at.build_and_store_start_here
    jid = _submit(client, verified_user)

    def start_here_then_cancel(**kw):
        real(**kw)
        assert _cancel(client, verified_user, jid) == {"status": "cancel_requested"}
    monkeypatch.setattr(at, "build_and_store_start_here", start_here_then_cancel)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid) == ("canceled", "CANCELED", "released", 0, None)
    assert _objects(f"artifacts/{verified_user.id}/{jid}") == []


def test_cancel_racing_a_child_crash_ends_canceled_once(client, db, verified_user, local_clone, stand_in):
    stand_in("time.sleep(1.0)\nsys.exit(1)\n")
    jid = _submit(client, verified_user)
    worker = _run_in_thread(jid)
    assert _wait(lambda: stand_in.started.exists())
    _cancel(client, verified_user, jid)
    worker.join(60)
    assert _state(db, jid) == ("canceled", "CANCELED", "released", 0, None)
    assert _usage_events(db, jid) == 1
    assert db.execute(text("SELECT retry_count FROM jobs WHERE id = :j"), {"j": jid}).scalar() == 0


# ------------------------------------------------------------------------------ child failures

def test_child_oom_kill_fails_promptly_as_memory_limit(client, db, verified_user, local_clone, stand_in):
    """F-1 for the analyzer: an OOM kill (cgroup oom_kill count rose, SIGKILL) is reported at once."""
    stand_in(f"""
time.sleep(0.5)
open({str(stand_in.events)!r}, "w").write("low 0\\nhigh 0\\nmax 12\\noom 1\\noom_kill 1\\n")
os.kill(os.getpid(), signal.SIGKILL)
""")
    import workers.analysis_task as at
    jid = _submit(client, verified_user)
    t0 = time.monotonic()
    at.run_full_analysis_job(jid, 0)
    assert time.monotonic() - t0 < 30
    assert _state(db, jid) == ("failed", "ANALYSIS_MEMORY_LIMIT", "rejected", 0, None)
    from s0.models import UsageEvent
    ev = db.query(UsageEvent).filter(UsageEvent.job_id == uuid.UUID(jid)).one()
    assert ev.reason == "ANALYSIS_MEMORY_LIMIT"
    assert not local_clone[0].exists()


def test_child_sigkill_without_oom_is_not_reported_as_memory(client, db, verified_user, local_clone, stand_in):
    stand_in("os.kill(os.getpid(), signal.SIGKILL)\n")
    import workers.analysis_task as at
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    st = _state(db, jid)
    assert st[:4] == ("failed", "ANALYZER_ERROR", "released", 0)
    msg = db.execute(text("SELECT error_message FROM jobs WHERE id = :j"), {"j": jid}).scalar()
    assert "killed" in msg and "memory" not in msg.lower()


def test_child_crash_is_an_analyzer_error(client, db, verified_user, local_clone, stand_in):
    stand_in("sys.stderr.write('Traceback: boom\\n'); sys.exit(1)\n")
    import workers.analysis_task as at
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid) == ("failed", "ANALYZER_ERROR", "released", 0, None)


def test_child_start_failure_is_retried_on_the_same_reservation(client, db, verified_user, local_clone, stand_in):
    stand_in("sys.exit(70)\n")
    import workers.analysis_task as at
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid)[:4] == ("queued", "WORKER_EXCEPTION", "reserved", 1)
    assert db.execute(text("SELECT error_message FROM jobs WHERE id = :j"), {"j": jid}).scalar() == at.MSG_ANALYZER_START
    assert f"pviz-analysis-{jid}-1" in rq_queue_ids("analysis")
    assert _usage_events(db, jid) == 1


# ------------------------------------------------------------------------------ dead work-horse (RQ main process)

def _running_job_with_orphan_group(client, db, user, tmp_path):
    """A claimed job whose work-horse 'died', leaving its analyzer group and scratch behind."""
    import subprocess
    from services import job_lifecycle as life
    from services.analyzer import job_work_root
    import services.analyzer_process as ap
    jid = _submit(client, user)
    assert life.claim(db, "analysis", uuid.UUID(jid)) is not None
    proc = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; "
                             "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)']); time.sleep(600)"],
                            start_new_session=True)
    time.sleep(0.5)
    root = job_work_root(jid)
    root.mkdir(parents=True, exist_ok=True)
    repo = Path(tempfile.mkdtemp(prefix="pviz-repo-"))
    (root / "job_scratch.json").write_text(json.dumps({"repo": str(repo)}))
    (root / ap.STATE_FILE).write_text(json.dumps({"pid": proc.pid, "pgid": proc.pid, "job_id": jid,
                                                  "start_ticks": ap.process_start_ticks(proc.pid)}))
    return jid, proc, root, repo


def test_dead_work_horse_fails_the_job_at_once_and_stops_its_analyzer(client, db, verified_user, tmp_path,
                                                                      fast_supervisor):
    import workers.analysis_task as at
    ap = fast_supervisor
    jid, proc, root, repo = _running_job_with_orphan_group(client, db, verified_user, tmp_path)
    _no_retries(db, jid)        # Phase 2 item 4: with retries left a lost worker is retried (test_p2_lifecycle.py)
    try:
        t0 = time.monotonic()
        code = at.handle_lost_work_horse(jid, 0, 9, ap.oom_kill_count())     # SIGKILL, no OOM recorded
        assert time.monotonic() - t0 < 10
        assert code == "WORKER_LOST"
        assert _state(db, jid) == ("failed", "WORKER_LOST", "released", 0, None)
        assert not ap.group_members(proc.pid) and not root.exists() and not repo.exists()
    finally:
        proc.kill()
        proc.wait()


def test_dead_work_horse_after_an_oom_kill_is_a_memory_limit(client, db, verified_user, tmp_path, fast_supervisor):
    import workers.analysis_task as at
    ap = fast_supervisor
    jid, proc, root, repo = _running_job_with_orphan_group(client, db, verified_user, tmp_path)
    try:
        before = ap.oom_kill_count()
        ap.CGROUP_MEMORY_EVENTS.write_text("low 0\nhigh 0\nmax 40\noom 1\noom_kill 1\n")
        assert at.handle_lost_work_horse(jid, 0, 9, before) == "ANALYSIS_MEMORY_LIMIT"
        assert _state(db, jid) == ("failed", "ANALYSIS_MEMORY_LIMIT", "rejected", 0, None)
    finally:
        proc.kill()
        proc.wait()


def test_dead_work_horse_of_an_older_attempt_changes_nothing(client, db, verified_user, tmp_path, fast_supervisor):
    """The work-horse of attempt 0 dies after its job was requeued and claimed as attempt 1 by
    another worker: the handler must not fail attempt 1."""
    import workers.analysis_task as at
    jid, proc, root, repo = _running_job_with_orphan_group(client, db, verified_user, tmp_path)
    try:
        db.execute(text("UPDATE jobs SET retry_count = 1 WHERE id = :j"), {"j": jid})
        db.commit()
        assert at.handle_lost_work_horse(jid, 0, 9, 0) is None
        assert _state(db, jid)[:4] == ("running", None, "reserved", 1)
    finally:
        proc.kill()
        proc.wait()


def test_dead_work_horse_with_a_pending_cancel_ends_canceled(client, db, verified_user, tmp_path, fast_supervisor):
    import workers.analysis_task as at
    jid, proc, root, repo = _running_job_with_orphan_group(client, db, verified_user, tmp_path)
    try:
        assert _cancel(client, verified_user, jid) == {"status": "cancel_requested"}
        assert at.handle_lost_work_horse(jid, 0, 9, 0) == "CANCELED"
        assert _state(db, jid) == ("canceled", "CANCELED", "released", 0, None)
    finally:
        proc.kill()
        proc.wait()


def test_the_rq_worker_class_calls_the_handler(monkeypatch):
    """worker_analysis.AnalysisWorker passes RQ's dead work-horse to handle_lost_work_horse."""
    import worker_analysis
    import workers.analysis_task as at
    calls = []
    monkeypatch.setattr(at, "handle_lost_work_horse", lambda *a: calls.append(a))

    class FakeJob:
        id, args = "pviz-analysis-x-2", ("11111111-1111-1111-1111-111111111111", 2)
    w = worker_analysis.AnalysisWorker.__new__(worker_analysis.AnalysisWorker)
    w._work_horse_killed_handler = None
    w._oom_kills_before = 3
    import logging
    w.log = logging.getLogger("test")
    w.handle_work_horse_killed(FakeJob(), 1234, 9, None)
    assert calls == [("11111111-1111-1111-1111-111111111111", 2, 9, 3)]


# ------------------------------------------------------------------------------ fencing and repetition

def test_slot_reclaimed_while_the_child_runs_stops_it_and_publishes_nothing(client, db, verified_user, local_clone,
                                                                            stand_in):
    """Zombie fencing with the child: the reconciler reclaims the slot during the analysis; the
    supervisor sees the fence within seconds, stops the child and publishes nothing."""
    from services.reconciler import reconcile_once
    from db import SessionLocal
    stand_in(SLEEP_WITH_HELPER)
    jid = _submit(client, verified_user)
    _no_retries(db, jid)        # Phase 2 item 4: with retries left a lost worker is retried (test_p2_lifecycle.py)
    worker = _run_in_thread(jid)
    assert _wait(lambda: stand_in.started.exists() and len(stand_in.pids()) == 2)
    db.execute(text("UPDATE admission_slots SET leased_until = now() - interval '1 second' WHERE job_id = :j"),
               {"j": jid})
    db.commit()
    assert reconcile_once(SessionLocal).get("lease_expired_analysis_worker_lost") == 1
    worker.join(30)
    assert not worker.is_alive()
    assert _state(db, jid) == ("failed", "WORKER_LOST", "released", 0, None)
    assert not any(_alive(p) for p in stand_in.pids())
    assert _objects(f"artifacts/{verified_user.id}/{jid}") == []


def test_repeated_jobs_on_one_worker_complete_and_leave_no_processes(client, db, verified_user, local_clone,
                                                                     fast_supervisor, monkeypatch):
    """Three real engine children in a row in the same worker process: each completes, and no
    process of any analyzer group is left afterwards, not even a zombie (the runner's PID 1 is
    pytest, which adopts the session's other orphans, so the check is by process group)."""
    import services.analyzer_process as ap
    import workers.analysis_task as at
    groups = []
    real_popen = ap.subprocess.Popen

    def popen(*a, **kw):
        p = real_popen(*a, **kw)
        if kw.get("start_new_session") and "services.analyzer_process" in " ".join(map(str, a[0])):
            groups.append(p.pid)
        return p
    monkeypatch.setattr(ap.subprocess, "Popen", popen)
    for _ in range(3):
        jid = _submit(client, verified_user)
        at.run_full_analysis_job(jid, 0)
        st = _state(db, jid)
        assert st[:4] == ("completed", None, "consumed", 0) and st[4]
        assert _usage_events(db, jid) == 1
    assert len(groups) == 3
    left = []
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                f = (d / "stat").read_text().rsplit(")", 1)[1].split()
                if int(f[2]) in groups:
                    left.append((d.name, f[0]))
            except OSError:
                pass
    assert left == [], left
