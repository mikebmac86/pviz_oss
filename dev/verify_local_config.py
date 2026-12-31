#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/verify_local_config.py - safety gate for the isolated pviz-local stack.

Reads the fully resolved Compose model (``docker compose config --format json``
produced by dev/local-stack.sh under ``env -i``) and fails closed unless every
isolation rule holds. Writes a JSON report and a masked copy of the resolved
config; secret-like values are never written in clear text.

Stdlib only; run with ``python3 -I``.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

PROJECT = "pviz-local"

EXPECTED_SERVICES = {
    "db", "valkey", "minio",
    "backend-migrate", "backend-api", "backend-worker", "backend-slice-worker",
    "backend-reconciler", "frontend", "edge-proxy",
}
EDGE_SERVICE = "edge-proxy"
INTERNAL_NETWORK = "pviz-internal"

# Hosts a URL-valued setting may point at. Anything else fails.
ALLOWED_URL_HOSTS = {
    "db", "valkey", "minio", "backend-api", "frontend", "localhost", "127.0.0.1",
}

# Production / external indicators that must not appear anywhere in the model.
DENYLIST = [
    "pvizgenerator.com", "amazonaws.com", "rediss://", "sk_live_", "rk_live_",
    "pk_live_", "cloudflare", "trycloudflare", "tunnel_token", "api.stripe.com",
    "stripe/stripe-cli", "googleapis.com", "generativelanguage", "postmark",
    "upstash", "aivencloud", "ondigitalocean", "redislabs", "ghcr.io",
    "/env/prod.env", ".env.prod", "--provider gemini",
]

# Settings fields in backend/settings.py with no default. Each must be set
# explicitly so pydantic-settings never falls back to /app/.env.
REQUIRED_BACKEND_ENV = [
    "PVIZ_APP_BASE_URL", "PVIZ_APP_FRONT_URL", "DATABASE_URL", "REDIS_URL",
    "JWT_SECRET_KEY", "PVIZ_ACCESS_TOKEN_EXPIRE_MINUTES",
    "PVIZ_S3_ENDPOINT_INTERNAL", "PVIZ_S3_ENDPOINT_PUBLIC", "PVIZ_ARTIFACTS_BUCKET",
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_REGION",
    "PVIZ_WORK_DIR", "PVIZ_MAX_JOB_RETRIES", "PVIZ_EMAIL_MODE",
]
BACKEND_SERVICES = {
    "backend-migrate", "backend-api", "backend-worker", "backend-slice-worker",
    "backend-reconciler",
}
# Settings of the features retired in PVIZ-RELAUNCH-007 (billing, LLM, MCP, token grants,
# in-worker recovery switches): none may reappear in the development stack.
RETIRED_BACKEND_ENV = re.compile(r"^(STRIPE_|PVIZ_STRIPE_|GEMINI_|USE_DUMMY_MODEL$|PVIZ_LLM_|PVIZ_MCP_|"
                                 r"PVIZ_INTERNAL_API_KEY$|PVIZ_SIGNUP_BONUS|PVIZ_RUNNING_SWEEP|PVIZ_RECONCILER_ENABLED$)")

SECRET_KEY_RE = re.compile(r"(SECRET|PASSWORD|PASS|TOKEN|KEY|CREDENTIAL)", re.I)
URL_RE = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s\"']+", re.I)
# phase0 (baseline, fixtures read-only), phase2, phase2b, phase3, phase4, phase5
# and phase5-closure are frozen evidence; phase6b is the current evidence root.
ALLOWED_MOUNT_PREFIXES = ("/workspace/validation/phase0/", "/workspace/validation/phase2/",
                          "/workspace/validation/phase2b/", "/workspace/validation/phase3/",
                          "/workspace/validation/phase4/", "/workspace/validation/phase5/",
                          "/workspace/validation/phase5-closure/", "/workspace/validation/phase6b/")
FROZEN_MOUNT_PREFIXES = ("/workspace/validation/phase0/", "/workspace/validation/phase2/",
                         "/workspace/validation/phase2b/", "/workspace/validation/phase3/",
                         "/workspace/validation/phase4/", "/workspace/validation/phase5/",
                         "/workspace/validation/phase5-closure/")

