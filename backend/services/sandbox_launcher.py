# SPDX-License-Identifier: AGPL-3.0-only
# services/sandbox_launcher.py
"""
The analyzer sandbox launcher (REMEDIATION Phase 2, item 1; owner decision 2026-11-12: one
container per analysis).

    python -m services.sandbox_launcher            the service (deploy/docker-compose.sandbox.yml)
    python -m services.sandbox_launcher --ping     its health check

Why a separate service. Running each analysis in its own container needs the Docker socket, and
whoever holds the socket controls the host. The analysis worker clones untrusted repositories and
holds the service's credentials, so it must not hold the socket too. This process holds the socket
and NOTHING else: no network (network_mode: none), no credentials (no env_file), a read-only root.
It accepts a handful of fixed requests on a Unix socket that only the worker can reach, and builds
every container ITSELF from its own configuration. A request names a job, two directories of the
scratch volume and a time limit; it cannot choose an image, a command, a mount, a capability, a
network or a user. So a compromised worker can make the launcher do exactly one thing: run the
analyzer on a scratch directory.

The sandbox container (`sandbox_spec`): the backend image running the analyzer child
(`python -m services.analyzer_process child ..`), with
  - no network at all (NetworkMode none);
  - a read-only root, every capability dropped, no-new-privileges, the image's unprivileged user;
  - its own memory, pid (and optionally CPU) limits, so an out-of-memory kill is that job's;
  - only the job's two scratch directories mounted (the clone and the work directory), at the
    paths the worker uses, so the result files need no translation; where the Docker Engine cannot
    mount a sub-path of a volume (API < 1.45) the whole scratch volume is mounted instead;
  - an environment that passes the same credential scrub as the in-process child (child_env),
    re-applied here: whatever the worker sent, nothing that looks like a secret gets in.
It sees no other process (its own pid namespace), so there is no supervisor environment to read,
and has no route to the database, the queue or storage.

Requests (one JSON object per connection, one JSON object back):
  {"op": "ping"}
  {"op": "run",   "job_id", "attempt", "repo", "work_root", "timeout_s", "env": {..}}
  {"op": "probe", "work_root", "targets": [[host, port], ..]}     the isolation self-test
  {"op": "wait",  "name", "seconds"}        -> {"state": "running" | "exited" | "missing", ..}
  {"op": "stop",  "name"}                   kill and remove
  {"op": "remove", "name"}

The launcher, not the worker, enforces the time limit: the deadline is a label on the container
and a janitor kills what outlives it and removes what was left behind, also after a restart of the
launcher or the death of the worker.

Standard library only (the Docker Engine API over its Unix socket with http.client).
"""
from __future__ import annotations

from services.trace import swallowed, warn_swallowed  # trace component (docs/DEBUGGING.md)

import argparse
import http.client
import json
import os
import posixpath
import re
import socket
import socketserver
import sys
import threading
import time
import uuid
from pathlib import PurePosixPath
from typing import Any, Dict, List, Mapping, Optional, Tuple

from services.child_env import child_env

DOCKER_SOCKET = os.getenv("PVIZ_DOCKER_SOCKET", "/var/run/docker.sock")
CONTROL_SOCKET = os.getenv("PVIZ_SANDBOX_CONTROL_SOCKET", "/run/pviz-launcher/control.sock")
LABEL = "pviz.sandbox"
NAME_PREFIX = "pviz-sandbox-"
MIN_SUBPATH_API = (1, 45)              # volume sub-path mounts
MAX_TIMEOUT_S = 4 * 3600
KILL_GRACE_S = float(os.getenv("PVIZ_SANDBOX_KILL_GRACE_S", "30"))   # past the deadline before the janitor kills
EXITED_RETENTION_S = 15 * 60           # an exited sandbox nobody collected is removed after this
JANITOR_INTERVAL_S = 10
MAX_ENV_VARS, MAX_ENV_BYTES = 200, 64 * 1024
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_NAME = re.compile(r"^pviz-sandbox-[0-9a-f-]{36}-(?:\d{1,3}|probe)$")
# Variables that would change what the sandbox process loads or runs, whatever the worker sent.
_ENV_REFUSED = frozenset({"LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "PYTHONPATH", "PYTHONSTARTUP",
                          "PYTHONHOME", "PATH", "HOME", "HOSTNAME", "DOCKER_HOST"})


