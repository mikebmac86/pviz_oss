#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""deploy/ops/compare_live.py - reconcile the running deployment with deploy/docker-compose.yml.

Inputs: the sanitized inventory from live_inventory.sh (names only, no values) and the
proposed compose file rendered for a release manifest WITHOUT resolving env files:

    docker compose --env-file MANIFEST -f docker-compose.yml config --no-env-resolution --format json

(the script runs that itself with --render, or reads a pre-rendered file with --proposed).
Every difference is classified DELIBERATE (a change documented in the compose header) or
RESOLVE (keep the live value, or record why not, before the first deploy). Exit 0 when
nothing is left to resolve, 1 otherwise. Prints names, paths and settings, never values.

usage: compare_live.py LIVE_INVENTORY.json (--proposed RENDERED.json | --render DEPLOY_DIR MANIFEST [COMPOSE_FILES])
       (--render honours PVIZ_COMPOSE_PROJECT, as deploy.sh does)
"""
import json
import os
import subprocess
import sys

SERVICES = ["caddy", "api", "worker", "worker_slice", "reconciler", "frontend", "migrate"]
BACKEND = {"api", "worker", "worker_slice", "reconciler", "migrate"}
# S2 (PVIZ-RELAUNCH-007): services of the live stack the compose file deliberately no longer
# defines. deploy.sh stops the LLM workers at the cutover and leaves the MCP server running
# and untouched (its retirement is a separate approval).
RETIRED_SERVICES = {"worker_llm": "LLM retired (007): deploy.sh stops it at the S2 cutover",
                    "worker_llm_export": "LLM retired (007): deploy.sh stops it at the S2 cutover",
                    "pviz-mcp-server": "MCP retired from the application (007): left running, untouched; "
                                       "retirement is a separately approved change"}
NEW_SERVICES = {"reconciler": "S2 lease recovery / dispatch / retention service (007)",
                "migrate": "S2 one-off S0 migration (profile migrate; run by deploy.sh before up)"}
# Non-secret settings the release manifest adds (compose x-backend-env): deliberate.
MANIFEST_ENV = {
    "PVIZ_RATE_LIMIT_CLIENT_IP", "PVIZ_RATE_LIMIT_ROUTE_KEYS", "PVIZ_TRUSTED_PROXY_CIDRS", "PVIZ_SLICE_RATE_LIMIT",
    "PVIZ_JOB_RATE_LIMIT", "PVIZ_ADMISSION_SLOTS_ANALYSIS", "PVIZ_ADMISSION_SLOTS_SLICES",
    "PVIZ_QUOTA_CONCURRENT_ANALYSES", "PVIZ_QUOTA_ANALYSES_PER_DAY", "PVIZ_QUOTA_ANALYSES_PER_30D",
    "PVIZ_QUOTA_NEW_ACCOUNT_ANALYSES_PER_DAY", "PVIZ_QUOTA_MAX_SLOC", "PVIZ_QUOTA_MAX_FILES",
    "PVIZ_QUOTA_MAX_REPO_BYTES", "PVIZ_GLOBAL_DAILY_ANALYSIS", "PVIZ_GLOBAL_DAILY_SLICES",
    "PVIZ_ARTIFACT_RETENTION_DAYS",
}
# S2: settings of the retired features (billing, LLM, MCP tokens, in-worker recovery, SEC-1 key).
S2_REMOVED = {
    "PVIZ_RUNNING_SWEEP_ENABLED", "PVIZ_RECONCILER_ENABLED", "PVIZ_RECOVERY_MAX_AGE_SECONDS",
    "PVIZ_RECONCILE_MAX_AGE_SECONDS", "PVIZ_MCP_TOKEN_SCOPE_ENFORCED", "PVIZ_MAX_ANALYSIS_SLOC",
    "PVIZ_JOB_IDEMPOTENCY_ENABLED",
}
# MCP-1/MCP-2: removed on purpose; MCP hardening settings added on purpose.
MCP_REMOVED = {"PVIZ_JWT_TOKEN", "PVIZ_JWT_TOKEN_FILE", "PVIZ_MCP_ALLOW_ENV_TOKEN"}
# P3: engine selection removed on purpose (backend/pviz_engine is the only engine).
ENGINE_REMOVED = {"PVIZ_ANALYZER_ENGINE", "PVIZ_SLICER_ENGINE", "PVIZ_ENGINE_CHANGE_APPROVED"}
MCP_ADDED = {"MCP_REQUIRE_BEARER_ON_MESSAGES", "MCP_VALIDATE_TOKEN_ON_CONNECT", "MCP_DEBUG_HTTP",
             "MCP_DEBUG_AUTH_BIND", "MCP_DEBUG_TRANSPORT_SECURITY"}
GRACE = {"api": 30, "worker": 2100, "worker_slice": 960, "reconciler": 30, "frontend": 30}


def duration_s(v):
    """compose durations ("35m", "30s", "1m30s") or docker StopTimeout seconds -> seconds."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    total, num = 0, ""
    for ch in str(v):
        if ch.isdigit() or ch == ".":
            num += ch
        else:
            total += float(num or 0) * {"h": 3600, "m": 60, "s": 1}.get(ch, 0)
            num = ""
    return int(total + float(num or 0))