# Exact third-party image per service (compared after dropping an explicit
# docker.io/ or docker.io/library/ prefix). Locally built services must use
# pviz-local/ images. minio runs pgsty/silo because upstream minio/minio tags
# are no longer published; the service name and S3 endpoints are unchanged.
# It is pinned by tag AND digest: the tag alone, or another digest, fails.
APPROVED_IMAGES = {
    "db": "postgres:16",
    "valkey": "valkey/valkey:8.1",
    "minio": "pgsty/silo:RELEASE.2026-10-18T00-00-00Z@sha256:2636fc4155d9a7e41ff58cdb65ddd13ba9304e67184e13c25bc5cb34016269d7",
    "edge-proxy": "nginx:1.27-alpine",
}


def normalize_image(img: str) -> str:
    for prefix in ("docker.io/library/", "docker.io/"):
        if img.startswith(prefix):
            return img[len(prefix):]
    return img


def mask(key: str, value):
    if value is None:
        return None
    s = str(value)
    if SECRET_KEY_RE.search(key) and s:
        return f"<masked len={len(s)}>"
    # mask credentials embedded in URLs (user:pass@host)
    return re.sub(r"(://[^:/@\s]*:)[^@\s]+@", r"\1<masked>@", s)


def mask_tree(node, key=""):
    if isinstance(node, dict):
        return {k: mask_tree(v, k) for k, v in node.items()}
    if isinstance(node, list):
        if key == "command" or key == "test":
            return [mask("command", x) if "password" not in str(x).lower() else "<masked>"
                    for x in node]
        return [mask_tree(x, key) for x in node]
    if isinstance(node, (str, int, float)) and not isinstance(node, bool):
        return mask(key, node)
    return node


class Checker:
    def __init__(self):
        self.results = []

    def check(self, cid, title, ok, details=None):
        self.results.append({
            "id": cid, "title": title, "ok": bool(ok),
            "details": details or [],
        })

    @property
    def ok(self):
        return all(r["ok"] for r in self.results)


def env_of(svc: dict) -> dict:
    env = svc.get("environment") or {}
    if isinstance(env, list):
        out = {}
        for item in env:
            k, _, v = str(item).partition("=")
            out[k] = v
        return out
    return {k: ("" if v is None else str(v)) for k, v in env.items()}