class Refused(Exception):
    """The request is not one the launcher serves."""


# ------------------------------------------------------------------ configuration

# The runtimes an operator may name for the sandboxes. A fixed list, not a free string: the value goes into the
# container spec the launcher sends to Docker, and a caller can never choose it (it comes from the launcher's own
# environment, not from a request).
SANDBOX_RUNTIMES = ("", "runc", "runsc")


class Config:
    def __init__(self, environ: Mapping[str, str]):
        self.image = (environ.get("PVIZ_SANDBOX_IMAGE") or "").strip()
        self.volume = (environ.get("PVIZ_SANDBOX_SCRATCH_VOLUME") or "").strip()
        self.mount = PurePosixPath((environ.get("PVIZ_SANDBOX_SCRATCH_MOUNT") or "/tmp").strip())
        self.memory = _bytes(environ.get("PVIZ_SANDBOX_MEM_LIMIT") or "1792m")
        self.pids = int(environ.get("PVIZ_SANDBOX_PIDS_LIMIT") or 1024)
        self.cpus = float(environ.get("PVIZ_SANDBOX_CPUS") or 0)
        self.tmpfs_size = (environ.get("PVIZ_SANDBOX_TMPFS_SIZE") or "256m").strip()
        # The container runtime of the sandboxes: empty is the Docker daemon's default (runc, the host kernel);
        # runsc is gVisor, a user-space kernel between the analyzed code's parsers and the host (see SANDBOX_RUNTIMES).
        self.runtime = (environ.get("PVIZ_SANDBOX_RUNTIME") or "").strip()

    def problems(self) -> List[str]:
        out = []
        if not self.image:
            out.append("PVIZ_SANDBOX_IMAGE is not set")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", self.volume or ""):
            out.append("PVIZ_SANDBOX_SCRATCH_VOLUME is not a volume name")
        if not self.mount.is_absolute() or ".." in self.mount.parts or str(self.mount) == "/":
            out.append("PVIZ_SANDBOX_SCRATCH_MOUNT is not an absolute directory below /")
        if self.memory < 64 * 1024 * 1024:
            out.append("PVIZ_SANDBOX_MEM_LIMIT is below 64m")
        if not 16 <= self.pids <= 65536:
            out.append("PVIZ_SANDBOX_PIDS_LIMIT is out of range")
        if self.runtime not in SANDBOX_RUNTIMES:
            out.append("PVIZ_SANDBOX_RUNTIME must be empty, runc or runsc")
        return out


def _bytes(text: str) -> int:
    m = re.fullmatch(r"\s*(\d+)\s*([kmg]?)b?\s*", str(text).lower())
    if not m:
        raise ValueError(f"not a size: {text!r}")
    return int(m.group(1)) * {"": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3}[m.group(2)]


# ------------------------------------------------------------------ request validation (pure)

def _uuid(value: Any) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        raise Refused("job_id is not a UUID") from None


def scratch_subpath(cfg: Config, path: Any, what: str) -> str:
    """`path` relative to the scratch mount; refused unless it is a normalized absolute path
    strictly below it."""
    raw = str(path or "")
    p = PurePosixPath(raw)
    # Compared as WRITTEN: "/tmp//x", "/tmp/./x" and a trailing slash are refused, not repaired.
    if not p.is_absolute() or ".." in p.parts or "\x00" in raw or raw != posixpath.normpath(raw) or raw != str(p):
        raise Refused(f"{what} is not a normalized absolute path")
    try:
        rel = p.relative_to(cfg.mount)
    except ValueError:
        raise Refused(f"{what} is not below the scratch mount {cfg.mount}") from None
    if not rel.parts:
        raise Refused(f"{what} is the scratch mount itself")
    return str(rel)


