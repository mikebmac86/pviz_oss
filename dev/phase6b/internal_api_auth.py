#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6b/internal_api_auth.py - SEC-1: POST /internal/llm-report authentication.

Runs INSIDE the backend image on the dev pviz-local network (dev/phase6b/run_in_image.sh
internal ...). Starts the real app with uvicorn on 127.0.0.1:8001 (key unset, then key
set) and checks:

  * no key configured  -> 503 for every caller, job untouched;
  * key configured     -> missing / wrong / non-Bearer credentials 401, job untouched;
                          right X-API-Key or Bearer (any case) 200;
  * the REAL export worker (`python -m ai_wrapper.llm_export_worker --exporter http
    --once`, key from PVIZ_INTERNAL_API_KEY) delivers a queued report: the job row gets
    the report, S3 keys, llm_status=done and the completion email is written once;
  * the export worker WITHOUT the key is refused (401) and leaves the job untouched;
  * the key never appears in the API's or the worker's output.

The key is a synthetic per-run value. The queue items use a private prefix, so the dev
stack's own LLM and export workers never see them.

usage: internal_api_auth.py --out OUT_DIR
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, "/app")

PORT = 8001
URL = f"http://127.0.0.1:{PORT}/internal/llm-report"
RESULTS: list[dict] = []


def check(name: str, ok: bool, detail=None) -> None:
    RESULTS.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" {detail}" if detail is not None else ""), flush=True)


def post(job_id: str, headers: dict) -> int:
    body = json.dumps({"job_id": job_id, "request_id": f"r-{uuid.uuid4().hex[:8]}", "status": "done",
                       "report_markdown": "UNAUTHORIZED-WRITE", "result_json": {}}).encode()
    req = urllib.request.Request(URL, data=body, method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


class Server:
    def __init__(self, key: str | None, log_path: Path):
        env = dict(os.environ)
        env.pop("PVIZ_INTERNAL_API_KEY", None)
        if key:
            env["PVIZ_INTERNAL_API_KEY"] = key
        self.log_path = log_path
        self.log = open(log_path, "wb")
        self.p = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(PORT)],
            cwd="/app", env=env, stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(120):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health/live", timeout=2)
                return
            except Exception:
                time.sleep(0.5)
        raise SystemExit("server did not start")

    def stop(self) -> str:
        self.p.terminate()
        self.p.wait(timeout=30)
        self.log.close()
        return self.log_path.read_text(errors="replace")


def job_state(job_id: str) -> dict:
    from db import SessionLocal
    from models import Job
    db = SessionLocal()
    try:
        j = db.get(Job, job_id)
        return {
            "llm_status": j.llm_status, "llm_request_id": j.llm_request_id,
            "llm_report_markdown": j.llm_report_markdown,
            "llm_report_artifact_key": getattr(j, "llm_report_artifact_key", None),
            "llm_result_artifact_key": getattr(j, "llm_result_artifact_key", None),
            "llm_email_sent_at": j.llm_email_sent_at.isoformat() if j.llm_email_sent_at else None,
        }
    finally:
        db.close()


def make_job() -> tuple[str, str]:
    from db import SessionLocal
    from models import Job, JobStatusEnum, PlanEnum, User
    from security import hash_password
    db = SessionLocal()
    try:
        email = f"phase6b-sec1-{uuid.uuid4().hex[:8]}@example.com"
        u = User(email=email, password_hash=hash_password(uuid.uuid4().hex), plan=PlanEnum.FREE, is_active=True)
        db.add(u)
        db.flush()
        j = Job(user_id=u.id, repo_url="https://github.com/example/phase6b-sec1", branch="main",
                status=JobStatusEnum.COMPLETED)
        db.add(j)
        db.commit()
        return str(j.id), email
    finally:
        db.close()


