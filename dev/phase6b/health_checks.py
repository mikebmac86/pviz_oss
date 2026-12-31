#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6b/health_checks.py - SEC-12 / HEALTH-1: health and readiness probes.

Runs INSIDE a backend image on the dev pviz-local network (dev/phase6b/run_in_image.sh
internal ...). It never touches the dev stack's own database user or containers:

  * a throwaway Postgres role with a synthetic password is created for the run and
    dropped at the end;
  * the app under test (uvicorn on 127.0.0.1:8002, started from /app) reaches Postgres
    through a TCP relay in this process (127.0.0.1:15432 -> db:5432), using the
    production dialect `postgresql+psycopg://`. The relay can forward, refuse, or
    accept-and-stall, which simulates an available, unavailable or hung database
    AFTER the app has started.

Modes:
  --mode current  (default) the Phase 6B code: /health/live, /health/ready, /health.
                  Healthy; credentials rotated under the app (auth failure) and
                  restored; database unreachable and back; database hung (bounded,
                  single-flight, liveness unaffected) and back. Responses carry
                  statuses only; neither synthetic password ever reaches a response
                  or the server log.
  --mode legacy   the 02fefbf code: reproduces the defect. Its /health hands the
                  production-style URL to psycopg2, fails, and returns the driver
                  message containing the (synthetic) password. Response bodies are
                  stored masked.

usage: health_checks.py --out OUT_DIR [--mode current|legacy]
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

PORT = 8002
RELAY_PORT = 15432
RESULTS: list[dict] = []
SECRETS: list[str] = []


def mask(text: str) -> str:
    for s in SECRETS:
        text = text.replace(s, "<synthetic-secret>")
    return text


def check(name: str, ok: bool, detail=None) -> None:
    detail = json.loads(mask(json.dumps(detail))) if detail is not None else None
    RESULTS.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" {json.dumps(detail)}" if detail is not None else ""),
          flush=True)


def get(path: str, timeout: float = 30) -> tuple[int, str, float]:
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=timeout) as r:
            return r.status, r.read().decode(errors="replace"), time.monotonic() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace"), time.monotonic() - t0
    except Exception as e:  # noqa: BLE001
        return -1, f"{type(e).__name__}", time.monotonic() - t0


class Relay:
    """TCP relay 127.0.0.1:RELAY_PORT -> target. mode: forward | refuse | stall."""

    def __init__(self, target: tuple[str, int]):
        self.target = target
        self.mode = "forward"
        self.conns: list[socket.socket] = []
        self.lock = threading.Lock()
        self.srv = None
        self._open()

    def _open(self):
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", RELAY_PORT))
        self.srv.listen(64)
        threading.Thread(target=self._accept, args=(self.srv,), daemon=True).start()

    def _accept(self, srv):
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            with self.lock:
                self.conns.append(c)
            if self.mode == "stall":
                continue  # hold the socket open, never answer
            try:
                u = socket.create_connection(self.target, timeout=5)
            except OSError:
                c.close()
                continue
            with self.lock:
                self.conns.append(u)
            for a, b in ((c, u), (u, c)):
                threading.Thread(target=self._pipe, args=(a, b), daemon=True).start()

    @staticmethod
    def _pipe(a, b):
        try:
            while True:
                d = a.recv(65536)
                if not d:
                    break
                b.sendall(d)
        except OSError:
            pass
        finally:
            for s in (a, b):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def drop_all(self):
        with self.lock:
            for s in self.conns:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                    s.close()
                except OSError:
                    pass
            self.conns.clear()

    def set_mode(self, mode: str):
        if mode == "refuse":
            self.srv.close()
        elif self.mode == "refuse":
            self._open()
        self.mode = mode
        self.drop_all()


def admin_exec(sql: str, params=None):
    """Run one statement as the dev superuser; params are inlined as SQL literals (DDL)."""
    import psycopg
    from psycopg import sql as psql
    if params:
        sql = psql.SQL(sql.replace("%s", "{}")).format(*[psql.Literal(p) for p in params])
        params = None
    u = urlsplit(os.environ["DATABASE_URL"].replace("postgresql+psycopg2://", "postgresql://")
                 .replace("postgresql+psycopg://", "postgresql://"))
    with psycopg.connect(host=u.hostname, port=u.port or 5432, user=u.username, password=u.password,
                         dbname=u.path.lstrip("/"), autocommit=True, connect_timeout=5) as c:
        c.execute(sql, params)


