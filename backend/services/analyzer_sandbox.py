# SPDX-License-Identifier: AGPL-3.0-only
# services/analyzer_sandbox.py
"""
The analyzer in its own CONTAINER, one per analysis (REMEDIATION Phase 2, item 1). The worker's
side of services/sandbox_launcher.py; the same contract as services.analyzer_process:

    run_analyzer_in_sandbox(repo_path=..., job_id=..., should_stop=..., timeout_s=...)
        -> AnalyzerResult (file paths only)
    raises AnalyzerStopped (cancel / fence / deadline; the container is gone when it is raised),
           AnalyzerProcessError (abnormal end) or AnalyzerFailure (the engine failed)

Selected with PVIZ_ANALYZER_ISOLATION=container (deploy/docker-compose.sandbox.yml); the default
`process` is services.analyzer_process.run_analyzer_isolated, unchanged.

What differs from the in-process child:
  * the analyzer runs in a container the launcher builds: no network, no credentials, a read-only
    root, no capability, its own pid namespace and its own memory / pid limits. It cannot read this
    process's environment (it cannot see this process) and has no route to the database, the queue
    or storage;
  * an out-of-memory kill is the sandbox container's own (Docker's OOMKilled), not a counter of the
    worker's cgroup shared with everything else the worker does;
  * the time limit is enforced by the launcher too: if this process dies, the sandbox is killed at
    its deadline and removed, with nobody left to ask.

`verify_sandbox_or_exit` is the worker's start-up guard in container mode: it runs the isolation
self-test (services.sandbox_probe) through the launcher and refuses to take jobs (exit 78) unless
every check holds. There is no fallback to the in-process child: a worker told to isolate that
cannot is not allowed to analyze.
"""
from __future__ import annotations

from services.trace import swallowed, warn_swallowed  # trace component (docs/DEBUGGING.md)

import json
import os
import shutil
import sys
import time
import uuid
from pathlib import Path
from typing import Callable, Dict, List, Optional
from urllib.parse import urlsplit

from services.analyzer import AnalyzerFailure, AnalyzerResult, job_work_root
from services.analyzer_process import (
    DEADLINE_ENV,
    EXIT_ANALYZER_ERROR,
    EXIT_STARTUP,
    JAVA_TOOL_OPTIONS,
    RESULT_FILE,
    STOP_CHECK_SECONDS,
    AnalyzerProcessError,
    AnalyzerStopped,
    StopTimings,
    _write_state,
)
from services.child_env import child_env
from services.sandbox_launcher import CONTROL_SOCKET, request

SANDBOX_STATE_FILE = "analyzer_sandbox.json"
WAIT_SECONDS = float(os.getenv("PVIZ_SANDBOX_WAIT_SECONDS", "2"))
PROBE_REPORT = "sandbox_probe.json"


def isolation_mode(environ=os.environ) -> str:
    mode = (environ.get("PVIZ_ANALYZER_ISOLATION") or "process").strip().lower()
    if mode not in ("process", "container"):
        raise RuntimeError(f"PVIZ_ANALYZER_ISOLATION must be process or container, not {mode!r}")
    return mode


def _launcher(op: Dict, *, timeout: float = 60) -> Dict:
    try:
        resp = request(op, timeout=timeout)
    except Exception as e:
        raise AnalyzerProcessError("start_failed", f"the sandbox launcher is not reachable on {CONTROL_SOCKET}: "
                                   f"{type(e).__name__}: {e}") from None
    if not resp.get("ok"):
        why = resp.get("refused") or resp.get("error") or "no reason given"
        raise AnalyzerProcessError("start_failed", f"the sandbox launcher answered {op.get('op')}: {why}")
    return resp


def _stop(name: str) -> None:
    try:
        request({"op": "stop", "name": name}, timeout=60)
    except Exception as e:      # the launcher's janitor kills it at the deadline
        print(f"[ANALYZER] could not stop sandbox {name}: {type(e).__name__}: {e}", file=sys.stderr)


