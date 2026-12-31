# SPDX-License-Identifier: AGPL-3.0-only
"""P7-optimize Gates D/E: the supervised analyzer child process (services/analyzer_process.py).

Process-level behaviour with stand-in children (small Python programs given as `argv`), so each
case is fast and deterministic: normal result, engine error, crash, start-up failure, kill and
OOM classification, cancellation (SIGTERM, then SIGKILL for a child that ignores it), the
deadline, helpers left behind by a finished child, an exception inside the supervisor, the
credential-free environment, file descriptors, repeated runs, the cleanup that the RQ main
process does after a lost work-horse, and the child's parent-death signal. The real engine
child is exercised by the worker tests (test_s2_lifecycle, test_p3_worker_paths)."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.current


@pytest.fixture
def ap(monkeypatch, tmp_path):
    import services.analyzer_process as ap
    monkeypatch.setenv("PVIZ_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setattr(ap, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(ap, "STOP_CHECK_SECONDS", 0.1)
    monkeypatch.setattr(ap, "TERM_GRACE_SECONDS", 1.0)
    events = tmp_path / "memory.events"
    events.write_text("low 0\nhigh 0\nmax 0\noom 0\noom_kill 0\n")
    monkeypatch.setattr(ap, "CGROUP_MEMORY_EVENTS", events)
    return ap


def _child(body: str, tmp_path: Path) -> list[str]:
    """A stand-in child: `body` runs with RESULT (the result path), PIDS (a file for pids)."""
    script = tmp_path / "child.py"
    script.write_text("import json, os, signal, subprocess, sys, time\n"
                      f"PIDS = {str(tmp_path / 'pids')!r}\n"
                      "RESULT = sys.argv[1]\n"
                      "def note(pid):\n    open(PIDS, 'a').write(f'{pid}\\n')\n"
                      "note(os.getpid())\n" + textwrap.dedent(body))
    return [sys.executable, str(script)]


def _run(ap, tmp_path, body, job="j1", **kw):
    from services.analyzer import job_work_root
    result = job_work_root(job) / ap.RESULT_FILE
    return ap.run_analyzer_isolated(repo_path=tmp_path, job_id=job, argv=_child(body, tmp_path) + [str(result)], **kw)


def _alive(pid: int) -> bool:
    f = Path(f"/proc/{pid}/stat")
    try:
        return f.read_text().rsplit(")", 1)[1].split()[0] not in ("Z", "X")
    except (OSError, IndexError):
        return False


def _pids(tmp_path) -> list[int]:
    p = tmp_path / "pids"
    return [int(x) for x in p.read_text().split()] if p.exists() else []


def _gone(pids):
    """Not even a zombie of these processes is left (the supervisor reaped what it owns). The
    test runner's PID 1 is pytest itself, which adopts every orphan of the session, so "no child
    at all" would also count other tests' leftovers; the analyzer's own processes are the check."""
    left = [p for p in pids if Path(f"/proc/{p}").exists()]
    assert left == [], [(p, Path(f"/proc/{p}/stat").read_text()[:80]) for p in left if Path(f"/proc/{p}").exists()]


RESULT_OK = """
r = {"standard_json": "/x/bundle.json",
     "artifacts_root": "/x/a", "engine_version": "pviz_engine@test", "side_files": {}}
open(RESULT, "w").write(json.dumps({"result": r}))
"""


def test_normal_child_returns_its_result_and_leaves_nothing(ap, tmp_path):
    r = _run(ap, tmp_path, RESULT_OK)
    assert r.standard_json == "/x/bundle.json" and r.engine_version == "pviz_engine@test"
    assert not any(_alive(p) for p in _pids(tmp_path))
    from services.analyzer import job_work_root
    assert not (job_work_root("j1") / ap.STATE_FILE).exists()
    _gone(_pids(tmp_path))


def test_engine_error_is_an_analyzer_failure(ap, tmp_path):
    from services.analyzer import AnalyzerFailure
    with pytest.raises(AnalyzerFailure, match="engine exploded"):
        _run(ap, tmp_path, 'open(RESULT, "w").write(json.dumps({"error": {"returncode": 1, '
                           '"message": "engine exploded"}}))\nsys.exit(3)\n')