def url_host(value: str):
    try:
        return (urlsplit(value).hostname or "").lower()
    except ValueError:
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--resolved", required=True)
    ap.add_argument("--compose-file", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--masked-out", required=True)
    args = ap.parse_args()

    model = json.loads(Path(args.resolved).read_text(encoding="utf-8"))
    raw_compose = Path(args.compose_file).read_text(encoding="utf-8")
    services = model.get("services") or {}
    networks = model.get("networks") or {}
    volumes = model.get("volumes") or {}
    c = Checker()

    # C01 project name
    c.check("C01", "Compose project name is pviz-local",
            model.get("name") == PROJECT, [f"name={model.get('name')!r}"])

    # C02 exact service set; production-only services absent
    names = set(services)
    c.check("C02", "Service set is exactly the expected development set "
                   "(no cloudflared / stripe-listener)",
            names == EXPECTED_SERVICES,
            [f"unexpected={sorted(names - EXPECTED_SERVICES)}",
             f"missing={sorted(EXPECTED_SERVICES - names)}"])

    # C03 no interpolation, no env_file anywhere
    interp = [m.group(0) for m in re.finditer(r"\$\{?[A-Za-z_]", raw_compose)]
    env_files = [n for n, s in services.items() if s.get("env_file")]
    # Compose drops an optional env_file whose file is missing from the resolved
    # model, so the raw source must be checked too.
    raw_env_file = [ln.strip() for ln in raw_compose.splitlines()
                    if re.match(r"^\s*env_file\s*:", ln)]
    c.check("C03", "No ${VAR} interpolation in compose file and no env_file "
                   "(nothing inherited from shell/.env files)",
            not interp and not env_files and not raw_env_file,
            [f"interpolations={interp[:5]}", f"services_with_env_file={env_files}",
             f"raw_env_file_lines={raw_env_file}"])

    # C04 network isolation
    net_problems = []
    internal_net = networks.get(INTERNAL_NETWORK) or {}
    if internal_net.get("internal") is not True:
        net_problems.append(f"{INTERNAL_NETWORK} is not internal: true")
    for n, cfg in networks.items():
        if cfg.get("external"):
            net_problems.append(f"network {n} is external")
    for n, s in services.items():
        if s.get("network_mode"):
            net_problems.append(f"{n}: network_mode={s.get('network_mode')}")
        attached = set((s.get("networks") or {}).keys())
        if n == EDGE_SERVICE:
            continue
        non_internal = [a for a in attached if not (networks.get(a) or {}).get("internal")]
        if non_internal or not attached:
            net_problems.append(f"{n}: attached to non-internal/no network {sorted(non_internal) or '<none>'}")
    c.check("C04", "All application containers are on internal-only networks; "
                   "only edge-proxy has a non-internal network",
            not net_problems, net_problems)

    # C05 published ports: only edge-proxy, loopback only
    port_problems = []
    for n, s in services.items():
        for p in s.get("ports") or []:
            if n != EDGE_SERVICE:
                port_problems.append(f"{n} publishes {p}")
            elif str(p.get("host_ip")) != "127.0.0.1":
                port_problems.append(f"{n} publishes on host_ip={p.get('host_ip')!r}")
    published = [f"{p.get('host_ip')}:{p.get('published')}->{p.get('target')}"
                 for p in (services.get(EDGE_SERVICE) or {}).get("ports") or []]
    c.check("C05", "Only edge-proxy publishes ports, all bound to 127.0.0.1",
            not port_problems, port_problems or published)

    # C06 no privileged / host namespaces / docker socket
    priv = []
    for n, s in services.items():
        for k in ("privileged", "pid", "ipc", "cap_add", "devices", "userns_mode"):
            if s.get(k):
                priv.append(f"{n}: {k}={s.get(k)}")
        for v in s.get("volumes") or []:
            if "docker.sock" in str(v.get("source", "")):
                priv.append(f"{n}: mounts docker.sock")
    c.check("C06", "No privileged mode, host namespaces, capabilities or docker.sock",
            not priv, priv)

    # C07 bind mounts allowlist
    dev_dir = str(Path(args.compose_file).resolve().parent) + "/"
    mount_problems, mounts = [], []
    for n, s in services.items():
        for v in s.get("volumes") or []:
            if v.get("type") != "bind":
                continue
            src, tgt, ro = str(v.get("source")), str(v.get("target")), bool(v.get("read_only"))
            mounts.append(f"{n}: {src} -> {tgt} ({'ro' if ro else 'rw'})")
            if not (src.startswith(dev_dir) or src.startswith(ALLOWED_MOUNT_PREFIXES)):
                mount_problems.append(f"{n}: bind source outside allowlist: {src}")
            if ".env" in Path(src).name or "/backend" in src.replace(dev_dir, "/"):
                mount_problems.append(f"{n}: mounts app source or env file: {src}")
            if src.startswith(FROZEN_MOUNT_PREFIXES) and not ro:
                mount_problems.append(f"{n}: frozen evidence mounted writable: {src}")
            if tgt in ("/harness", "/fixtures", "/etc/nginx/nginx.conf") and not ro:
                mount_problems.append(f"{n}: {tgt} must be read-only")
    c.check("C07", "Bind mounts limited to dev/ and /workspace/validation/{phase0, phase2, phase2b, phase3, phase4, phase5, phase5-closure (read-only), phase6b}; "
                   "no app source or .env files mounted; harness/fixtures read-only",
            not mount_problems, mount_problems or mounts)

    # C08 pinned, approved images
    img_problems = []
    for n, s in services.items():
        img = str(s.get("image") or "")
        if n in APPROVED_IMAGES:
            if normalize_image(img) != APPROVED_IMAGES[n]:
                img_problems.append(f"{n}: image {img!r} is not the approved {APPROVED_IMAGES[n]!r}")
        elif not img.startswith("pviz-local/"):
            img_problems.append(f"{n}: image {img!r} is neither approved nor locally built")
        if img.startswith("pviz-local/"):
            continue
        if not img or img.endswith(":latest") or ":" not in img.split("/")[-1]:
            img_problems.append(f"{n}: unpinned image {img!r}")
    c.check("C08", "Third-party images pinned to the approved per-service tags (no :latest); "
                   "all other services use locally built pviz-local/ images",
            not img_problems,
            img_problems or [f"{n}: {s.get('image')}" for n, s in sorted(services.items())])

    # C09 endpoint allowlist + production denylist
    ep_problems = []
    # Commands are lists in the model; join them so multi-token indicators match.
    joined_cmds = " ".join(
        " ".join(map(str, s.get(k) or [])) if isinstance(s.get(k), list) else str(s.get(k) or "")
        for s in services.values() for k in ("command", "entrypoint"))
    raw_no_comments = "\n".join(re.sub(r"(^|\s)#.*$", "", ln) for ln in raw_compose.splitlines())
    blob = (json.dumps(model) + " " + joined_cmds + " " + raw_no_comments).lower()
    for token in DENYLIST:
        if token.lower() in blob:
            ep_problems.append(f"denylisted production/external indicator present: {token!r}")
    for n, s in services.items():
        env = env_of(s)
        for k, v in env.items():
            for m in URL_RE.finditer(v):
                host = url_host(m.group(0))
                if host is None or not (host in ALLOWED_URL_HOSTS or host.endswith(".invalid")):
                    ep_problems.append(f"{n}: {k} points at non-local host {host!r}")
        build_args = ((s.get("build") or {}).get("args") or {})
        for k, v in build_args.items():
            for m in URL_RE.finditer(str(v)):
                host = url_host(m.group(0))
                if host not in ALLOWED_URL_HOSTS:
                    ep_problems.append(f"{n}: build arg {k} points at {host!r}")
        if n in BACKEND_SERVICES:
            expect = {
                "REDIS_URL": "valkey", "VALKEY_URL": "valkey", "DATABASE_URL": "db",
                "PVIZ_S3_ENDPOINT_INTERNAL": "minio", "PVIZ_S3_ENDPOINT_PUBLIC": "localhost",
                "PVIZ_APP_BASE_URL": "localhost", "PVIZ_APP_FRONT_URL": "localhost",
            }
            for k, want in expect.items():
                got = url_host(env.get(k, ""))
                if got != want:
                    ep_problems.append(f"{n}: {k} host={got!r}, expected {want!r}")
            if not env.get("REDIS_URL", "").startswith("redis://"):
                ep_problems.append(f"{n}: REDIS_URL scheme is not plain redis://")
            if env.get("PVIZ_EMAIL_MODE") not in ("console", "file"):
                ep_problems.append(f"{n}: PVIZ_EMAIL_MODE={env.get('PVIZ_EMAIL_MODE')!r}")
            if not env.get("PVIZ_SMTP_HOST", "x.invalid").endswith(".invalid"):
                ep_problems.append(f"{n}: PVIZ_SMTP_HOST is not an .invalid name")
            for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
                if env.get(k, "").startswith(("AKIA", "ASIA")):
                    ep_problems.append(f"{n}: {k} looks like a real AWS credential")
    c.check("C09", "All endpoints resolve to local services or .invalid names; "
                   "no production hosts, live keys, rediss:// or external providers",
            not ep_problems, ep_problems)

    # C10 no retired (billing / LLM / MCP / recovery-switch) settings on any backend service
    retired = [f"{n}: {k}" for n in sorted(BACKEND_SERVICES & names)
               for k in env_of(services[n]) if RETIRED_BACKEND_ENV.match(k)]
    c.check("C10", "No retired Stripe / LLM / MCP / token-grant settings in the backend environment",
            not retired, retired)

    # C11 required Settings fields explicitly set on every backend service
    missing = []
    for n in sorted(BACKEND_SERVICES & names):
        env = env_of(services[n])
        miss = [k for k in REQUIRED_BACKEND_ENV if k not in env]
        if miss:
            missing.append(f"{n}: missing {miss}")
    c.check("C11", "Every required backend setting is explicit (no fallback to /app/.env)",
            not missing, missing)

    # C12 named volumes are project-scoped and not external
    vol_problems = []
    for vname, cfg in volumes.items():
        if (cfg or {}).get("external"):
            vol_problems.append(f"volume {vname} is external")
        if not str((cfg or {}).get("name", "")).startswith(PROJECT + "_"):
            vol_problems.append(f"volume {vname} name={cfg.get('name')!r} not project-scoped")
    c.check("C12", "Named volumes are project-scoped (pviz-local_*) and not external",
            not vol_problems, vol_problems or sorted(v.get("name") for v in volumes.values()))

    report = {
        "verdict": "PASS" if c.ok else "FAIL",
        "project": model.get("name"),
        "services": sorted(names),
        "checks": c.results,
    }
    Path(args.report).write_text(json.dumps(report, indent=2), encoding="utf-8")
    Path(args.masked_out).write_text(json.dumps(mask_tree(model), indent=2), encoding="utf-8")

    for r in c.results:
        print(f"[{'PASS' if r['ok'] else 'FAIL'}] {r['id']} {r['title']}")
        if not r["ok"]:
            for d in r["details"]:
                print(f"         - {d}")
    print(f"CONFIG_VERIFICATION={report['verdict']}")
    return 0 if c.ok else 1


if __name__ == "__main__":
    sys.exit(main())
