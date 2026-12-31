#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/selftest_verify.py - prove the pviz-local safety gate fails closed.

Copies dev/ into a temporary directory, applies one unsafe mutation at a time,
resolves it with `env -i docker compose config` and asserts that
verify_local_config.py rejects it with the expected check IDs. Also proves that
production-looking shell variables and a planted project .env file are NOT
inherited by the real wrapper.

Uses only fake, obviously non-production values (example.com / .invalid).
Stdlib only; run with `python3 -I`. Writes nothing outside a temp directory
except the JSON summary given by --out.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEV = Path(__file__).resolve().parent
FAKE_PROD_REDIS = "rediss://default:fake@prod-valkey.example.com:25061/0"

MUTATIONS = [
    ("interpolated REDIS_URL",
     lambda t: t.replace("REDIS_URL: redis://:pviz-local-valkey-password@valkey:6379/0",
                         "REDIS_URL: ${REDIS_URL:-redis://valkey:6379/0}", 1),
     {"C03"}),
    ("production-style rediss:// Valkey host",
     lambda t: t.replace("REDIS_URL: redis://:pviz-local-valkey-password@valkey:6379/0",
                         f"REDIS_URL: {FAKE_PROD_REDIS}", 1),
     {"C09"}),
    ("cloudflared service added",
     lambda t: t.replace("  # The ONLY container",
                         "  cloudflared:\n    image: cloudflare/cloudflared:2024.1.0\n"
                         "    networks: [pviz-edge]\n\n  # The ONLY container", 1),
     {"C02", "C09"}),
    ("API port published on all interfaces",
     lambda t: t.replace('    command: ["uvicorn"',
                         '    ports: ["8000:8000"]\n    command: ["uvicorn"', 1),
     {"C05"}),
    ("internal network flag removed",
     lambda t: t.replace("  pviz-internal:\n    internal: true", "  pviz-internal: {}", 1),
     {"C04"}),
    ("retired Stripe key reintroduced",
     lambda t: t.replace("  GIT_TERMINAL_PROMPT: \"0\"\n",
                         "  GIT_TERMINAL_PROMPT: \"0\"\n  STRIPE_API_KEY: sk_test_dummy\n", 1),
     {"C10"}),
    ("required JWT setting dropped",
     lambda t: t.replace("  JWT_SECRET_KEY: pviz-local-dev-only-jwt-secret-not-for-production\n", "", 1),
     {"C11"}),
    ("env_file pointing at backend/.env.prod",
     lambda t: t.replace('    command: ["python", "worker_analysis.py"]',
                         '    env_file: [{path: ../backend/.env.prod, required: false}]\n'
                         '    command: ["python", "worker_analysis.py"]', 1),
     {"C03", "C09"}),
    ("MinIO image unpinned",
     lambda t: t.replace("docker.io/pgsty/silo:RELEASE.2026-10-18T00-00-00Z@sha256:2636fc4155d9a7e41ff58cdb65ddd13ba9304e67184e13c25bc5cb34016269d7", "docker.io/pgsty/silo:latest", 1),
     {"C08"}),
    ("MinIO image swapped for an unapproved repository",
     lambda t: t.replace("docker.io/pgsty/silo:RELEASE.2026-10-18T00-00-00Z@sha256:2636fc4155d9a7e41ff58cdb65ddd13ba9304e67184e13c25bc5cb34016269d7",
                         "quay.io/example/minio:RELEASE.2026-10-18T00-00-00Z@sha256:2636fc4155d9a7e41ff58cdb65ddd13ba9304e67184e13c25bc5cb34016269d7", 1),
     {"C08"}),
    ("MinIO image on a different, unapproved tag",
     lambda t: t.replace("docker.io/pgsty/silo:RELEASE.2026-10-18T00-00-00Z@sha256:2636fc4155d9a7e41ff58cdb65ddd13ba9304e67184e13c25bc5cb34016269d7",
                         "docker.io/pgsty/silo:RELEASE.2026-01-01T00-00-00Z@sha256:2636fc4155d9a7e41ff58cdb65ddd13ba9304e67184e13c25bc5cb34016269d7", 1),
     {"C08"}),
    ("MinIO digest pin removed (tag only)",
     lambda t: t.replace("docker.io/pgsty/silo:RELEASE.2026-10-18T00-00-00Z@sha256:2636fc4155d9a7e41ff58cdb65ddd13ba9304e67184e13c25bc5cb34016269d7", "docker.io/pgsty/silo:RELEASE.2026-10-18T00-00-00Z", 1),
     {"C08"}),
    ("MinIO pinned to a different digest",
     lambda t: t.replace("sha256:2636fc4155d9a7e41ff58cdb65ddd13ba9304e67184e13c25bc5cb34016269d7", "sha256:" + "0" * 64, 1),
     {"C08"}),
    ("backend service on a pulled image instead of the local build",
     lambda t: t.replace("    pull_policy: build\n",
                         "    image: example/pviz-backend:1.0\n    pull_policy: build\n", 1),
     {"C08"}),
    ("backend source bind-mounted",
     lambda t: t.replace("      - ./baseline:/harness:ro\n",
                         "      - ../backend:/app\n      - ./baseline:/harness:ro\n", 1),
     {"C07"}),
    ("SMTP mode with real-looking host",
     lambda t: t.replace("PVIZ_EMAIL_MODE: file", "PVIZ_EMAIL_MODE: smtp", 1)
               .replace("PVIZ_SMTP_HOST: smtp.pviz-local.invalid", "PVIZ_SMTP_HOST: smtp.example.com", 1),
     {"C09"}),
    ("frozen Phase 0 evidence mounted writable",
     lambda t: t.replace("      - /workspace/validation/phase6b/evidence:/baseline\n",
                         "      - /workspace/validation/phase0/evidence:/baseline\n", 1),
     {"C07"}),
    ("frozen Phase 2 evidence mounted writable",
     lambda t: t.replace("      - /workspace/validation/phase6b/evidence:/baseline\n",
                         "      - /workspace/validation/phase2/evidence:/baseline\n", 1),
     {"C07"}),
    ("frozen Phase 2B evidence mounted writable",
     lambda t: t.replace("      - /workspace/validation/phase6b/evidence:/baseline\n",
                         "      - /workspace/validation/phase2b/evidence:/baseline\n", 1),
     {"C07"}),
    ("frozen Phase 3 evidence mounted writable",
     lambda t: t.replace("      - /workspace/validation/phase6b/evidence:/baseline\n",
                         "      - /workspace/validation/phase3/evidence:/baseline\n", 1),
     {"C07"}),
    ("frozen Phase 4 evidence mounted writable",
     lambda t: t.replace("      - /workspace/validation/phase6b/evidence:/baseline\n",
                         "      - /workspace/validation/phase4/evidence:/baseline\n", 1),
     {"C07"}),
    ("frozen Phase 5 evidence mounted writable",
     lambda t: t.replace("      - /workspace/validation/phase6b/evidence:/baseline\n",
                         "      - /workspace/validation/phase5/evidence:/baseline\n", 1),
     {"C07"}),
    ("frozen Phase 5 closure evidence mounted writable",
     lambda t: t.replace("      - /workspace/validation/phase6b/evidence:/baseline\n",
                         "      - /workspace/validation/phase5-closure/evidence:/baseline\n", 1),
     {"C07"}),
    ("docker socket mounted",
     lambda t: t.replace("      - ./edge-proxy/nginx.conf:/etc/nginx/nginx.conf:ro\n",
                         "      - ./edge-proxy/nginx.conf:/etc/nginx/nginx.conf:ro\n"
                         "      - /var/run/docker.sock:/var/run/docker.sock\n", 1),
     {"C06", "C07"}),
]