def run_analyzer_in_sandbox(*, repo_path: str | Path, job_id: str,
                            should_stop: Callable[[], Optional[str]] = lambda: None,
                            timeout_s: Optional[float] = None, attempt: int = 0,
                            on_stop: Optional[Callable[[StopTimings], None]] = None) -> AnalyzerResult:
    root = job_work_root(job_id)
    root.mkdir(parents=True, exist_ok=True)
    result_path, state_path = root / RESULT_FILE, root / SANDBOX_STATE_FILE
    result_path.unlink(missing_ok=True)
    env = child_env(os.environ)
    if JAVA_TOOL_OPTIONS and "JAVA_TOOL_OPTIONS" not in env:
        env["JAVA_TOOL_OPTIONS"] = JAVA_TOOL_OPTIONS
    limit = float(timeout_s) if timeout_s is not None else 3600.0
    env[DEADLINE_ENV] = f"{time.time() + limit:.0f}"
    started = time.monotonic()
    resp = _launcher({"op": "run", "job_id": str(job_id), "attempt": int(attempt), "repo": str(Path(repo_path)),
                      "work_root": str(root), "timeout_s": limit + 15, "env": env})
    name = str(resp["name"])
    _write_state(state_path, {"sandbox": name, "job_id": str(job_id)})
    print(f"[ANALYZER] Sandbox {name} started for job {job_id}")
    next_check = started
    stop: Optional[StopTimings] = None
    done: Optional[Dict] = None
    try:
        while done is None:
            now = time.monotonic()
            reason = None
            if now - started > limit:
                reason = "timeout"
            elif now >= next_check:
                next_check = now + STOP_CHECK_SECONDS
                reason = should_stop()
            if reason:
                t0 = time.monotonic()
                _stop(name)
                gone = round(time.monotonic() - t0, 3)
                stop = StopTimings(reason=reason, kill_sent=0.0, leader_exited=gone, group_empty=gone)
                break
            r = _launcher({"op": "wait", "name": name, "seconds": WAIT_SECONDS}, timeout=WAIT_SECONDS + 60)
            if r.get("state") == "exited":
                done = r
            elif r.get("state") == "missing":
                raise AnalyzerProcessError("killed", "the sandbox container disappeared (removed by the launcher "
                                           "at its deadline, or by an operator)")
    finally:
        if done is None and stop is None:        # an exception in the loop (e.g. RQ's job timeout)
            _stop(name)
        state_path.unlink(missing_ok=True)

    elapsed = round(time.monotonic() - started, 1)
    if stop is not None:
        print(f"[ANALYZER] Sandbox {name} stopped ({stop.reason}) after {elapsed}s")
        if on_stop:
            on_stop(stop)
        raise AnalyzerStopped(stop.reason, stop)
    try:
        request({"op": "remove", "name": name}, timeout=60)
    except Exception as _exc:
        warn_swallowed("services/analyzer_sandbox:run_analyzer_in_sandbox", _exc)
        pass
    done = done or {}
    rc = int(done.get("exit_code") or 0)
    print(f"[ANALYZER] Sandbox {name} exited rc={rc} oom_killed={bool(done.get('oom_killed'))} after {elapsed}s")
    return _collect(rc, result_path, str(done.get("log_tail") or ""), bool(done.get("oom_killed")))


def _collect(rc: int, result_path: Path, log_tail: str, oom_killed: bool) -> AnalyzerResult:
    """services.analyzer_process._collect for a container exit: the OOM evidence is the sandbox's
    own OOMKilled flag, and a signal shows as exit status 128 + n."""
    report = None
    try:
        report = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as _exc:
        swallowed("services/analyzer_sandbox:_collect", _exc)
        pass
    msg = (report or {}).get("error", {}).get("message") if isinstance(report, dict) else None
    sig = rc - 128 if 128 < rc < 160 else None
    if oom_killed:
        how = f"signal {sig}" if sig else f"exit status {rc}"
        raise AnalyzerProcessError("oom_killed", "the sandbox's memory limit killed a process of the analyzer "
                                   f"(the analyzer ended with {how})", returncode=rc, signal_no=sig,
                                   stderr_tail=log_tail, oom_kills=1)
    if rc == 0 and isinstance(report, dict) and isinstance(report.get("result"), dict):
        return AnalyzerResult(**report["result"])
    if rc == EXIT_ANALYZER_ERROR and isinstance(report, dict) and report.get("error"):
        err = report["error"]
        raise AnalyzerFailure(returncode=int(err.get("returncode") or 1), message=str(err.get("message") or ""))
    if sig is not None:
        raise AnalyzerProcessError("killed", f"the analyzer was killed by signal {sig}", returncode=rc,
                                   signal_no=sig, stderr_tail=log_tail)
    if rc == EXIT_STARTUP:
        raise AnalyzerProcessError("start_failed", msg or "the analyzer process failed at start-up",
                                   returncode=rc, stderr_tail=log_tail)
    if rc == 0:
        raise AnalyzerProcessError("no_result", "the analyzer exited without a result", returncode=rc,
                                   stderr_tail=log_tail)
    raise AnalyzerProcessError("crashed", msg or f"the analyzer exited with status {rc}", returncode=rc,
                               stderr_tail=log_tail)


