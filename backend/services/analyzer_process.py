# SPDX-License-Identifier: AGPL-3.0-only
# services/analyzer_process.py
"""
The analyzer in its own process (PVIZ-RELAUNCH-011 Gates D and E).

The analysis work-horse (workers.analysis_task) supervises; the engine runs in a child:

    run_analyzer_isolated(repo_path=..., job_id=..., should_stop=..., timeout_s=...)
        -> AnalyzerResult (file paths only)

Child: `python -m services.analyzer_process child --repo R --job-id J --result F`, a fresh
interpreter (not a fork) that runs services.analyzer.run_pviz_analyzer and writes the
AnalyzerResult as JSON to F (atomically). It:

  * starts its own session, so the child and every helper it starts (goextract, the JVM
    parsers, rubyextract) form one process group whose id is the child's pid;
  * gets an environment without credentials (child_env: no database, queue, storage, mail,
    OAuth, Turnstile or signing secrets) and inherits no file descriptors but 0-2;
  * dies with its supervisor (PR_SET_PDEATHSIG = SIGKILL, parent pid checked after setting it);
  * raises its own oom_score_adj (inherited by the helpers), so when the container's memory
    limit is reached the kernel kills the analyzer, not the supervisor.

Supervisor (the work-horse):

  * polls the child every POLL_SECONDS with waitid(WNOWAIT): an exited child is detected at
    once but stays unreaped, so its pid (= the group id) cannot be reused while the group is
    still being cleaned up; only then is it reaped;
  * every STOP_CHECK_SECONDS asks should_stop() (cancel requested, slot fenced) and checks
    its own deadline (timeout_s);
  * stops a group with SIGTERM, then after TERM_GRACE_SECONDS SIGKILL, and waits until no
    live process of the group is left (StopTimings records each step);
  * after any exit (normal or not) kills what is left of the group (orphaned helpers) and
    reaps them (the work-horse is a child subreaper while the analyzer runs);
  * classifies an abnormal end (AnalyzerProcessError.kind):
        start_failed   the child could not be started or failed before the engine ran
        analyzer_error the engine raised (the child reported it)
        oom_killed     the container's memory.events oom_kill count rose while the child ran
                       (the child or any of its helpers was OOM-killed): whatever the
                       child's exit, nothing produced under an OOM kill is published
        killed         a signal without an OOM kill in the cgroup
        crashed        a non-zero exit without a report
        no_result      exit 0 without a readable result
  * keeps the last STDERR_TAIL_BYTES of the child's stderr (also passed through live);
  * writes <work root>/analyzer_child.json (pid, group, start time) so the RQ main process can
    stop a group left behind by a work-horse that died (stop_recorded_group).

The container's memory limit applies to the supervisor and the child together: the child is
an ordinary process of the same cgroup, never outside it.
"""
from __future__ import annotations

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

import argparse
import collections
import ctypes
import dataclasses
import json
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional

from services.analyzer import AnalyzerFailure, AnalyzerResult, job_work_root

POLL_SECONDS = float(os.getenv("PVIZ_ANALYZER_POLL_SECONDS", "0.5"))
STOP_CHECK_SECONDS = float(os.getenv("PVIZ_ANALYZER_STOP_CHECK_SECONDS", "2"))
TERM_GRACE_SECONDS = float(os.getenv("PVIZ_ANALYZER_TERM_GRACE_SECONDS", "5"))
# The engine's JVM helpers (Java and Kotlin parsers) inherit JAVA_TOOL_OPTIONS. Without it a JVM takes
# 25 % of the container limit as its heap (448 MiB at 1,792 MiB): the Java parser's batch then stalls in
# garbage collection on a repository of ~90k SLOC until the engine's 900 s batch timeout, falls back to
# one JVM per file and runs into the analysis deadline. A half-container heap and a bounded type-solver
# cache (engine fork patch 0005) let Java repositories of ~250k SLOC complete at 1,792 MiB (P8,
# validation/P8-capacity/EFFICIENCY_CHANGES.md). An operator's own JAVA_TOOL_OPTIONS is kept; an empty
# PVIZ_ANALYZER_JAVA_TOOL_OPTIONS restores the JVM defaults.
# Wall-clock end of this analysis (epoch seconds) for the engine (PVIZ-RELAUNCH-013).
DEADLINE_ENV = "PVIZ_ANALYSIS_DEADLINE_EPOCH"
JAVA_TOOL_OPTIONS = os.getenv("PVIZ_ANALYZER_JAVA_TOOL_OPTIONS",
                              "-XX:MaxRAMPercentage=50 -Dpviz.javaparser.solverCacheSize=100").strip()
