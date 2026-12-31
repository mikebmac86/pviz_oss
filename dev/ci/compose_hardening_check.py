#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/ci/compose_hardening_check.py - the hardening contract of deploy/docker-compose.yml.

    compose_hardening_check.py RESOLVED.json [--readonly] [--sandbox]

RESOLVED.json is `docker compose ... config --format json` of the production compose file (with
--readonly: of the file plus the docker-compose.readonly.yml overlay). Checks, per service
(REMEDIATION Phase 2, item 2):

  every service        cap_drop contains ALL; security_opt has no-new-privileges:true; a pid limit
  caddy                the only capability added back is NET_BIND_SERVICE
  every other service  no capability added back; not privileged; no host network / pid namespace
  api, worker, worker_slice, reconciler, frontend     a health check
  with --readonly      api, worker, worker_slice, reconciler, migrate, frontend have a read-only
                       root and a writable /tmp; the workers' /tmp is a volume, not a tmpfs
  without --readonly   no service is read-only (the overlay is the only switch)
  every shape          the Docker socket is mounted by no service but analyzer_launcher
  with --sandbox       (docker-compose.sandbox.yml, Phase 2 item 1) analyzer_launcher exists, has no
                       network, a read-only root, no env file (no credential), and the socket; the
                       worker is told to isolate and shares its scratch volume at /tmp
  without --sandbox    there is no analyzer_launcher and nobody mounts the Docker socket