def start_app(db_url: str, log_path: Path, extra_env: dict) -> subprocess.Popen:
    env = dict(os.environ)
    env.update({"DATABASE_URL": db_url, **extra_env})
    log = open(log_path, "wb")
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(PORT)],
                         cwd="/app", env=env, stdout=log, stderr=subprocess.STDOUT)
    for _ in range(120):
        if get("/live", timeout=2)[0] == 200:
            return p
        if p.poll() is not None:
            raise SystemExit(f"app exited rc={p.returncode}; see {log_path}")
        time.sleep(0.5)
    raise SystemExit("app did not start")


def wait_status(path: str, want: int, within: float) -> tuple[bool, int, float]:
    t0 = time.monotonic()
    last = None
    while time.monotonic() - t0 < within:
        last = get(path)[0]
        if last == want:
            return True, last, time.monotonic() - t0
        time.sleep(0.5)
    return False, last, time.monotonic() - t0


def sanitized(body: str, role: str) -> tuple[bool, list[str]]:
    lowered = body.lower()
    bad = [s for s in SECRETS if s in body]
    bad += [w for w in (role, "127.0.0.1", "15432", "psycopg", "password", "authentication", "postgresql",
                        "operationalerror", "traceback", "connection") if w in lowered]
    return not bad, bad