def test_crash_without_report_is_crashed_with_stderr_tail(ap, tmp_path):
    with pytest.raises(ap.AnalyzerProcessError) as e:
        _run(ap, tmp_path, 'sys.stderr.write("segfault-ish trouble\\n"); sys.exit(1)\n')
    assert e.value.kind == "crashed" and "segfault-ish trouble" in e.value.stderr_tail


def test_exit_zero_without_result_is_no_result(ap, tmp_path):
    with pytest.raises(ap.AnalyzerProcessError) as e:
        _run(ap, tmp_path, "pass\n")
    assert e.value.kind == "no_result"


def test_start_failure(ap, tmp_path):
    with pytest.raises(ap.AnalyzerProcessError) as e:
        ap.run_analyzer_isolated(repo_path=tmp_path, job_id="j1", argv=[str(tmp_path / "missing-binary")])
    assert e.value.kind == "start_failed"
    with pytest.raises(ap.AnalyzerProcessError) as e:
        _run(ap, tmp_path, "sys.exit(70)\n")
    assert e.value.kind == "start_failed"


def test_sigkill_without_oom_is_killed_not_oom(ap, tmp_path):
    with pytest.raises(ap.AnalyzerProcessError) as e:
        _run(ap, tmp_path, "os.kill(os.getpid(), signal.SIGKILL)\n")
    assert e.value.kind == "killed" and e.value.signal_no == signal.SIGKILL and e.value.oom_kills == 0


def test_sigkill_with_a_cgroup_oom_kill_is_oom(ap, tmp_path):
    body = f"""
open({str(ap.CGROUP_MEMORY_EVENTS)!r}, "w").write("low 0\\nhigh 0\\nmax 9\\noom 1\\noom_kill 1\\n")
os.kill(os.getpid(), signal.SIGKILL)
"""
    with pytest.raises(ap.AnalyzerProcessError) as e:
        _run(ap, tmp_path, body)
    assert e.value.kind == "oom_killed" and e.value.oom_kills == 1


def test_a_helper_oom_kill_is_oom_whatever_the_child_does_next(ap, tmp_path):
    """The OOM killer may pick a helper (rubyextract, a JVM parser) instead of the engine process:
    the child then fails, or even finishes without that helper. Either way: oom_killed, no result."""
    bump = f"open({str(ap.CGROUP_MEMORY_EVENTS)!r}, 'w').write('low 0\\nhigh 0\\nmax 3\\noom 1\\noom_kill 1\\n')\n"
    with pytest.raises(ap.AnalyzerProcessError) as e:
        _run(ap, tmp_path, bump + "sys.exit(1)\n")
    assert e.value.kind == "oom_killed" and "exit status 1" in e.value.message
    ap.CGROUP_MEMORY_EVENTS.write_text("low 0\nhigh 0\nmax 0\noom 0\noom_kill 0\n")
    with pytest.raises(ap.AnalyzerProcessError) as e:
        _run(ap, tmp_path, bump + RESULT_OK, job="j2")
    assert e.value.kind == "oom_killed" and "exit status 0" in e.value.message


def test_other_signal_is_killed(ap, tmp_path):
    with pytest.raises(ap.AnalyzerProcessError) as e:
        _run(ap, tmp_path, "os.kill(os.getpid(), signal.SIGSEGV)\n")
    assert e.value.kind == "killed" and e.value.signal_no == signal.SIGSEGV


HELPER_AND_SLEEP = """
h = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
note(h.pid)
time.sleep(600)
"""


def test_cancel_stops_the_child_and_its_helpers_promptly(ap, tmp_path):
    # Canceled once the child has started its helper (both pids noted), not after a fixed time: on a
    # loaded machine the child can take longer than any fixed wait to get that far.
    stops = []
    with pytest.raises(ap.AnalyzerStopped) as e:
        _run(ap, tmp_path, HELPER_AND_SLEEP, should_stop=lambda: "canceled" if len(_pids(tmp_path)) == 2 else None,
             on_stop=stops.append)
    t = e.value.timings
    assert e.value.reason == "canceled" and stops == [t]
    assert t.term_sent is not None and t.kill_sent is None and t.group_empty is not None and t.group_empty < 2
    pids = _pids(tmp_path)
    assert len(pids) == 2 and not any(_alive(p) for p in pids)
    _gone(_pids(tmp_path))