STDERR_TAIL_BYTES = 16 * 1024
CHILD_OOM_SCORE_ADJ = 1000
STATE_FILE = "analyzer_child.json"
RESULT_FILE = "analyzer_result.json"
CGROUP_MEMORY_EVENTS = Path(os.getenv("PVIZ_CGROUP_MEMORY_EVENTS", "/sys/fs/cgroup/memory.events"))

EXIT_STARTUP = 70          # the child failed before the engine ran
EXIT_ANALYZER_ERROR = 3    # the engine raised AnalyzerFailure (reported in the result file)
EXIT_EXCEPTION = 4         # anything else raised in the child (reported in the result file)

BACKEND_ROOT = Path(__file__).resolve().parents[1]

from services.child_env import child_env  # noqa: E402,F401  (moved to a leaf module; re-exported here)


# ------------------------------------------------------------------ errors and timings

@dataclass
class StopTimings:
    """Seconds from the stop decision to each step (None = not needed)."""
    reason: str
    term_sent: Optional[float] = None
    kill_sent: Optional[float] = None
    leader_exited: Optional[float] = None
    group_empty: Optional[float] = None
    survivors_killed: int = 0


class AnalyzerProcessError(RuntimeError):
    def __init__(self, kind: str, message: str, *, returncode: Optional[int] = None,
                 signal_no: Optional[int] = None, stderr_tail: str = "", oom_kills: int = 0):
        super().__init__(f"{kind}: {message}")
        self.kind, self.message, self.returncode, self.signal_no = kind, message, returncode, signal_no
        self.stderr_tail, self.oom_kills = stderr_tail, oom_kills


class AnalyzerStopped(RuntimeError):
    """The supervisor stopped the child (should_stop() returned a reason, or the deadline)."""

    def __init__(self, reason: str, timings: StopTimings):
        super().__init__(f"analyzer stopped: {reason}")
        self.reason, self.timings = reason, timings


# ------------------------------------------------------------------ /proc helpers

def _stat_fields(pid: int) -> Optional[List[str]]:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
    except OSError as _exc:
        swallowed("services/analyzer_process:_stat_fields", _exc)
        return None
    return raw[raw.rindex(")") + 2:].split()       # [state, ppid, pgrp, session, ...]


def process_start_ticks(pid: int) -> Optional[int]:
    f = _stat_fields(pid)
    return int(f[19]) if f else None                # field 22 (starttime)


def group_members(pgid: int, *, live_only: bool = True) -> List[int]:
    """Processes whose process group is pgid (zombies excluded when live_only)."""
    out = []
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        f = _stat_fields(int(entry.name))
        if f and int(f[2]) == pgid and not (live_only and f[0] in ("Z", "X")):
            out.append(int(entry.name))
    return out


def oom_kill_count(path: Optional[Path] = None) -> Optional[int]:
    """The cgroup's oom_kill counter (None where memory.events is not readable)."""
    try:
        for line in (path or CGROUP_MEMORY_EVENTS).read_text().splitlines():
            k, _, v = line.partition(" ")
            if k == "oom_kill":
                return int(v)
    except (OSError, ValueError) as _exc:
        swallowed("services/analyzer_process:oom_kill_count", _exc)
        return None
    return 0


_PR_SET_PDEATHSIG, _PR_SET_CHILD_SUBREAPER = 1, 36


def _prctl(option: int, arg: int) -> bool:
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(option, arg, 0, 0, 0) == 0
    except Exception:
        return False


# ------------------------------------------------------------------ supervisor

class _StderrTail(threading.Thread):
    """Passes the child's stderr through and keeps its last STDERR_TAIL_BYTES."""

    def __init__(self, stream):
        super().__init__(name="analyzer-stderr", daemon=True)
        self.stream, self.size = stream, 0
        self.chunks: collections.deque = collections.deque()

    def run(self) -> None:
        for line in iter(self.stream.readline, b""):
            try:
                sys.stderr.buffer.write(line)
                sys.stderr.flush()
            except Exception:
                pass
            self.chunks.append(line)
            self.size += len(line)
            while self.size > STDERR_TAIL_BYTES and len(self.chunks) > 1:
                self.size -= len(self.chunks.popleft())

    def text(self) -> str:
        return b"".join(self.chunks)[-STDERR_TAIL_BYTES:].decode("utf-8", "replace")