def mem_bytes(v):
    if v in (None, "", 0):
        return 0
    if isinstance(v, int):
        return v
    s = str(v).lower().rstrip("b")
    mult = {"k": 1024, "m": 1024 ** 2, "g": 1024 ** 3}.get(s[-1:], 1)
    return int(float(s.rstrip("kmg")) * mult)


def rel(path, base):
    if path and base and path.startswith(base.rstrip("/") + "/"):
        return "./" + path[len(base.rstrip("/")) + 1:]
    return path


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    live = json.load(open(argv[1]))
    if argv[2] == "--proposed":
        proposed = json.load(open(argv[3]))
        prop_dir = os.path.dirname(os.path.abspath(argv[3]))
    elif argv[2] == "--render":
        prop_dir, manifest = os.path.abspath(argv[3]), os.path.abspath(argv[4])
        files = (argv[5] if len(argv) > 5 else "docker-compose.yml").split(":")
        cmd = ["docker", "compose", "--env-file", manifest]
        if os.environ.get("PVIZ_COMPOSE_PROJECT"):
            cmd += ["-p", os.environ["PVIZ_COMPOSE_PROJECT"]]
        for f in files:
            cmd += ["-f", f]
        cmd += ["config", "--no-env-resolution", "--format", "json"]
        proposed = json.loads(subprocess.run(cmd, cwd=prop_dir, check=True, capture_output=True, text=True).stdout)
    else:
        print(__doc__)
        return 2

    items = []  # (service, field, live, proposed, verdict, note)

    def add(svc, field, lv, pv, verdict, note=""):
        items.append((svc, field, lv, pv, verdict, note))

    live_by = {}
    for c in live["containers"]:
        live_by.setdefault(c["service"], []).append(c)
    images = {i["image_id"]: i for i in live.get("images", [])}
    pservices = proposed.get("services", {})
    live_dir = next((c.get("working_dir") for c in live["containers"] if c.get("working_dir")), None)
    prod_env_names = set(live.get("host_files", {}).get("prod_env_names", []))

    # Project and container naming: deploy.sh must address the same compose project.
    lp, pp = live.get("project"), proposed.get("name")
    add("*", "compose project", lp, pp, "OK" if lp == pp else "RESOLVE",
        "" if lp == pp else "run deploy.sh with PVIZ_COMPOSE_PROJECT=%s (or from the live directory)" % lp)
    if live_dir:
        add("*", "live working dir", live_dir, "(deploy.sh runs from $PVIZ_DEPLOY_BASE/deploy)", "INFO")

    for svc in sorted(set(live_by) | set(pservices), key=lambda s: (s not in SERVICES, SERVICES.index(s) if s in SERVICES else 0, s)):
        lcs, ps = live_by.get(svc, []), pservices.get(svc)
        if not lcs:
            if svc in NEW_SERVICES:
                add(svc, "service", "absent", "present", "DELIBERATE", NEW_SERVICES[svc])
            else:
                add(svc, "service", "absent", "present", "RESOLVE", "new service: confirm it is intended")
            continue
        if ps is None:
            if svc in RETIRED_SERVICES:
                add(svc, "service", "present", "absent", "DELIBERATE", RETIRED_SERVICES[svc])
            else:
                add(svc, "service", "present", "absent", "RESOLVE",
                    "running service not in the compose file: deploy.sh refuses to run until names agree")
            continue
        if len(lcs) > 1:
            add(svc, "replicas", len(lcs), ps.get("deploy", {}).get("replicas", 1), "RESOLVE", "more than one live container")
        lc = lcs[0]
        img = images.get(lc["image_id"], {})
        add(svc, "container", lc["container"].lstrip("/"), ps.get("container_name") or f"{pp}-{svc}-1",
            "OK" if (ps.get("container_name") or f"{pp}-{svc}-1") == lc["container"].lstrip("/") else "RESOLVE")
        add(svc, "image", f'{lc["image_ref"]} ({lc["image_id"][7:19]})', ps.get("image"), "DELIBERATE",
            "manifest image (digest or preserved)")

        # Command: compose `command` vs the live container's Cmd.
        pcmd = ps.get("command")
        lcmd = lc.get("cmd")
        if pcmd is None:
            same = lcmd == img.get("image_cmd")
            add(svc, "command", lcmd, "(image default)", "OK" if same else "RESOLVE",
                "" if same else "live overrides the image command; the proposed file does not")
        else:
            add(svc, "command", lcmd, pcmd, "OK" if lcmd == pcmd else "RESOLVE")
        if (ps.get("entrypoint") or None) != (lc.get("entrypoint") if lc.get("entrypoint") != img.get("image_entrypoint") else None):
            add(svc, "entrypoint", lc.get("entrypoint"), ps.get("entrypoint"), "RESOLVE")

        # Environment variable names (values never compared or printed).
        lnames = set(lc.get("env_names") or []) - set(img.get("image_env_names") or [])
        penv = set((ps.get("environment") or {}).keys())
        env_files = [e.get("path", e) if isinstance(e, dict) else e for e in (ps.get("env_file") or [])]
        uses_prod = any(str(p).endswith("prod.env") for p in env_files)
        pnames = penv | (prod_env_names if uses_prod else set())
        live_uses_prod = bool(prod_env_names) and prod_env_names <= set(lc.get("env_names") or [])
        add(svc, "env_file prod.env", "yes" if live_uses_prod else "no/unknown", "yes" if uses_prod else "no",
            "OK" if live_uses_prod == uses_prod else "RESOLVE")
        lost = sorted(lnames - pnames)
        new = sorted(pnames - lnames)
        lost_deliberate = [n for n in lost if (svc == "pviz-mcp-server" and n in MCP_REMOVED)
                           or (svc in BACKEND and n in ENGINE_REMOVED | S2_REMOVED)]
        lost_other = [n for n in lost if n not in lost_deliberate]
        new_deliberate = [n for n in new if n in MANIFEST_ENV or (svc == "pviz-mcp-server" and n in MCP_ADDED)]
        baked = set(img.get("image_env_names") or [])
        new_baked = [n for n in new if n not in new_deliberate and n in baked]
        new_other = [n for n in new if n not in new_deliberate and n not in baked]
        if new_baked:
            add(svc, "env set in proposed, baked in the live image", new_baked, "-", "INFO",
                "the live value comes from the image or the live file: compare values (non-secret) before the window")
        if lost_deliberate:
            add(svc, "env removed", lost_deliberate, "-", "DELIBERATE",
                "engine selection (P3) and retired billing/LLM/MCP/recovery settings (007)")
        if lost_other:
            add(svc, "env only in live", lost_other, "-", "RESOLVE", "carry these names over (values stay in the live files)")
        if new_deliberate:
            add(svc, "env added", new_deliberate, "-", "DELIBERATE", "release manifest (admission, usage, rate limits)")
        if new_other:
            add(svc, "env only in proposed", new_other, "-", "RESOLVE", "confirm each name and where its value comes from")

        # Mounts.
        lm = {m["Destination"]: (rel(m.get("Source"), live_dir) if m.get("Type") == "bind" else "volume:" + str(m.get("Name")))
              for m in lc.get("mounts") or []}
        pm = {}
        for v in ps.get("volumes") or []:
            src = v.get("source")
            pm[v["target"]] = rel(src, prop_dir) if v.get("type") == "bind" else "volume:" + str(src)
        for dest in sorted(set(lm) | set(pm)):
            a, b = lm.get(dest), pm.get(dest)
            if a == b:
                continue
            if a is not None and b is not None and a.startswith("volume:") and b.startswith("volume:") \
                    and a.split("_", 1)[-1] == b.split(":", 1)[-1]:
                continue  # same named volume (project prefix only)
            deliberate = (b is None and a and ("Caddyfile.mcp" in a or "mcp_jwt_token" in a or "secrets" in a))
            add(svc, f"mount {dest}", a, b, "DELIBERATE" if deliberate else "RESOLVE",
                "obsolete mount removed (Phase 6 §2 / MCP-1)" if deliberate else "")

        # Networks (compose names them <project>_<name>).
        lnet = sorted(lc.get("networks") or [])
        pnet = sorted(f"{pp}_{n}" if not (proposed.get("networks", {}).get(n, {}) or {}).get("name") else
                      proposed["networks"][n]["name"] for n in (ps.get("networks") or {"default": None}))
        add(svc, "networks", lnet, pnet, "OK" if lnet == pnet else "RESOLVE")

        # Ports (caddy only).
        lports = sorted(f'{k}->{(v or [{}])[0].get("HostIp", "")}:{(v or [{}])[0].get("HostPort", "")}'
                        for k, v in (lc.get("ports") or {}).items())
        pports = sorted(f'{p["target"]}/{p.get("protocol", "tcp")}->{p.get("host_ip", "")}:{p.get("published", "")}'
                        for p in ps.get("ports") or [])
        if lports or pports:
            add(svc, "ports", lports, pports, "OK" if lports == pports else "RESOLVE")

        # Restart, init, limits, shutdown, health, logging: documented changes.
        add(svc, "restart", lc.get("restart"), ps.get("restart"), "OK" if lc.get("restart") == ps.get("restart") else "RESOLVE")
        if bool(lc.get("init")) != bool(ps.get("init")):
            add(svc, "init", lc.get("init"), ps.get("init"), "DELIBERATE", "reconciler: stop at once on SIGTERM")
        lmem, pmem = lc.get("memory") or 0, mem_bytes(ps.get("mem_limit"))
        if lmem != pmem:
            add(svc, "memory limit", lmem or "none", ps.get("mem_limit"), "DELIBERATE", "Phase 6 §6.5 limits")
        lgr, pgr = duration_s(lc.get("stop_timeout")), duration_s(ps.get("stop_grace_period"))
        if lgr != pgr:
            add(svc, "stop grace (s)", lgr if lgr is not None else "default 10", pgr, "DELIBERATE",
                "Phase 6B stop_grace_period (RQ warm shutdown)")
        lh = (lc.get("healthcheck") or {}).get("Test")
        ph = (ps.get("healthcheck") or {}).get("test")
        if ph is None and lh == (img.get("image_healthcheck") or {}).get("Test"):
            pass  # the live check comes from the image itself; the new image brings its own
        elif lh != ph and not (lh is None and ph is None):
            add(svc, "healthcheck", lh, ph, "DELIBERATE", "internal health checks (Phase 6B)")
        if lc.get("log_driver") != (ps.get("logging") or {}).get("driver", lc.get("log_driver")) or \
                (lc.get("log_opts") or {}) != ((ps.get("logging") or {}).get("options") or {}):
            add(svc, "logging", [lc.get("log_driver"), lc.get("log_opts")],
                [(ps.get("logging") or {}).get("driver"), (ps.get("logging") or {}).get("options")], "DELIBERATE",
                "log rotation")
        if svc in GRACE and pgr != GRACE[svc]:
            add(svc, "stop grace (s)", pgr, GRACE[svc], "RESOLVE", "differs from the Phase 6B validated value")

    resolve = [i for i in items if i[4] == "RESOLVE"]
    print(f"# Live vs proposed: {len(resolve)} to resolve, "
          f"{sum(1 for i in items if i[4] == 'DELIBERATE')} deliberate, {sum(1 for i in items if i[4] == 'OK')} identical\n")
    print("| Service | Setting | Live | Proposed | Verdict | Note |")
    print("|---|---|---|---|---|---|")
    for s, f, lv, pv, v, n in items:
        if v == "OK":
            continue
        print(f"| {s} | {f} | `{json.dumps(lv) if not isinstance(lv, str) else lv}` | "
              f"`{json.dumps(pv) if not isinstance(pv, str) else pv}` | **{v}** | {n} |")
    print("\nIdentical: " + ", ".join(f"{s}:{f}" for s, f, *_ , v, n in items if v == "OK"))
    print(f"\nCOMPARE_LIVE={'PASS' if not resolve else 'RESOLVE'} ({len(resolve)} open)")
    return 0 if not resolve else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