def test_a_child_ignoring_sigterm_is_killed_after_the_grace(ap, tmp_path):
    # The child and its helper each ignore SIGTERM; the helper says so (READY) once it does. The stop is
    # asked only then: asked earlier (a fixed 0.5 s was not enough on a loaded CI runner), SIGTERM reaches
    # a process that has not installed its handler yet and simply ends it.
    ready = tmp_path / "pids.ready"
    body = """
signal.signal(signal.SIGTERM, signal.SIG_IGN)
h = subprocess.Popen([sys.executable, "-c",
                      "import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                      "open(sys.argv[1], 'w').close(); time.sleep(600)", PIDS + ".ready"])
note(h.pid)
time.sleep(600)
"""
    with pytest.raises(ap.AnalyzerStopped) as e:
        _run(ap, tmp_path, body, should_stop=lambda: "canceled" if ready.exists() else None)
    t = e.value.timings
    assert t.kill_sent is not None and t.kill_sent >= 1.0 and t.group_empty is not None
    assert not any(_alive(p) for p in _pids(tmp_path))


def test_deadline_stops_the_child(ap, tmp_path):
    with pytest.raises(ap.AnalyzerStopped) as e:
        _run(ap, tmp_path, HELPER_AND_SLEEP, timeout_s=0.5)
    assert e.value.reason == "timeout" and not any(_alive(p) for p in _pids(tmp_path))


def test_fence_stops_the_child(ap, tmp_path):
    with pytest.raises(ap.AnalyzerStopped) as e:
        _run(ap, tmp_path, HELPER_AND_SLEEP, should_stop=lambda: "fenced")
    assert e.value.reason == "fenced" and not any(_alive(p) for p in _pids(tmp_path))


def test_helpers_left_behind_by_a_finished_child_are_killed(ap, tmp_path):
    body = """
h = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
note(h.pid)
""" + RESULT_OK
    _run(ap, tmp_path, body)
    pids = _pids(tmp_path)
    assert len(pids) == 2 and not any(_alive(p) for p in pids)
    _gone(_pids(tmp_path))


def test_an_exception_in_the_supervisor_kills_the_group(ap, tmp_path):
    def broken():
        raise RuntimeError("database gone")
    with pytest.raises(RuntimeError, match="database gone"):
        _run(ap, tmp_path, HELPER_AND_SLEEP, should_stop=broken)
    time.sleep(0.2)
    assert not any(_alive(p) for p in _pids(tmp_path))
    _gone(_pids(tmp_path))


def test_child_gets_no_credentials_and_no_inherited_descriptors(ap, tmp_path, monkeypatch):
    for k in ("DATABASE_URL", "REDIS_URL", "AWS_SECRET_ACCESS_KEY", "JWT_SECRET_KEY", "SMTP_PASSWORD",
              "TURNSTILE_SECRET_KEY", "PVIZ_S3_SECRET_KEY", "GITHUB_CLIENT_SECRET"):
        monkeypatch.setenv(k, "secret-value")
    monkeypatch.setenv("PVIZ_ENGINE_GEM_HOME", "/opt/gems")
    leak = open(tmp_path / "parent-file", "w")          # a descriptor of the supervisor
    os.set_inheritable(leak.fileno(), True)
    body = """
env = dict(os.environ)
fds = sorted(int(x) for x in os.listdir("/proc/self/fd"))
open(RESULT + ".env", "w").write(json.dumps({"env": env, "fds": fds}))
""" + RESULT_OK
    try:
        _run(ap, tmp_path, body)
    finally:
        leak.close()
    from services.analyzer import job_work_root
    seen = json.loads((job_work_root("j1") / (ap.RESULT_FILE + ".env")).read_text())
    assert "secret-value" not in json.dumps(seen["env"])
    assert seen["env"]["PVIZ_ENGINE_GEM_HOME"] == "/opt/gems" and seen["env"]["PVIZ_ANALYZER_JOB_ID"] == "j1"
    assert [fd for fd in seen["fds"] if fd > 2] in ([], [3])    # 3: the directory listing itself


