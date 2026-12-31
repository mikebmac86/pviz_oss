#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/baseline/e2e_flow.py - end-to-end functional baseline (Phase 0).

Runs INSIDE the backend-api container. Exercises the real services over the
internal network:

  1. auth:   POST /auth/signup -> verification email (file mode) -> POST /auth/verify
             -> POST /auth/login -> GET /auth/me
  2. job:    a Job row is inserted directly (test data only; the public creation
             endpoint requires https://github.com and a network clone, which the
             isolated stack forbids). It is a TOKENS job with 0 tokens charged and
             pre-scan counts from services.repo_scan.shallow_clone_and_measure.
             It is enqueued with jobs_queue.enqueue_analysis_job (real RQ path)
             and observed through GET /jobs/{id} until terminal.
  3. artifacts: GET /jobs/{id}/artifact-links (presigned URLs must target localhost:9000)
  4. llm:    dummy LLM worker + HTTP export worker -> GET /jobs/{id}/llm-result
  5. slices: POST /api/slices (all 18 ids) -> slice worker -> GET /api/slices/{id}
  6. email:  completion email written by the worker (file mode)

No billing, auth or application code is modified. Tokens/presigned signatures
are never written to the report (masked). Output: /baseline/e2e/e2e-result.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import typing
import uuid
from pathlib import Path
from urllib.parse import urlsplit

APP = Path("/app")
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import httpx  # noqa: E402

API = "http://backend-api:8000"
EMAIL_DIR = Path(os.environ.get("PVIZ_EMAIL_OUTPUT_DIR", "/tmp/pviz_emails"))


def mask_url(u: str) -> str:
    # Stop at quotes/whitespace too: this also runs over serialized JSON.
    return re.sub(r"(X-Amz-(Signature|Credential|Security-Token)=)[^&\"\s]+", r"\1<masked>", u or "")


class Steps:
    def __init__(self):
        self.steps = []

    def record(self, name, ok, t0, **info):
        self.steps.append({"step": name, "ok": bool(ok), "wall_s": round(time.monotonic() - t0, 3), **info})
        print(f"[e2e] {name}: {'OK' if ok else 'FAIL'} {info.get('note', '')}", flush=True)
        return ok