def stop_recorded_sandbox(job_id: str) -> Optional[dict]:
    """Called by the RQ main process when a work-horse died: stop the sandbox it recorded."""
    path = job_work_root(job_id) / SANDBOX_STATE_FILE
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as _exc:
        swallowed("services/analyzer_sandbox:stop_recorded_sandbox", _exc)
        return None
    name = str(state.get("sandbox") or "")
    if not name or str(state.get("job_id")) != str(job_id):
        return None
    _stop(name)
    path.unlink(missing_ok=True)
    return {"sandbox": name}


# ------------------------------------------------------------------ start-up guard

def service_targets(environ=os.environ) -> List[List]:
    """[host, port] of the services this worker talks to (no credentials): what the sandbox must
    not be able to reach."""
    out: List[List] = []
    defaults = {"postgresql": 5432, "postgres": 5432, "redis": 6379, "rediss": 6379, "http": 80, "https": 443}
    for var in ("DATABASE_URL", "REDIS_URL", "VALKEY_URL", "PVIZ_S3_ENDPOINT_INTERNAL"):
        raw = (environ.get(var) or "").strip()
        if not raw:
            continue
        try:
            u = urlsplit(raw)
            host, port = u.hostname, u.port or defaults.get((u.scheme or "").split("+")[0])
        except ValueError as _exc:
            warn_swallowed("services/analyzer_sandbox:service_targets", _exc)
            continue
        if host and port and [host, int(port)] not in out:
            out.append([host, int(port)])
    return out


def run_isolation_probe(*, timeout_s: float = 120) -> dict:
    """Run services.sandbox_probe in a sandbox and return its report ({"ok": .., "checks": [..]})."""
    probe_id = str(uuid.uuid4())
    root = job_work_root(probe_id)
    root.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(root, 0o777)
        resp = _launcher({"op": "probe", "work_root": str(root), "targets": service_targets()})
        name = str(resp["name"])
        end = time.monotonic() + timeout_s
        done = None
        while done is None and time.monotonic() < end:
            r = _launcher({"op": "wait", "name": name, "seconds": 5}, timeout=70)
            if r.get("state") != "running":
                done = r
        try:
            request({"op": "stop", "name": name}, timeout=60)
        except Exception as _exc:
            warn_swallowed("services/analyzer_sandbox:run_isolation_probe", _exc)
            pass
        try:
            report = json.loads((root / PROBE_REPORT).read_text(encoding="utf-8"))
        except (OSError, ValueError) as _exc:
            swallowed("services/analyzer_sandbox:run_isolation_probe", _exc)
            tail = str((done or {}).get("log_tail") or "")[-600:]
            return {"ok": False, "checks": [], "error": f"the probe wrote no report (state "
                    f"{(done or {}).get('state', 'timeout')}, exit {(done or {}).get('exit_code')}): {tail}"}
        if not done or done.get("state") != "exited" or int(done.get("exit_code") or 0) != 0:
            report["ok"] = False
        return report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def verify_sandbox_or_exit(component: str, *, wait_s: float = 120) -> None:
    """Start-up guard of the analysis worker in container mode (exit 78 = refuse to take jobs)."""
    if isolation_mode() != "container":
        return
    deadline = time.monotonic() + wait_s
    last = "?"
    while True:                                   # the launcher may still be starting
        try:
            ping = request({"op": "ping"}, timeout=10)
            if ping.get("ok") and ping.get("image_present"):
                break
            last = json.dumps(ping)
        except Exception as e:
            swallowed("services/analyzer_sandbox:verify_sandbox_or_exit", e)
            last = f"{type(e).__name__}: {e}"
        if time.monotonic() >= deadline:
            print(f"[{component}] FATAL: PVIZ_ANALYZER_ISOLATION=container but the sandbox launcher is not ready "
                  f"({last}); refusing to start.", file=sys.stderr)
            sys.exit(78)
        time.sleep(2)
    try:
        report = run_isolation_probe()
    except Exception as e:
        report = {"ok": False, "checks": [], "error": f"{type(e).__name__}: {e}"}
    if not report.get("ok"):
        print(f"[{component}] FATAL: the analyzer sandbox does not isolate; refusing to start.", file=sys.stderr)
        if report.get("error"):
            print(f"[{component}]   {report['error']}", file=sys.stderr)
        for c in report.get("checks", []):
            if not c.get("ok"):
                print(f"[{component}]   FAILED {c.get('check')}: {json.dumps(c.get('detail'))[:300]}", file=sys.stderr)
        sys.exit(78)
    print(f"[{component}] analyzer sandbox verified: {len(report.get('checks', []))} isolation checks hold "
          f"(docker api {ping.get('api')}, sub-path mounts {ping.get('subpath')})")