Exit 0 when everything holds, 1 with one line per violation. Standard library only.
"""
from __future__ import annotations

import json
import sys

APP = ("api", "worker", "worker_slice", "reconciler", "migrate", "frontend")
HEALTH = ("api", "worker", "worker_slice", "reconciler", "frontend")
WORKERS = ("worker", "worker_slice")


def _pids(svc: dict):
    if svc.get("pids_limit"):
        return svc["pids_limit"]
    return (((svc.get("deploy") or {}).get("resources") or {}).get("limits") or {}).get("pids")


def _tmp_mount(svc: dict):
    """("tmpfs" | "volume" | "bind" | None) for /tmp."""
    for t in svc.get("tmpfs") or ():
        if str(t).split(":", 1)[0] == "/tmp":
            return "tmpfs"
    for v in svc.get("volumes") or ():
        if isinstance(v, dict) and v.get("target") == "/tmp":
            return str(v.get("type") or "volume")
    return None


def _mounts_docker_socket(svc: dict) -> bool:
    return any(isinstance(v, dict) and "docker.sock" in str(v.get("source") or "") for v in svc.get("volumes") or ())


def check_sandbox(services: dict, sandbox: bool) -> list[str]:
    bad: list[str] = []
    holders = sorted(n for n, s in services.items() if _mounts_docker_socket(s))
    launcher = services.get("analyzer_launcher")
    if not sandbox:
        if launcher is not None:
            bad.append("analyzer_launcher: present without the sandbox overlay")
        if holders:
            bad.append(f"the Docker socket is mounted by {holders}")
        return bad
    if launcher is None:
        return ["analyzer_launcher: service missing from the resolved configuration"]
    if holders != ["analyzer_launcher"]:
        bad.append(f"the Docker socket is mounted by {holders}, expected only analyzer_launcher")
    if launcher.get("network_mode") != "none":
        bad.append("analyzer_launcher: has a network")
    if not launcher.get("read_only"):
        bad.append("analyzer_launcher: root filesystem is not read-only")
    env = launcher.get("environment") or {}
    if "PVIZ_CHECK_ENV_FILE" in env:
        bad.append("analyzer_launcher: reads an env file (it must hold no credential)")
    leaked = sorted(k for k in env if any(m in k.upper() for m in ("SECRET", "PASSWORD", "TOKEN", "DATABASE_URL",
                                                                     "REDIS_URL", "AWS_", "JWT_")))
    if leaked:
        bad.append(f"analyzer_launcher: credential-like variables {leaked}")
    if not env.get("PVIZ_SANDBOX_IMAGE") or not env.get("PVIZ_SANDBOX_SCRATCH_VOLUME"):
        bad.append("analyzer_launcher: PVIZ_SANDBOX_IMAGE / PVIZ_SANDBOX_SCRATCH_VOLUME not set")
    worker = services.get("worker") or {}
    if (worker.get("environment") or {}).get("PVIZ_ANALYZER_ISOLATION") != "container":
        bad.append("worker: PVIZ_ANALYZER_ISOLATION is not container")
    if _tmp_mount(worker) != "volume":
        bad.append("worker: /tmp is not the shared scratch volume")
    for name in ("worker_slice", "api", "reconciler", "frontend", "caddy", "migrate"):
        if (services.get(name, {}).get("environment") or {}).get("PVIZ_SANDBOX_CONTROL_SOCKET"):
            bad.append(f"{name}: can reach the launcher's control socket")
    return bad


def check(resolved: dict, readonly: bool, sandbox: bool = False) -> list[str]:
    bad: list[str] = []
    services = resolved.get("services") or {}
    bad += check_sandbox(services, sandbox)
    for name in ("caddy",) + APP:
        if name not in services:
            bad.append(f"{name}: service missing from the resolved configuration")
    for name, svc in sorted(services.items()):
        if "ALL" not in (svc.get("cap_drop") or ()):
            bad.append(f"{name}: cap_drop does not contain ALL")
        if "no-new-privileges:true" not in (svc.get("security_opt") or ()):
            bad.append(f"{name}: security_opt lacks no-new-privileges:true")
        try:
            pids = int(_pids(svc) or 0)
        except (TypeError, ValueError):
            pids = 0
        if pids <= 0:
            bad.append(f"{name}: no pid limit")
        added = sorted(svc.get("cap_add") or ())
        if added != (["NET_BIND_SERVICE"] if name == "caddy" else []):
            bad.append(f"{name}: cap_add is {added}")
        if svc.get("privileged"):
            bad.append(f"{name}: privileged")
        if svc.get("network_mode") == "host" or svc.get("pid") == "host" or svc.get("ipc") == "host":
            bad.append(f"{name}: shares a host namespace")
        if name in HEALTH + ("analyzer_launcher",) and not (svc.get("healthcheck") or {}).get("test"):
            bad.append(f"{name}: no health check")
        ro = bool(svc.get("read_only"))
        if readonly and name in APP:
            if not ro:
                bad.append(f"{name}: root filesystem is not read-only")
            kind = _tmp_mount(svc)
            if kind is None:
                bad.append(f"{name}: read-only root without a writable /tmp")
            elif name in WORKERS and kind == "tmpfs":
                bad.append(f"{name}: /tmp is a tmpfs (scratch would count against the memory limit)")
        if not readonly and ro and name != "analyzer_launcher":    # the launcher is always read-only
            bad.append(f"{name}: read-only without the overlay (docker-compose.readonly.yml is the switch)")
    return bad


def check_frontend_env(with_switch: dict, default: dict) -> list[str]:
    """The env files of the check hold a marker (PVIZ_CHECK_ENV_FILE=prod | frontend): with
    PVIZ_FRONTEND_ENV_FILE set the frontend reads frontend.env and the backend still reads prod.env;
    without it the frontend still reads frontend.env (never prod.env)."""
    def marker(resolved: dict, service: str):
        return ((resolved.get("services") or {}).get(service, {}).get("environment") or {}).get("PVIZ_CHECK_ENV_FILE")

    got = {"frontend, switch set": marker(with_switch, "frontend"), "api, switch set": marker(with_switch, "api"),
           "frontend, default": marker(default, "frontend")}
    want = {"frontend, switch set": "frontend", "api, switch set": "prod", "frontend, default": "frontend"}
    return [f"{k}: reads {got[k]!r}, expected {want[k]!r}" for k in want if got[k] != want[k]]


def main(argv: list[str]) -> int:
    if "--frontend-env" in argv:
        paths = [a for a in argv if not a.startswith("--")]
        bad = check_frontend_env(*(json.loads(open(p, encoding="utf-8").read()) for p in paths[:2]))
        print("COMPOSE_FRONTEND_ENV " + ("PASS" if not bad else "FAIL: " + "; ".join(bad)))
        return 1 if bad else 0
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1:
        print(__doc__)
        return 2
    readonly, sandbox = "--readonly" in argv, "--sandbox" in argv
    resolved = json.loads(open(args[0], encoding="utf-8").read())
    bad = check(resolved, readonly, sandbox)
    shape = " + ".join(["base"] + (["read-only overlay"] if readonly else []) + (["sandbox overlay"] if sandbox else []))
    if bad:
        print(f"COMPOSE_HARDENING FAIL ({shape}): {len(bad)} violation(s)")
        for b in bad:
            print("  " + b)
        return 1
    print(f"COMPOSE_HARDENING PASS ({shape}): {len(resolved.get('services') or {})} services")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