def poll(fn, timeout_s, interval=2.0):
    end = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < end:
        last = fn()
        if last is not None:
            return last
        time.sleep(interval)
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", default="polyglot-mini")
    ap.add_argument("--out", default="/baseline/e2e")
    ap.add_argument("--job-timeout", type=int, default=1800)
    ap.add_argument("--reference-slices", action="store_true",
                    help="also request the 7 reference-only slice ids: they must complete when "
                         "/api/slices/capabilities lists them, and be refused with 422 otherwise")
    ap.add_argument("--db-user", action="store_true",
                    help="create the verified test user directly in the database and mint its JWT, instead "
                         "of signup/verify/login (for when the API's signup rate limit is exhausted; the "
                         "limiter is never reset). All later steps are unchanged.")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    s = Steps()
    result: dict = {"fixture": args.fixture, "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    client = httpx.Client(base_url=API, timeout=60)

    # ---------------------------------------------------------------- 1. auth
    # RFC 2606 example.com: EmailStr rejects special-use TLDs such as .invalid, and
    # file-mode email means nothing is ever sent.
    email = f"phase0-{uuid.uuid4().hex[:8]}@example.com"
    password = uuid.uuid4().hex  # throwaway, never written out
    if args.db_user:
        return run_after_auth(args, out, s, result, client, email, *db_user_jwt(email, password))
    t0 = time.monotonic()
    r = client.post("/auth/signup", json={"email": email, "password": password})
    s.record("auth.signup", r.status_code == 201, t0, http=r.status_code)

    t0 = time.monotonic()

    def find_token():
        for f in sorted(EMAIL_DIR.glob(f"*{email.replace('@', '_at_')}*")):
            m = re.search(r"verify\?token=([A-Za-z0-9_\-\.]+)", f.read_text(encoding="utf-8", errors="replace"))
            if m:
                return m.group(1)
        return None

    vtoken = poll(find_token, 30, 1)
    s.record("auth.verification_email_file", bool(vtoken), t0, note="token found in file-mode email" if vtoken else "")
    if vtoken:
        t0 = time.monotonic()
        r = client.post("/auth/verify", json={"token": vtoken})
        s.record("auth.verify", r.status_code == 200, t0, http=r.status_code)

    t0 = time.monotonic()
    r = client.post("/auth/login", json={"email": email, "password": password})
    jwt = r.json().get("access_token") if r.status_code == 200 else None
    s.record("auth.login", bool(jwt), t0, http=r.status_code)
    if not jwt:
        result["steps"] = s.steps
        (out / "e2e-result.json").write_text(json.dumps(result, indent=2))
        print("E2E=FAIL")
        return 1
    return run_after_auth(args, out, s, result, client, email, jwt)


def db_user_jwt(email: str, password: str):
    """A verified user created directly in the database (test data), and its JWT."""
    from api.auth import _build_jwt
    from bank_ops import _ensure_token_bank
    from db import SessionLocal
    from models import PlanEnum, User
    from security import hash_password

    db = SessionLocal()
    u = User(email=email, password_hash=hash_password(password), plan=PlanEnum.FREE, is_active=True)
    u.is_verified = True
    db.add(u)
    db.flush()
    _ensure_token_bank(db, u.id)
    db.commit()
    db.refresh(u)
    jwt = _build_jwt(u)
    db.close()
    return (jwt,)


def run_after_auth(args, out, s, result, client, email, jwt) -> int:
    result["auth_mode"] = "db-user (signup/verify/login skipped)" if args.db_user else "api"
    auth = {"Authorization": f"Bearer {jwt}"}
    t0 = time.monotonic()
    r = client.get("/auth/me", headers=auth)
    me = r.json() if r.status_code == 200 else {}
    s.record("auth.me", r.status_code == 200 and me.get("email") == email, t0,
             http=r.status_code, is_verified=me.get("is_verified"))

    # ---------------------------------------------------------------- 2. job
    from db import SessionLocal
    from jobs_queue import enqueue_analysis_job
    from models import Job, JobPricingChoiceEnum, JobStatusEnum, User
    from services.repo_scan import shallow_clone_and_measure

    repo_url = f"file:///fixtures/git/{args.fixture}.git"
    t0 = time.monotonic()
    fc, sloc, _cov, _langs = shallow_clone_and_measure(repo_url, "main", None, None)
    s.record("job.prescan", fc > 0, t0, file_count=fc, sloc=sloc)

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == email).one()
        job = Job(user_id=user.id, repo_url=repo_url, branch="main",
                  status=JobStatusEnum.QUEUED_PRECHECK, pricing_choice=JobPricingChoiceEnum.TOKENS,
                  estimated_tokens=0, tokens_charged=0, pre_file_count=fc, pre_sloc=sloc,
                  questions_json=json.dumps(["What are the main modules?",
                                             "Which files have the most dependencies?"]))
        db.add(job)
        db.commit()
        job_id = str(job.id)
    finally:
        db.close()
    result["job_id"] = job_id

    t0 = time.monotonic()
    enqueue_analysis_job(job_id)
    s.record("job.enqueue", True, t0)

    t0 = time.monotonic()
    timeline = []

    def job_terminal():
        r = client.get(f"/jobs/{job_id}", headers=auth)
        if r.status_code != 200:
            return None
        st = str(r.json().get("status"))
        if not timeline or timeline[-1][1] != st:
            timeline.append((round(time.monotonic() - t0, 1), st))
        return r.json() if st in ("completed", "failed", "canceled") else None

    detail = poll(job_terminal, args.job_timeout, 3)
    ok = bool(detail) and detail.get("status") == "completed"
    s.record("job.run_to_terminal", ok, t0, status=(detail or {}).get("status"),
             error_code=(detail or {}).get("error_code"), error_message=((detail or {}).get("error_message") or "")[:500],
             status_timeline=timeline)
    result["job_detail_keys"] = sorted((detail or {}).keys())

    # ---------------------------------------------------------------- 3. artifacts
    t0 = time.monotonic()
    r = client.get(f"/jobs/{job_id}/artifact-links", headers=auth)
    links = r.json() if r.status_code == 200 else {}
    urls = re.findall(r"https?://[^\s\"']+", json.dumps(links))
    hosts = sorted({urlsplit(u).netloc for u in urls})
    s.record("artifacts.links", r.status_code == 200 and urls and hosts == ["localhost:9000"], t0,
             http=r.status_code, url_hosts=hosts, url_count=len(urls))
    result["artifact_links_masked"] = [mask_url(u) for u in urls]
    # Unmasked URLs are needed by the host-side download check; written to a
    # separate file that the orchestrator deletes after use.
    (out / ".presigned-urls.tmp.json").write_text(json.dumps(urls))

    # ---------------------------------------------------------------- 4. llm
    t0 = time.monotonic()

    def llm_done():
        r = client.get(f"/jobs/{job_id}/llm-result", headers=auth)
        if r.status_code == 200:
            body = r.json()
            # `result` is always present (with null fields), so only llm_status is terminal.
            st = str(body.get("llm_status") or "")
            if st in ("done", "failed"):
                res = body.get("result") or {}
                return {"http": 200, "status": st, "result_artifact_key_set": bool(res.get("artifact_key")),
                        "result_size_bytes": res.get("size_bytes"), "error": body.get("error")}
        return None

    llm = poll(llm_done, 300, 3)
    s.record("llm.dummy_result", bool(llm) and llm.get("status") != "failed", t0, **(llm or {"note": "timeout"}))

    # ---------------------------------------------------------------- 5. slices
    from schemas.slices import SliceId
    slice_ids = list(typing.get_args(SliceId))
    t0 = time.monotonic()
    payload = {"bundleJobId": job_id, "mode": "full",
               # the 7 framework/call-graph/test-impact ids run in --reference-slices (they need params)
               "slices": [x for x in slice_ids if x not in ("blast-radius", "symbol-detail")
                          and x not in REFERENCE_SLICE_PARAMS],
               "outputFormat": "both"}
    r = client.post("/api/slices", json=payload, headers=auth)
    sj = r.json() if r.status_code in (200, 201) else {}
    slice_job_id = sj.get("sliceJobId")
    s.record("slices.submit", bool(slice_job_id), t0, http=r.status_code,
             note=("" if slice_job_id else r.text[:300]), slice_count=len(payload["slices"]))
    if slice_job_id:
        t0 = time.monotonic()

        def slice_terminal():
            r = client.get(f"/api/slices/{slice_job_id}", headers=auth)
            if r.status_code != 200:
                return None
            st = str(r.json().get("status"))
            return r.json() if st in ("complete", "failed", "expired") else None

        man = poll(slice_terminal, 900, 3)
        st = (man or {}).get("status")
        arts = (man or {}).get("artifacts") or []
        s.record("slices.run_to_terminal", st == "complete", t0, status=st,
                 artifact_count=len(arts), error=((man or {}).get("error") or "")[:500])
        result["slice_manifest_masked"] = json.loads(mask_url(json.dumps(man or {})))

    if args.reference_slices:
        reference_slices(client, auth, job_id, s, result, poll, out)

    # ---------------------------------------------------------------- 6. email
    t0 = time.monotonic()
    mails = sorted(p.name for p in EMAIL_DIR.glob(f"*{email.replace('@', '_at_')}*"))
    # API signup: verification + completion email. --db-user never signs up, so
    # only the completion email exists.
    expected_mails = 1 if args.db_user else 2
    s.record("email.files_written", len(mails) >= expected_mails, t0, files=mails, expected=expected_mails)

    result["steps"] = s.steps
    result["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    (out / "e2e-result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    passed = sum(x["ok"] for x in s.steps)
    print(f"E2E={'PASS' if passed == len(s.steps) else 'FAIL'} ({passed}/{len(s.steps)})")
    return 0 if passed == len(s.steps) else 1


REFERENCE_SLICE_PARAMS = {
    "affected-tests": {"symbol": "main", "match": "suffix"},
    "call-diagnostics": {"status": ["all"], "maxRows": 50},
    "framework-detail": {"target": "main", "match": "suffix"},
    "framework-diagnostics": {},
    "framework-inventory": {"maxRows": 50},
    "framework-path": {"target": "main", "match": "suffix"},
    "framework-summary": {},
}


def reference_slices(client, auth, job_id, s, result, poll, out) -> None:
    """The 7 reference-only slice ids through the real API: completed, with a
    standard and a compressed artifact each, when the configured slicer
    provides them; refused with 422 before any job is created when it doesn't.
    The artifact URLs go to <out>/.presigned-reference-slices.tmp.json for a
    host download (presigned URLs target the host's loopback MinIO)."""
    t0 = time.monotonic()
    cap = client.get("/api/slices/capabilities", headers=auth)
    available = set((cap.json() if cap.status_code == 200 else {}).get("availableSliceIds") or [])
    ids = sorted(REFERENCE_SLICE_PARAMS)
    payload = {"bundleJobId": job_id, "mode": "full", "slices": ids, "outputFormat": "both",
               "paramsBySlice": REFERENCE_SLICE_PARAMS}
    r = client.post("/api/slices", json=payload, headers=auth)
    if not set(ids) <= available:
        s.record("slices.reference_refused_without_reference_slicer",
                 cap.status_code == 200 and r.status_code == 422 and "reference slicer" in r.text, t0,
                 capabilities_http=cap.status_code, http=r.status_code, detail=r.text[:300])
        return
    sid = (r.json() if r.status_code == 200 else {}).get("sliceJobId")
    s.record("slices.reference_submit", bool(sid), t0, capabilities_http=cap.status_code, http=r.status_code,
             note=("" if sid else r.text[:300]), slice_count=len(ids))
    if not sid:
        return
    t0 = time.monotonic()

    def terminal():
        g = client.get(f"/api/slices/{sid}", headers=auth)
        return g.json() if g.status_code == 200 and g.json().get("status") in ("complete", "failed") else None

    man = poll(terminal, 900, 3) or {}
    arts = man.get("artifacts") or []
    ok_ids = sorted({a.get("sliceId") for a in arts})
    (out / ".presigned-reference-slices.tmp.json").write_text(json.dumps([a.get("downloadUrl") for a in arts]))
    s.record("slices.reference_run_to_terminal", man.get("status") == "complete" and ok_ids == ids
             and len(arts) == 2 * len(ids), t0, status=man.get("status"),
             artifact_count=len(arts), error=(man.get("error") or "")[:500])
    result["reference_slice_manifest_masked"] = json.loads(mask_url(json.dumps(man)))


if __name__ == "__main__":
    sys.exit(main())