def clean_env(env: Any) -> Dict[str, str]:
    """The worker's (already scrubbed) environment for the sandbox, scrubbed again."""
    if env is None:
        return {}
    if not isinstance(env, Mapping) or len(env) > MAX_ENV_VARS:
        raise Refused("env is not a mapping of at most 200 variables")
    out: Dict[str, str] = {}
    for k, v in env.items():
        if not isinstance(k, str) or not isinstance(v, str) or not _ENV_NAME.match(k) or "\x00" in v:
            raise Refused("env has a name or value that is not a plain string")
        if k.upper() in _ENV_REFUSED:
            continue
        out[k] = v
    out = child_env(out)                           # nothing that looks like a credential or a service address
    if sum(len(k) + len(v) for k, v in out.items()) > MAX_ENV_BYTES:
        raise Refused("env is larger than 64 KiB")
    return out


def sandbox_name(job_id: str, attempt: Any) -> str:
    try:
        n = int(attempt)
    except (TypeError, ValueError):
        raise Refused("attempt is not a number") from None
    if not 0 <= n <= 999:
        raise Refused("attempt is out of range")
    return f"{NAME_PREFIX}{job_id}-{n}"


def sandbox_spec(cfg: Config, *, name: str, job_id: str, cmd: List[str], env: Mapping[str, str],
                 mounts: List[Tuple[str, str]], deadline: float, subpath_ok: bool) -> Dict[str, Any]:
    """The Docker Engine `containers/create` body. Everything that decides what the container can
    reach is fixed here; `cmd`, `env` and `mounts` are built by this module from validated input.
    `mounts` are (path in the container, sub-path of the scratch volume)."""
    host: Dict[str, Any] = {
        "NetworkMode": "none",
        "ReadonlyRootfs": True,
        "CapDrop": ["ALL"],
        "SecurityOpt": ["no-new-privileges:true"],
        "Privileged": False,
        "PidsLimit": cfg.pids,
        "Memory": cfg.memory,
        "MemorySwap": cfg.memory,              # no swap beyond the limit
        "Init": True,                          # reaps the helpers the analyzer starts
        "AutoRemove": False,                   # the exit state (OOMKilled) is read before removal
        "RestartPolicy": {"Name": "no"},
        "LogConfig": {"Type": "json-file", "Config": {"max-size": "5m", "max-file": "1"}},
    }
    if cfg.cpus > 0:
        host["NanoCpus"] = int(cfg.cpus * 1e9)
    if cfg.runtime:
        host["Runtime"] = cfg.runtime
    if subpath_ok:
        host["Tmpfs"] = {str(cfg.mount): f"rw,nosuid,nodev,size={cfg.tmpfs_size},mode=1777"}
        host["Mounts"] = [{"Type": "volume", "Source": cfg.volume, "Target": target,
                           "VolumeOptions": {"Subpath": sub}} for target, sub in mounts]
    else:
        host["Mounts"] = [{"Type": "volume", "Source": cfg.volume, "Target": str(cfg.mount)}]
    return {
        "Image": cfg.image,
        "Cmd": list(cmd),
        "WorkingDir": "/app",
        "Env": [f"{k}={v}" for k, v in sorted(env.items())],
        "Labels": {LABEL: "1", f"{LABEL}.job": job_id, f"{LABEL}.deadline": str(int(deadline))},
        "NetworkDisabled": True,
        "AttachStdin": False, "OpenStdin": False, "Tty": False,
        "StopTimeout": 5,
        "HostConfig": host,
    }