def statuses_only(body: str) -> bool:
    try:
        d = json.loads(body)
    except ValueError:
        return False
    if set(d) != {"status", "service", "checks"}:
        return False
    return all(set(v) == {"status"} for v in d["checks"].values())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=["current", "legacy"], default="current")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="health-"))
    log_path = tmp / "app.log"

    role = f"phase6b_health_{uuid.uuid4().hex[:8]}"
    pw1 = f"synthetic-pw1-{uuid.uuid4().hex}"
    pw2 = f"synthetic-pw2-{uuid.uuid4().hex}"
    SECRETS.extend([pw1, pw2])
    admin_exec(f'CREATE ROLE "{role}" LOGIN PASSWORD %s', (pw1,))
    dbname = urlsplit(os.environ["DATABASE_URL"]).path.lstrip("/")
    db_url = f"postgresql+psycopg://{role}:{pw1}@127.0.0.1:{RELAY_PORT}/{dbname}"
    relay = Relay(("db", 5432))
    app = None
    try:
        app = start_app(db_url, log_path, {"PVIZ_HEALTH_PROBE_TIMEOUT_SECONDS": "2",
                                           "PVIZ_DB_CONNECT_TIMEOUT_SECONDS": "4"})
        if args.mode == "legacy":
            code, body, _ = get("/health")
            leaked = pw1 in body
            check("legacy_health_returns_password", code == 503 and leaked,
                  {"status": code, "body": body[:600]})
            check("legacy_log_contains_password", pw1 in log_path.read_text(errors="replace"))
        else:
            # Healthy, production dialect.
            for path in ("/health/live", "/health/ready", "/health"):
                code, body, _ = get(path)
                check(f"healthy{path.replace('/', '_')}", code == 200 and json.loads(body)["status"]
                      in ("healthy", "alive"), {"status": code, "body": json.loads(body)})
            code, body, _ = get("/health")
            check("health_body_statuses_only", statuses_only(body), json.loads(body))
            check("public_live_ready_unchanged",
                  [get(p)[:2] for p in ("/live", "/ready")] ==
                  [(200, '{"status":"alive","service":"pviz-backend-api"}'),
                   (200, '{"status":"ready","service":"pviz-backend-api"}')])

            # Credentials rotated under the running app (auth failure), then restored.
            admin_exec(f'ALTER ROLE "{role}" PASSWORD %s', (pw2,))
            admin_exec("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = %s", (role,))
            ok, code, t = wait_status("/health/ready", 503, 15)
            _, body, _ = get("/health/ready")
            clean, bad = sanitized(body, role)
            check("invalid_credentials_503", ok, {"status": code, "seconds": round(t, 2)})
            check("invalid_credentials_body_sanitized", clean and statuses_only(body),
                  {"body": json.loads(body), "found": bad})
            _, full, _ = get("/health")
            clean, bad = sanitized(full, role)
            check("invalid_credentials_full_health_sanitized", clean and statuses_only(full), {"found": bad})
            admin_exec(f'ALTER ROLE "{role}" PASSWORD %s', (pw1,))
            ok, code, t = wait_status("/health/ready", 200, 15)
            check("recovers_after_credentials_restored", ok, {"status": code, "seconds": round(t, 2)})

            # Database unreachable (connection refused), then back.
            relay.set_mode("refuse")
            ok, code, t = wait_status("/health/ready", 503, 15)
            _, body, _ = get("/health/ready")
            check("unreachable_503_sanitized", ok and sanitized(body, role)[0] and statuses_only(body),
                  {"status": code, "seconds": round(t, 2)})
            check("unreachable_liveness_200", get("/health/live")[0] == 200)
            relay.set_mode("forward")
            ok, code, t = wait_status("/health/ready", 200, 15)
            check("recovers_after_unreachable", ok, {"status": code, "seconds": round(t, 2)})

            # Database hung: accepts, never answers. One probe first flushes the pool's
            # now-dead connections; then wait out any connect attempt it started.
            relay.set_mode("stall")
            get("/health/ready")
            time.sleep(6)
            box = {}
            th = threading.Thread(target=lambda: box.update(r=get("/health/ready")), daemon=True)
            th.start()
            time.sleep(0.5)
            live_code, _, live_t = get("/health/live")
            ready2_code, body2, ready2_t = get("/health/ready")
            th.join(30)
            r_code, r_body, r_t = box["r"]
            check("hung_db_ready_bounded_503", r_code == 503 and r_t < 5 and sanitized(r_body, role)[0],
                  {"status": r_code, "seconds": round(r_t, 2), "probe_timeout_s": 2})
            check("hung_db_liveness_not_blocked", live_code == 200 and live_t < 1.0,
                  {"status": live_code, "seconds": round(live_t, 3)})
            check("hung_db_single_flight", ready2_code == 503 and ready2_t < 3.0,
                  {"status": ready2_code, "seconds": round(ready2_t, 2)})
            relay.set_mode("forward")
            ok, code, t = wait_status("/health/ready", 200, 20)
            check("recovers_after_hung_db", ok, {"status": code, "seconds": round(t, 2),
                                                 "connect_timeout_s": 4})

            logtxt = log_path.read_text(errors="replace")
            check("server_log_has_no_secret", not any(s in logtxt for s in SECRETS),
                  {"log_lines": logtxt.count("\n")})
            check("server_log_records_failure_class",
                  "health: database check failed (OperationalError" in logtxt)
    finally:
        if app is not None:
            app.terminate()
            try:
                app.wait(timeout=30)
            except subprocess.TimeoutExpired:
                app.kill()
        relay.set_mode("refuse")
        try:
            admin_exec("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = %s", (role,))
            admin_exec(f'DROP ROLE IF EXISTS "{role}"')
        except Exception as e:  # noqa: BLE001
            print(f"cleanup failed: {type(e).__name__}", flush=True)

    (out / f"app-{args.mode}.log.masked").write_text(mask(log_path.read_text(errors="replace")))
    passed = sum(r["ok"] for r in RESULTS)
    verdict = "PASS" if passed == len(RESULTS) else "FAIL"
    (out / f"health-checks-{args.mode}.json").write_text(json.dumps(
        {"mode": args.mode, "dialect": "postgresql+psycopg", "results": RESULTS, "passed": passed,
         "total": len(RESULTS), "verdict": verdict}, indent=2))
    tag = "HEALTH_CHECKS" if args.mode == "current" else "HEALTH_LEGACY_REPRO"
    print(f"{tag}={verdict} ({passed}/{len(RESULTS)})")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
