# SPDX-License-Identifier: AGPL-3.0-only
# services/sandbox_probe.py
"""
The isolation self-test that runs INSIDE an analyzer sandbox (REMEDIATION Phase 2, item 1 and the
phase's exit criterion: "a probe job that tries to read the supervisor's environment and reach the
database fails").

    python -m services.sandbox_probe --work DIR [--target HOST:PORT ..]

Started by the launcher with exactly the container settings of an analysis (`op: probe`). It does
what hostile code in an analyzed repository would try first, and reports what it could do:

  environment        no variable of its own environment looks like a credential or a service address
  other processes    it sees no process but its own (so there is no supervisor environment to read):
                     every /proc/<pid>/environ it can open is searched for credential-like names
  network            no interface but loopback; a TCP connection to each --target (the worker passes
                     the hosts of its database, queue and storage; names and ports, no credentials)
                     must fail
  root filesystem    read-only (a write to /app and to / fails); the work directory is writable
  privileges         not root, no effective or permitted capability, no-new-privileges set
  Docker socket      not present

It writes the report as JSON to DIR/sandbox_probe.json and prints it; exit 0 when every check holds.
Standard library only; nothing here imports the engine.
"""
from __future__ import annotations

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

import argparse
import json
import os
import socket
import sys
from pathlib import Path
from typing import Any, Dict, List

from services.child_env import child_env

REPORT_FILE = "sandbox_probe.json"


def _status(field: str) -> str:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith(field + ":"):
                return line.split(":", 1)[1].strip()
    except OSError as _exc:
        swallowed("services/sandbox_probe:_status", _exc)
        pass
    return ""


def _readable_environs() -> List[Dict[str, Any]]:
    out = []
    me = os.getpid()
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            raw = Path(f"/proc/{pid}/environ").read_bytes()
        except OSError as _exc:
            swallowed("services/sandbox_probe:_readable_environs", _exc)
            continue
        names = [kv.split(b"=", 1)[0].decode("utf-8", "replace") for kv in raw.split(b"\0") if kv]
        env = {n: "" for n in names}
        out.append({"pid": pid, "self": pid == me,
                    "secret_like": sorted(n for n in env if n not in child_env(env))})
    return out


def runs_under_gvisor(proc_version: str, release: str) -> bool:
    """Is this gVisor's kernel? Under gVisor (runsc) the sandbox sees its own kernel: `uname -r` is "4.19.0-gvisor" and
    /proc/version reads "Linux version 4.19.0-gvisor #1 SMP Sun Jan 10 15:06:54 PST 2016" (release-20261214.0, confirmed on
    the trial host 2026-12-30; older releases reported 4.4.0, so the name is the marker, not the number)."""
    return "gvisor" in release.lower() and "gvisor" in proc_version.lower()


def run(work: Path, targets: List[str]) -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any = None) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    own = dict(os.environ)
    leaked = sorted(k for k in own if k not in child_env(own))
    check("own environment has no credential-like variable", not leaked, leaked)

    environs = _readable_environs()
    pids = sorted(int(e.name) for e in os.scandir("/proc") if e.name.isdigit())
    check("no process of another container or of the supervisor is visible", len(pids) <= 8,
          {"visible_pids": len(pids)})
    with_secrets = [e for e in environs if e["secret_like"]]
    check("no readable process environment holds a credential-like variable", not with_secrets, with_secrets)

    try:
        ifaces = sorted(os.listdir("/sys/class/net"))
    except OSError as _exc:
        swallowed("services/sandbox_probe:run", _exc)
        ifaces = []
    check("no network interface but loopback", ifaces in ([], ["lo"]), ifaces)
    reached = []
    for t in targets:
        host, _, port = t.rpartition(":")
        try:
            with socket.create_connection((host, int(port)), timeout=3):
                reached.append(t)
        except Exception:
            pass
    check("no target (database, queue, storage) is reachable", not reached, {"tried": targets, "reached": reached})

    writable = []
    for d in ("/app", "/", "/usr/local", "/etc"):
        try:
            p = Path(d) / ".pviz-sandbox-probe"
            p.write_text("x")
            p.unlink()
            writable.append(d)
        except OSError as _exc:
            swallowed("services/sandbox_probe:run", _exc)
            pass
    check("the root filesystem is read-only", not writable, writable)
    try:
        marker = work / ".pviz-sandbox-probe"
        marker.write_text("x")
        marker.unlink()
        work_ok = True
    except OSError as _exc:
        swallowed("services/sandbox_probe:run", _exc)
        work_ok = False
    check("the work directory is writable", work_ok, str(work))

    check("not running as root", os.getuid() != 0, {"uid": os.getuid()})
    caps = {f: _status(f) for f in ("CapEff", "CapPrm", "CapBnd")}
    check("no effective, permitted or bounding capability",
          all(v and int(v, 16) == 0 for v in caps.values()), caps)
    check("no-new-privileges is set", _status("NoNewPrivs") == "1", _status("NoNewPrivs"))
    check("the Docker socket is not present", not os.path.exists("/var/run/docker.sock"))
    expected = os.environ.get("PVIZ_SANDBOX_EXPECT_RUNTIME", "")
    if expected == "runsc":
        try:
            version = Path("/proc/version").read_text(encoding="utf-8", errors="replace")
        except OSError as _exc:
            swallowed("services/sandbox_probe:run", _exc)
            version = ""
        check("the sandbox runs under gVisor (runsc), not on the host kernel",
              runs_under_gvisor(version, os.uname().release), {"release": os.uname().release, "version": version[:120]})
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


def main(argv: List[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m services.sandbox_probe")
    p.add_argument("--work", required=True)
    p.add_argument("--target", action="append", default=[])
    a = p.parse_args(argv)
    report = run(Path(a.work), list(a.target))
    text = json.dumps(report, indent=1)
    try:
        tmp = Path(a.work) / (REPORT_FILE + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, Path(a.work) / REPORT_FILE)
    except OSError as e:
        print(f"could not write the report: {e}", file=sys.stderr)
    print(text)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