def run_request(cfg: Config, req: Mapping[str, Any], *, now: float, subpath_ok: bool) -> Tuple[str, Dict[str, Any]]:
    job_id = _uuid(req.get("job_id"))
    name = sandbox_name(job_id, req.get("attempt"))
    repo_sub = scratch_subpath(cfg, req.get("repo"), "repo")
    work_sub = scratch_subpath(cfg, req.get("work_root"), "work_root")
    if PurePosixPath(work_sub).name != job_id:
        raise Refused("work_root does not end in the job id")
    if repo_sub == work_sub or repo_sub.startswith(work_sub + "/") or work_sub.startswith(repo_sub + "/"):
        raise Refused("repo and work_root overlap")
    try:
        timeout_s = float(req.get("timeout_s"))  # type: ignore[arg-type]  # None -> TypeError, refused below
    except (TypeError, ValueError):
        raise Refused("timeout_s is not a number") from None
    if not 1 <= timeout_s <= MAX_TIMEOUT_S:
        raise Refused("timeout_s is out of range")
    repo, work = str(cfg.mount / repo_sub), str(cfg.mount / work_sub)
    env = clean_env(req.get("env"))
    env.update({"PVIZ_ANALYZER_SANDBOX": "1", "PVIZ_ANALYZER_JOB_ID": job_id, "PYTHONUNBUFFERED": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                # the container's own memory limit, for the engine's optional helpers (the TypeScript oracle sizes its heap by it)
                "PVIZ_ANALYZER_MEM_LIMIT_MB": str(cfg.memory // (1 << 20))})
    cmd = ["python", "-m", "services.analyzer_process", "child", "--repo", repo, "--job-id", job_id,
           "--result", f"{work}/analyzer_result.json"]
    return name, sandbox_spec(cfg, name=name, job_id=job_id, cmd=cmd, env=env,
                              mounts=[(repo, repo_sub), (work, work_sub)],
                              deadline=now + timeout_s, subpath_ok=subpath_ok)


def probe_request(cfg: Config, req: Mapping[str, Any], *, now: float, subpath_ok: bool) -> Tuple[str, Dict[str, Any]]:
    work_sub = scratch_subpath(cfg, req.get("work_root"), "work_root")
    probe_id = _uuid(PurePosixPath(work_sub).name)
    targets = req.get("targets") or []
    if not isinstance(targets, list) or len(targets) > 16:
        raise Refused("targets is not a short list")
    args: List[str] = []
    for t in targets:
        if (not isinstance(t, (list, tuple)) or len(t) != 2 or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,253}", str(t[0]))
                or not str(t[1]).isdigit() or not 0 < int(t[1]) < 65536):
            raise Refused("a target is not [host, port]")
        args += ["--target", f"{t[0]}:{int(t[1])}"]
    work = str(cfg.mount / work_sub)
    name = f"{NAME_PREFIX}{probe_id}-probe"
    cmd = ["python", "-m", "services.sandbox_probe", "--work", work, *args]
    env = {"PVIZ_ANALYZER_SANDBOX": "1", "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    if cfg.runtime:
        env["PVIZ_SANDBOX_EXPECT_RUNTIME"] = cfg.runtime        # the probe checks it from inside (services.sandbox_probe)
    return name, sandbox_spec(cfg, name=name, job_id=probe_id, cmd=cmd, env=env, mounts=[(work, work_sub)],
                              deadline=now + 120, subpath_ok=subpath_ok)


def checked_name(value: Any) -> str:
    if not isinstance(value, str) or not _NAME.match(value):
        raise Refused("not a sandbox name")
    return value


# ------------------------------------------------------------------ Docker Engine API

class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._path)
        self.sock = s


class DockerError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"docker {status}: {message}")
        self.status = status


class Docker:
    """The few Engine API calls the launcher needs."""

    def __init__(self, socket_path: str = DOCKER_SOCKET):
        self.socket_path = socket_path
        self._version: Optional[Tuple[int, int]] = None

    def _call(self, method: str, path: str, body: Any = None, *, timeout: float = 30, raw: bool = False):
        conn = _UnixHTTPConnection(self.socket_path, timeout)
        try:
            data = json.dumps(body).encode() if body is not None else None
            conn.request(method, path, body=data, headers={"Content-Type": "application/json"} if data else {})
            resp = conn.getresponse()
            payload = resp.read()
        finally:
            conn.close()
        if resp.status >= 400:
            try:
                msg = json.loads(payload).get("message", "")
            except Exception as _exc:
                swallowed("services/sandbox_launcher:_call", _exc)
                msg = payload[:200].decode("utf-8", "replace")
            raise DockerError(resp.status, msg)
        if raw:
            return payload
        return json.loads(payload) if payload.strip() else None

    def api_version(self) -> Tuple[int, int]:
        if self._version is None:
            v = str((self._call("GET", "/version") or {}).get("ApiVersion") or "0.0").split(".")
            self._version = (int(v[0]), int(v[1]) if len(v) > 1 else 0)
        return self._version

    def create(self, name: str, spec: Mapping[str, Any]) -> str:
        return self._call("POST", f"/containers/create?name={name}", spec)["Id"]

    def start(self, name: str) -> None:
        self._call("POST", f"/containers/{name}/start")

    def inspect(self, name: str) -> Optional[Dict[str, Any]]:
        try:
            return self._call("GET", f"/containers/{name}/json")
        except DockerError as e:
            if e.status == 404:
                return None
            raise

    def kill(self, name: str) -> None:
        try:
            self._call("POST", f"/containers/{name}/kill")
        except DockerError as e:
            if e.status not in (404, 409):       # gone, or not running
                raise

    def remove(self, name: str) -> None:
        try:
            self._call("DELETE", f"/containers/{name}?force=1&v=1")
        except DockerError as e:
            if e.status not in (404, 409):
                raise

    def logs_tail(self, name: str, lines: int = 200) -> str:
        try:
            raw = self._call("GET", f"/containers/{name}/logs?stdout=1&stderr=1&tail={int(lines)}", raw=True)
        except DockerError:
            return ""
        return demux(raw)

    def sandboxes(self) -> List[Dict[str, Any]]:
        flt = json.dumps({"label": [f"{LABEL}=1"]})
        from urllib.parse import quote
        return self._call("GET", f"/containers/json?all=1&filters={quote(flt)}") or []

    def image_present(self, image: str) -> bool:
        try:
            self._call("GET", f"/images/{image}/json")
            return True
        except DockerError:
            return False


def demux(raw: bytes) -> str:
    """Docker's multiplexed log stream (8-byte frame headers) as text; raw text is passed through."""
    out, i = [], 0
    while i + 8 <= len(raw) and raw[i] in (0, 1, 2) and raw[i + 1:i + 4] == b"\x00\x00\x00":
        n = int.from_bytes(raw[i + 4:i + 8], "big")
        out.append(raw[i + 8:i + 8 + n])
        i += 8 + n
    if not out:
        return raw.decode("utf-8", "replace")
    return b"".join(out).decode("utf-8", "replace")


# ------------------------------------------------------------------ the service

class Launcher:
    def __init__(self, cfg: Config, docker: Docker):
        self.cfg, self.docker = cfg, docker
        self._lock = threading.Lock()

    def subpath_ok(self) -> bool:
        return self.docker.api_version() >= MIN_SUBPATH_API

    def handle(self, req: Mapping[str, Any]) -> Dict[str, Any]:
        op = req.get("op")
        if op == "ping":
            return {"ok": True, "api": ".".join(map(str, self.docker.api_version())), "subpath": self.subpath_ok(),
                    "image_present": self.docker.image_present(self.cfg.image)}
        if op in ("run", "probe"):
            build = run_request if op == "run" else probe_request
            name, spec = build(self.cfg, req, now=time.time(), subpath_ok=self.subpath_ok())
            with self._lock:
                self.docker.remove(name)                 # a leftover of an earlier, dead attempt
                self.docker.create(name, spec)
                self.docker.start(name)
            return {"ok": True, "name": name}
        if op == "wait":
            return self.wait(checked_name(req.get("name")), float(req.get("seconds") or 0))
        if op == "stop":
            name = checked_name(req.get("name"))
            self.docker.kill(name)
            self.docker.remove(name)
            return {"ok": True}
        if op == "remove":
            self.docker.remove(checked_name(req.get("name")))
            return {"ok": True}
        raise Refused("unknown op")

    def wait(self, name: str, seconds: float) -> Dict[str, Any]:
        end = time.monotonic() + max(0.0, min(seconds, 30.0))
        while True:
            info = self.docker.inspect(name)
            if info is None:
                return {"ok": True, "state": "missing"}
            state = info.get("State") or {}
            if not state.get("Running") and state.get("Status") in ("exited", "dead"):
                return {"ok": True, "state": "exited", "exit_code": int(state.get("ExitCode") or 0),
                        "oom_killed": bool(state.get("OOMKilled")), "error": str(state.get("Error") or ""),
                        "log_tail": self.docker.logs_tail(name)[-16 * 1024:]}
            if time.monotonic() >= end:
                return {"ok": True, "state": "running"}
            time.sleep(0.25)

    def janitor_pass(self, now: Optional[float] = None) -> Dict[str, int]:
        """Kill sandboxes past their deadline; remove exited ones nobody collected."""
        now = time.time() if now is None else now
        done = {"killed": 0, "removed": 0}
        for c in self.docker.sandboxes():
            name = (c.get("Names") or ["/?"])[0].lstrip("/")
            if not _NAME.match(name):
                continue
            labels = c.get("Labels") or {}
            try:
                deadline = float(labels.get(f"{LABEL}.deadline") or 0)
            except ValueError as _exc:
                swallowed("services/sandbox_launcher:janitor_pass", _exc)
                deadline = 0.0
            if c.get("State") == "running":
                if now > deadline + KILL_GRACE_S:
                    # nobody stopped it in time (its worker is gone): there is nobody to collect it either
                    self.docker.kill(name)
                    self.docker.remove(name)
                    done["killed"] += 1
            elif now > deadline + EXITED_RETENTION_S:
                self.docker.remove(name)
                done["removed"] += 1
        return done


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.connection.settimeout(60)
        try:
            line = self.rfile.readline(256 * 1024)
            req = json.loads(line)
            if not isinstance(req, dict):
                raise Refused("not an object")
            resp = self.server.launcher.handle(req)     # type: ignore[attr-defined]
        except Refused as e:
            swallowed("services/sandbox_launcher:handle", e)
            resp = {"ok": False, "refused": str(e)}
        except DockerError as e:
            swallowed("services/sandbox_launcher:handle", e)
            resp = {"ok": False, "error": str(e)[:300]}
        except Exception as e:
            warn_swallowed("services/sandbox_launcher:handle", e)
            resp = {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}
        try:
            self.wfile.write(json.dumps(resp).encode() + b"\n")
        except OSError as _exc:
            swallowed("services/sandbox_launcher:handle", _exc)
            pass


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def request(op: Mapping[str, Any], *, path: str = CONTROL_SOCKET, timeout: float = 60) -> Dict[str, Any]:
    """One request to the launcher (used by the worker and by --ping)."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
        s.sendall(json.dumps(op).encode() + b"\n")
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    finally:
        s.close()
    return json.loads(buf)


def serve(cfg: Config, docker: Docker, path: str = CONTROL_SOCKET) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        os.unlink(path)
    except FileNotFoundError as _exc:
        swallowed("services/sandbox_launcher:serve", _exc)
        pass
    server = _Server(path, _Handler)
    # Reachable by the worker's unprivileged user; the socket's directory is a volume that only
    # the worker and this service mount (the sandbox never does).
    os.chmod(path, 0o666)
    server.launcher = launcher = Launcher(cfg, docker)   # type: ignore[attr-defined]

    def janitor() -> None:
        while True:
            try:
                done = launcher.janitor_pass()
                if any(done.values()):
                    print(f"[LAUNCHER] janitor: {done}", flush=True)
            except Exception as e:
                print(f"[LAUNCHER] janitor failed: {type(e).__name__}: {e}", flush=True)
            time.sleep(JANITOR_INTERVAL_S)

    threading.Thread(target=janitor, name="janitor", daemon=True).start()
    print(f"[LAUNCHER] serving on {path}; image={cfg.image} volume={cfg.volume} mount={cfg.mount} "
          f"memory={cfg.memory} pids={cfg.pids} docker_api={docker.api_version()} subpath={launcher.subpath_ok()}",
          flush=True)
    server.serve_forever()


def main(argv: List[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m services.sandbox_launcher")
    p.add_argument("--ping", action="store_true")
    a = p.parse_args(argv)
    if a.ping:
        try:
            r = request({"op": "ping"}, timeout=10)
        except Exception as e:
            print(f"unhealthy: {type(e).__name__}: {e}")
            return 1
        ok = bool(r.get("ok") and r.get("image_present"))
        print(("healthy: " if ok else "unhealthy: ") + json.dumps(r))
        return 0 if ok else 1
    cfg = Config(os.environ)
    problems = cfg.problems()
    leaked = sorted(k for k in os.environ if k not in child_env(os.environ))
    if leaked:
        problems.append(f"the launcher's environment holds credentials or service addresses: {', '.join(leaked)}")
    if problems:
        for msg in problems:
            print(f"[LAUNCHER] FATAL: {msg}", file=sys.stderr)
        return 78
    serve(cfg, Docker())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