def run_export_worker(prefix: str, key: str | None, log_path: Path) -> tuple[int, str]:
    env = dict(os.environ)
    env.pop("PVIZ_INTERNAL_API_KEY", None)
    if key:
        env["PVIZ_INTERNAL_API_KEY"] = key
    p = subprocess.run(
        [sys.executable, "-m", "ai_wrapper.llm_export_worker", "--exporter", "http", "--export-url", URL,
         "--redis-prefix", prefix, "--once"],
        cwd="/app", env=env, capture_output=True, text=True, timeout=120)
    out = (p.stdout or "") + (p.stderr or "")
    log_path.write_text(out)
    return p.returncode, out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    logs = Path(tempfile.mkdtemp(prefix="sec1-logs-"))

    from ai_wrapper.valkey_queue_store import ValkeyQueueStore

    key = f"synthetic-internal-key-{uuid.uuid4().hex}"
    job_id, email = make_job()
    pristine = job_state(job_id)

    # 1. Key unset: every caller refused with 503.
    srv = Server(None, logs / "api-unset.log")
    unset = {
        "no_header": post(job_id, {}),
        "bearer": post(job_id, {"Authorization": f"Bearer {key}"}),
        "x_api_key": post(job_id, {"X-API-Key": key}),
    }
    srv.stop()
    check("unset_key_fails_closed_503", all(v == 503 for v in unset.values()), unset)
    check("unset_key_job_untouched", job_state(job_id) == pristine)

    # 2. Key set: bad credentials 401 and no write.
    srv = Server(key, logs / "api-set.log")
    refused = {
        "no_header": post(job_id, {}),
        "wrong_x_api_key": post(job_id, {"X-API-Key": "wrong"}),
        "wrong_bearer": post(job_id, {"Authorization": "Bearer wrong"}),
        "key_prefix_only": post(job_id, {"Authorization": f"Bearer {key[:-1]}"}),
        "basic_scheme_right_key": post(job_id, {"Authorization": f"Basic {key}"}),
        "empty_bearer": post(job_id, {"Authorization": "Bearer "}),
    }
    check("bad_credentials_401", all(v == 401 for v in refused.values()), refused)
    check("bad_credentials_job_untouched", job_state(job_id) == pristine)

    # 3. The real export worker without the key is refused and changes nothing.
    prefix = f"pviz-test-6b-sec1-{uuid.uuid4().hex[:6]}:llm"
    store = ValkeyQueueStore(redis_url=os.environ["REDIS_URL"], prefix=prefix)
    report = f"# Phase 6B SEC-1 report {uuid.uuid4().hex[:8]}\n\nAnswer: ok."
    store.enqueue(job_id=job_id, bundle_ref="s3://unused/bundle.json", questions=["q1"])
    item = store.claim_next(lease_seconds=60)
    store.mark_done(item_id=item.id, result={"answers": [{"q": "q1", "a": "ok"}]}, report_markdown=report)

    rc, wout = run_export_worker(prefix, None, logs / "export-worker-nokey.log")
    item_hash = store.r.hgetall(store._item_key(item.id))
    check("export_worker_without_key_refused",
          "WARNING: PVIZ_INTERNAL_API_KEY is not set" in wout and "export failed" in wout
          and "401" in wout and item_hash.get("export_status") == "export_failed",
          {"rc": rc, "export_status": item_hash.get("export_status")})
    check("export_worker_without_key_job_untouched", job_state(job_id) == pristine)

    # 4. The real export worker with the key delivers the report.
    rc, wout = run_export_worker(prefix, key, logs / "export-worker-key.log")
    item_hash = store.r.hgetall(store._item_key(item.id))
    st = job_state(job_id)
    check("export_worker_with_key_exports", rc == 0 and f"exported id={item.id}" in wout
          and item_hash.get("export_status") == "exported",
          {"rc": rc, "export_status": item_hash.get("export_status")})
    check("report_persisted", st["llm_status"] == "done" and st["llm_report_markdown"] == report
          and str(st["llm_report_artifact_key"] or "").endswith(".md")
          and str(st["llm_result_artifact_key"] or "").endswith(".json"),
          {k: st[k] for k in ("llm_status", "llm_report_artifact_key", "llm_result_artifact_key")})
    mails = [p for p in glob.glob(os.path.join(os.environ.get("PVIZ_EMAIL_OUTPUT_DIR", "/tmp/pviz_emails"), "*"))
             if job_id in Path(p).read_text(errors="replace")]
    check("completion_email_sent_once", st["llm_email_sent_at"] is not None and len(mails) == 1,
          {"email_files": len(mails)})

    # 5. Direct callers with the right key, both header forms; idempotent replay.
    good = {
        "right_x_api_key": post(job_id, {"X-API-Key": key}),
        "right_bearer": post(job_id, {"Authorization": f"Bearer {key}"}),
        "right_bearer_lowercase_scheme": post(job_id, {"authorization": f"bearer {key}"}),
    }
    check("right_key_200", all(v == 200 for v in good.values()), good)
    mails_after = [p for p in glob.glob(os.path.join(os.environ.get("PVIZ_EMAIL_OUTPUT_DIR", "/tmp/pviz_emails"), "*"))
                   if job_id in Path(p).read_text(errors="replace")]
    check("no_second_email", len(mails_after) == 1, {"email_files": len(mails_after)})
    api_log = srv.stop()

    # 6. The key never appears in any output.
    texts = {"api-unset": (logs / "api-unset.log").read_text(errors="replace"), "api-set": api_log,
             "export-nokey": (logs / "export-worker-nokey.log").read_text(errors="replace"),
             "export-key": (logs / "export-worker-key.log").read_text(errors="replace")}
    leaks = [n for n, t in texts.items() if key in t]
    check("key_never_logged", not leaks, {"outputs_checked": sorted(texts), "leaks": leaks})

    # Clean up the private queue prefix.
    for k in store.r.scan_iter(match=f"{prefix}:*"):
        store.r.delete(k)

    passed = sum(r["ok"] for r in RESULTS)
    verdict = "PASS" if passed == len(RESULTS) else "FAIL"
    (out / "internal-api-auth.json").write_text(json.dumps(
        {"job_id": job_id, "results": RESULTS, "passed": passed, "total": len(RESULTS), "verdict": verdict},
        indent=2), encoding="utf-8")
    print(f"INTERNAL_API_AUTH={verdict} ({passed}/{len(RESULTS)})")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