def test_child_env_filter():
    from services.analyzer_process import child_env
    kept = child_env({"PATH": "/bin", "HOME": "/h", "JAVA_TOOL_OPTIONS": "-Xmx1g", "GEM_HOME": "/g",
                      "PVIZ_WORK_DIR": "/w", "PVIZ_GOEXTRACT_BATCH_SIZE": "250", "DATABASE_URL": "x",
                      "PVIZ_JWT_SECRET": "x", "S3_ENDPOINT": "x", "PGPASSWORD": "x", "AWS_REGION": "x",
                      "PVIZ_TURNSTILE_SECRET_KEY": "x", "SOME_API_KEY": "x"})
    assert kept == {"PATH": "/bin", "HOME": "/h", "JAVA_TOOL_OPTIONS": "-Xmx1g", "GEM_HOME": "/g",
                    "PVIZ_WORK_DIR": "/w", "PVIZ_GOEXTRACT_BATCH_SIZE": "250"}


def test_repeated_runs_leave_no_processes_or_zombies(ap, tmp_path):
    for i in range(5):
        _run(ap, tmp_path, RESULT_OK, job=f"j{i}")
        with pytest.raises(ap.AnalyzerStopped):
            _run(ap, tmp_path, HELPER_AND_SLEEP, job=f"k{i}", should_stop=lambda: "canceled")
    assert not any(_alive(p) for p in _pids(tmp_path))
    _gone(_pids(tmp_path))


def test_stop_recorded_group_after_a_lost_supervisor(ap, tmp_path):
    """What the RQ main process does when a work-horse died: the recorded group is killed."""
    from services.analyzer import job_work_root
    proc = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; "
                             "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)']); time.sleep(600)"],
                            start_new_session=True)
    try:
        deadline = time.monotonic() + 30                     # until the child has started its helper
        while len(ap.group_members(proc.pid)) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        root = job_work_root("lost")
        root.mkdir(parents=True)
        state = {"pid": proc.pid, "pgid": proc.pid, "start_ticks": ap.process_start_ticks(proc.pid), "job_id": "lost"}
        (root / ap.STATE_FILE).write_text(json.dumps(state))
        assert len(ap.group_members(proc.pid)) == 2
        done = ap.stop_recorded_group("lost")
        assert done["members"] == 2 and done["left"] == 0 and not (root / ap.STATE_FILE).exists()
    finally:
        proc.kill()
        proc.wait()


def test_stop_recorded_group_leaves_a_reused_pid_alone(ap, tmp_path):
    from services.analyzer import job_work_root
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], start_new_session=True)
    try:
        root = job_work_root("stale")
        root.mkdir(parents=True)
        (root / ap.STATE_FILE).write_text(json.dumps({"pid": proc.pid, "pgid": proc.pid, "start_ticks": 1,
                                                      "job_id": "stale"}))
        assert ap.stop_recorded_group("stale") == {"pgid": proc.pid, "members": 0}
        assert _alive(proc.pid)
    finally:
        proc.kill()
        proc.wait()


def test_the_child_dies_with_its_supervisor(tmp_path):
    """PR_SET_PDEATHSIG as set by the real child entry point (_child_main): when the supervisor
    is SIGKILLed (e.g. by the OOM killer), the analyzer child does not outlive it."""
    pidfile = tmp_path / "child.pid"
    child_py = tmp_path / "child_pd.py"
    child_py.write_text("import os, signal, sys, time\n"
                        "sys.path.insert(0, '/app')\n"
                        "from services.analyzer_process import _prctl, _PR_SET_PDEATHSIG\n"
                        "_prctl(_PR_SET_PDEATHSIG, signal.SIGKILL)\n"
                        f"open({str(pidfile)!r}, 'w').write(str(os.getpid()))\n"
                        "time.sleep(600)\n")
    supervisor = subprocess.Popen([sys.executable, "-c",
                                   "import subprocess, sys, time\n"
                                   f"subprocess.Popen([sys.executable, {str(child_py)!r}], start_new_session=True)\n"
                                   "time.sleep(600)\n"])
    try:
        deadline = time.monotonic() + 20
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        child = int(pidfile.read_text())
        assert _alive(child)
        supervisor.kill()
        supervisor.wait()
        deadline = time.monotonic() + 5
        while _alive(child) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _alive(child)
    finally:
        supervisor.kill()


def test_real_child_entry_point_reports_engine_errors(ap, tmp_path):
    """The real `python -m services.analyzer_process child` on a path that is not a directory:
    run_pviz_analyzer raises before the engine starts; the error comes back as a report."""
    with pytest.raises(Exception) as e:
        ap.run_analyzer_isolated(repo_path=tmp_path / "not-a-repo", job_id="real")
    assert "not a directory" in str(e.value)