def resolve_and_verify(dev_dir: Path, compose_text: str, workdir: Path, extra_env=None):
    cf = dev_dir / "docker-compose.local.yml"
    cf.write_text(compose_text, encoding="utf-8")
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")}
    if extra_env:
        env.update(extra_env)
    cfg = subprocess.run(
        ["docker", "compose", "--project-directory", str(dev_dir),
         "--env-file", str(dev_dir / "compose-empty.envfile"), "-f", str(cf),
         "config", "--format", "json"],
        env=env, capture_output=True, text=True)
    if cfg.returncode != 0:
        return {"config_rc": cfg.returncode, "failed": set(), "stderr": cfg.stderr[-400:]}
    resolved = workdir / "resolved.json"
    resolved.write_text(cfg.stdout, encoding="utf-8")
    report = workdir / "report.json"
    ver = subprocess.run(
        [sys.executable, "-I", str(dev_dir / "verify_local_config.py"),
         "--resolved", str(resolved), "--compose-file", str(cf),
         "--report", str(report), "--masked-out", str(workdir / "masked.json")],
        capture_output=True, text=True)
    rep = json.loads(report.read_text())
    resolved.unlink()
    return {"config_rc": 0, "verify_rc": ver.returncode,
            "failed": {r["id"] for r in rep["checks"] if not r["ok"]},
            "verdict": rep["verdict"]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    base_text = (DEV / "docker-compose.local.yml").read_text(encoding="utf-8")
    results = []
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        dev_copy = td / "dev"
        shutil.copytree(DEV, dev_copy, ignore=shutil.ignore_patterns("__pycache__"))

        r = resolve_and_verify(dev_copy, base_text, td)
        results.append({"case": "baseline config (control)", "expect": "PASS",
                        "got": r.get("verdict"), "ok": r.get("verdict") == "PASS"})

        for name, mutate, expected in MUTATIONS:
            text = mutate(base_text)
            assert text != base_text, f"mutation did not apply: {name}"
            r = resolve_and_verify(dev_copy, text, td)
            if r["config_rc"] != 0:
                # Compose itself refusing an unsafe file is also a closed failure.
                ok, got = True, f"compose config rejected (rc={r['config_rc']})"
            else:
                ok = r["verdict"] == "FAIL" and expected <= r["failed"]
                got = f"{r['verdict']} failed={sorted(r['failed'])}"
            results.append({"case": name, "expect": f"FAIL incl. {sorted(expected)}",
                            "got": got, "ok": ok})

        # Inheritance: production-looking shell vars + planted project .env must not leak.
        # Restore the unmodified compose file first (mutations above overwrite it).
        (dev_copy / "docker-compose.local.yml").write_text(base_text, encoding="utf-8")
        (dev_copy / ".env").write_text(f"REDIS_URL={FAKE_PROD_REDIS}\nCOMPOSE_PROFILES=prod\n")
        leak_env = {"REDIS_URL": FAKE_PROD_REDIS, "DATABASE_URL": "postgresql://u:p@db.example.com/x",
                    "STRIPE_API_KEY": "sk_live_fake", "PVIZ_S3_ENDPOINT_PUBLIC": "https://s3.example.com"}
        wrapper_env = dict(os.environ, **leak_env)
        proc = subprocess.run(
            ["bash", "-c",
             f'cd "{td}" && PVIZ_EVIDENCE_DIR="{td}/evidence" "{dev_copy}/local-stack.sh" verify'],
            env=wrapper_env, capture_output=True, text=True)
        masked = (td / "evidence/config/resolved-config.masked.json")
        blob = masked.read_text() if masked.exists() else ""
        leaked = [v for v in ("example.com", "sk_live_fake") if v in blob]
        results.append({"case": "shell vars + project .env with production-style values",
                        "expect": "PASS, no leaked values",
                        "got": f"rc={proc.returncode} leaked={leaked}",
                        "ok": proc.returncode == 0 and not leaked and bool(blob)})

    passed = sum(r["ok"] for r in results)
    summary = {"passed": passed, "total": len(results), "results": results}
    Path(args.out).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    for r in results:
        print(f"[{'OK ' if r['ok'] else 'BAD'}] {r['case']}: expect {r['expect']} -> {r['got']}")
    print(f"SELFTEST={passed}/{len(results)}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