class _Child:
    def __init__(self, proc: subprocess.Popen):
        self.proc, self.pid = proc, proc.pid
        self.status: Optional[os.waitid_result] = None   # exit seen with WNOWAIT, not yet reaped
        self.reaped = False

    def exited(self) -> bool:
        if self.status is None:
            try:
                self.status = os.waitid(os.P_PID, self.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            except ChildProcessError:
                self.reaped = True
                return True
        return self.status is not None

    def reap(self) -> Optional[int]:
        """Reap the leader; returns Popen-style returncode (negative = signal)."""
        if not self.reaped:
            try:
                self.proc.wait(timeout=5)
            except Exception as _exc:
                swallowed("services/analyzer_process:reap", _exc)
                pass
            self.reaped = True
        return self.proc.returncode


def _reap_orphans(pgid: int) -> None:
    """Reap zombies of the group that the subreaper (this process) adopted."""
    for pid in group_members(pgid, live_only=False):
        if pid == pgid:
            continue
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass


def _wait_group_empty(child: _Child, deadline: float) -> bool:
    while time.monotonic() < deadline:
        child.exited()
        _reap_orphans(child.pid)
        if not group_members(child.pid):
            return True
        time.sleep(0.05)
    return not group_members(child.pid)


def stop_group(child: _Child, reason: str, *, grace: Optional[float] = None) -> StopTimings:
    """SIGTERM the child's group, SIGKILL it after `grace`, wait until no live member is left.
    The leader is not reaped here (the group id stays reserved until the caller reaps it)."""
    grace = TERM_GRACE_SECONDS if grace is None else grace
    t0 = time.monotonic()
    t = StopTimings(reason=reason)

    def since() -> float:
        return round(time.monotonic() - t0, 3)

    if group_members(child.pid):
        try:
            os.killpg(child.pid, signal.SIGTERM)
            t.term_sent = since()
        except ProcessLookupError:
            pass
        if not _wait_group_empty(child, time.monotonic() + grace):
            try:
                os.killpg(child.pid, signal.SIGKILL)
                t.kill_sent = since()
            except ProcessLookupError:
                pass
            _wait_group_empty(child, time.monotonic() + 30)
    if child.exited():
        t.leader_exited = since()
    t.group_empty = since() if not group_members(child.pid) else None
    return t


def _kill_leftovers(child: _Child) -> int:
    """After the leader exited: SIGKILL helpers still running in its group."""
    left = group_members(child.pid)
    if left:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        _wait_group_empty(child, time.monotonic() + 30)
    return len(left)


def _write_state(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def _child_argv(repo: Path, job_id: str, result: Path) -> List[str]:
    return [sys.executable, "-m", "services.analyzer_process", "child", "--repo", str(repo),
            "--job-id", job_id, "--result", str(result)]


def run_analyzer_isolated(*, repo_path: str | Path, job_id: str,
                          should_stop: Callable[[], Optional[str]] = lambda: None,
                          timeout_s: Optional[float] = None,
                          argv: Optional[List[str]] = None,
                          on_stop: Optional[Callable[[StopTimings], None]] = None) -> AnalyzerResult:
    """Run the analyzer for job_id in a supervised child process (module docstring).
    Raises AnalyzerStopped (cancel / fence / deadline; the group is gone when it is raised),
    AnalyzerProcessError (abnormal end) or AnalyzerFailure (the engine failed)."""
    root = job_work_root(job_id)
    root.mkdir(parents=True, exist_ok=True)
    result_path, state_path = root / RESULT_FILE, root / STATE_FILE
    result_path.unlink(missing_ok=True)
    env = child_env(os.environ)
    env.update({"PVIZ_ANALYZER_PARENT_PID": str(os.getpid()), "PVIZ_ANALYZER_JOB_ID": str(job_id),
                "PYTHONUNBUFFERED": "1"})
    if JAVA_TOOL_OPTIONS and "JAVA_TOOL_OPTIONS" not in env:
        env["JAVA_TOOL_OPTIONS"] = JAVA_TOOL_OPTIONS
    if timeout_s is not None:
        # The engine bounds its own helper timeouts by the time left (engine patch 0008: the
        # Ruby extractor); the group is still stopped here at the deadline, whatever the engine does.
        env[DEADLINE_ENV] = f"{time.time() + float(timeout_s):.0f}"
    oom_before = oom_kill_count()
    subreaper = _prctl(_PR_SET_CHILD_SUBREAPER, 1)
    try:
        proc = subprocess.Popen(argv or _child_argv(Path(repo_path), str(job_id), result_path),
                                cwd=str(BACKEND_ROOT), env=env, stdin=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, close_fds=True, start_new_session=True)
    except OSError as e:
        if subreaper:
            _prctl(_PR_SET_CHILD_SUBREAPER, 0)
        raise AnalyzerProcessError("start_failed", f"could not start the analyzer process: {e!r}") from None

    child = _Child(proc)
    tail = _StderrTail(proc.stderr)
    tail.start()
    _write_state(state_path, {"pid": child.pid, "pgid": child.pid, "start_ticks": process_start_ticks(child.pid),
                              "job_id": str(job_id), "supervisor_pid": os.getpid(), "oom_kill_before": oom_before})
    print(f"[ANALYZER] Child pid {child.pid} (process group {child.pid}) started for job {job_id}")
    started = time.monotonic()
    next_check = started
    stop: Optional[StopTimings] = None
    survivors = 0
    try:
        while not child.exited():
            now = time.monotonic()
            reason = None
            if timeout_s is not None and now - started > timeout_s:
                reason = "timeout"
            elif now >= next_check:
                next_check = now + STOP_CHECK_SECONDS
                reason = should_stop()
            if reason:
                stop = stop_group(child, reason)
                break
            time.sleep(POLL_SECONDS)
        survivors = _kill_leftovers(child)
    finally:
        # also on an exception in the loop (e.g. RQ's job timeout): nothing of the group survives
        if not child.reaped and not child.exited():
            stop = stop or stop_group(child, "supervisor_exception", grace=0)
        elif not child.reaped and group_members(child.pid):
            survivors += _kill_leftovers(child)
        rc = child.reap()
        _reap_orphans(child.pid)
        tail.join(timeout=5)
        if subreaper:
            _prctl(_PR_SET_CHILD_SUBREAPER, 0)
        state_path.unlink(missing_ok=True)

    elapsed = round(time.monotonic() - started, 1)
    if stop is not None:
        print(f"[ANALYZER] Child {child.pid} stopped ({stop.reason}) after {elapsed}s: {dataclasses.asdict(stop)}")
        if on_stop:
            on_stop(stop)
        raise AnalyzerStopped(stop.reason, stop)
    if survivors:
        print(f"[ANALYZER] Child {child.pid}: {survivors} leftover helper process(es) of its group killed")
    print(f"[ANALYZER] Child {child.pid} exited rc={rc} after {elapsed}s")
    return _collect(rc, result_path, tail.text(), oom_before)


def _collect(rc: Optional[int], result_path: Path, stderr_tail: str, oom_before: Optional[int]) -> AnalyzerResult:
    report = None
    try:
        report = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as _exc:
        swallowed("services/analyzer_process:_collect", _exc)
        pass
    msg = (report or {}).get("error", {}).get("message") if isinstance(report, dict) else None
    oom_after = oom_kill_count()
    oom = (oom_after - oom_before) if (oom_after is not None and oom_before is not None) else 0
    sig = -rc if rc is not None and rc < 0 else None
    if oom > 0:
        # The worker container runs one analysis at a time: an OOM kill in the cgroup while the
        # child ran hit the child or one of its helpers (rubyextract, a JVM parser, goextract).
        # Whatever the child did next (died, failed, or finished without that helper's output),
        # the memory limit is the cause, and nothing produced under it is published.
        how = f"signal {sig}" if sig else f"exit status {rc}"
        raise AnalyzerProcessError("oom_killed", f"the container's memory limit killed a process of the analyzer "
                                   f"({oom} OOM kill(s); the analyzer ended with {how})",
                                   returncode=rc, signal_no=sig, stderr_tail=stderr_tail, oom_kills=oom)
    if rc == 0 and isinstance(report, dict) and isinstance(report.get("result"), dict):
        return AnalyzerResult(**report["result"])
    if rc == EXIT_ANALYZER_ERROR and isinstance(report, dict) and report.get("error"):
        err = report["error"]
        raise AnalyzerFailure(returncode=int(err.get("returncode") or 1), message=str(err.get("message") or ""))
    if sig is not None:
        raise AnalyzerProcessError("killed", f"the analyzer was killed by signal {sig}", returncode=rc,
                                   signal_no=sig, stderr_tail=stderr_tail)
    if rc == EXIT_STARTUP:
        raise AnalyzerProcessError("start_failed", msg or "the analyzer process failed at start-up",
                                   returncode=rc, stderr_tail=stderr_tail)
    if rc == 0:
        raise AnalyzerProcessError("no_result", "the analyzer exited without a result", returncode=rc,
                                   stderr_tail=stderr_tail)
    raise AnalyzerProcessError("crashed", msg or f"the analyzer exited with status {rc}", returncode=rc,
                               stderr_tail=stderr_tail)


# ------------------------------------------------------------------ cleanup after a lost work-horse

def stop_recorded_group(job_id: str) -> Optional[dict]:
    """Called by the RQ main process when a work-horse died: stop the analyzer group that the
    work-horse recorded for job_id, if its leader is still the recorded process (pid and start
    time) or the group still has members. Returns what was done, or None."""
    path = job_work_root(job_id) / STATE_FILE
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as _exc:
        swallowed("services/analyzer_process:stop_recorded_group", _exc)
        return None
    pgid = int(state.get("pgid") or 0)
    if pgid <= 1 or str(state.get("job_id")) != str(job_id):
        return None
    leader_same = process_start_ticks(pgid) == state.get("start_ticks")
    members = group_members(pgid)
    if not members or (pgid in members and not leader_same):
        path.unlink(missing_ok=True)
        return {"pgid": pgid, "members": 0}
    t0 = time.monotonic()
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 30
    while group_members(pgid) and time.monotonic() < deadline:
        time.sleep(0.05)
    path.unlink(missing_ok=True)
    return {"pgid": pgid, "members": len(members), "seconds": round(time.monotonic() - t0, 3),
            "left": len(group_members(pgid))}


def recorded_oom_baseline(job_id: str) -> Optional[int]:
    try:
        return json.loads((job_work_root(job_id) / STATE_FILE).read_text(encoding="utf-8")).get("oom_kill_before")
    except (OSError, ValueError) as _exc:
        swallowed("services/analyzer_process:recorded_oom_baseline", _exc)
        return None


# ------------------------------------------------------------------ child

def _child_main(args: argparse.Namespace) -> int:
    result = Path(args.result)

    def report(data: dict) -> None:
        tmp = result.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, result)

    try:
        if os.environ.get("PVIZ_ANALYZER_SANDBOX") == "1":
            # REMEDIATION Phase 2 item 1: the child is the main process of its own container
            # (services.sandbox_launcher). There is no supervisor process to die with (the launcher
            # enforces the deadline and removes the container) and no cgroup to share.
            pass
        else:
            _prctl(_PR_SET_PDEATHSIG, signal.SIGKILL)
            if str(os.getppid()) != os.environ.get("PVIZ_ANALYZER_PARENT_PID"):
                return EXIT_STARTUP                     # the supervisor is already gone
            try:
                Path("/proc/self/oom_score_adj").write_text(str(CHILD_OOM_SCORE_ADJ))
            except OSError as _exc:
                swallowed("services/analyzer_process:_child_main", _exc)
                pass
        from services.analyzer import run_pviz_analyzer
    except Exception as e:
        swallowed("services/analyzer_process:_child_main", e)
        report({"error": {"kind": "start_failed", "message": f"{type(e).__name__}: {e}"}})
        return EXIT_STARTUP
    try:
        r = run_pviz_analyzer(repo_path=args.repo, job_id=args.job_id)
    except AnalyzerFailure as e:
        report({"error": {"kind": "analyzer_error", "returncode": e.returncode, "message": e.message}})
        return EXIT_ANALYZER_ERROR
    except BaseException as e:
        report({"error": {"kind": "exception", "message": f"{type(e).__name__}: {e}"}})
        return EXIT_EXCEPTION
    report({"result": dataclasses.asdict(r)})
    return 0


def main(argv: List[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m services.analyzer_process")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("child", help="run the analyzer for one job (started by the supervisor)")
    c.add_argument("--repo", required=True)
    c.add_argument("--job-id", required=True)
    c.add_argument("--result", required=True)
    args = p.parse_args(argv)
    sys.stdout.flush()
    return _child_main(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
