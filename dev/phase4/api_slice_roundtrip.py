#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase4/api_slice_roundtrip.py - stored jobs stay usable through the real API and slice worker.

Runs INSIDE the backend image on the pviz-local internal network. For each
given completed job (bundles stored earlier, under either analyzer): as the
job's owner, GET /jobs/{id}/artifact-links, then POST /api/slices for every
public SliceId that needs no parameters. The API enqueues on the real `slices`
queue, so the stack's slice worker runs it (one slicer since P3; formerly whatever PVIZ_SLICER_ENGINE it
was started with; this script polls GET /api/slices/{id} until terminal.

Writes <out>/api-slice-roundtrip.json and <out>/.presigned-urls.tmp.json (the
host downloads and deletes it). Slice job ids are recorded so the slice-worker
log can be matched to the slicer engine that ran them.

usage: api_slice_roundtrip.py --jobs ID[,ID...] --out DIR
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import typing
import uuid
from pathlib import Path

sys.path.insert(0, "/app")

NEEDS_PARAMS = {"blast-radius", "symbol-detail"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--output-format", default="standard", choices=("standard",),
                    help="the API reuses an identical earlier request; vary this to force a new slice job")
    a = ap.parse_args()
    per_slice = 2 if a.output_format == "both" else 1
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    import main as app_main
    from fastapi.testclient import TestClient
    from api.auth import _build_jwt
    from db import SessionLocal
    from models import Job, User
    from schemas.slices import SliceId

    slices = [s for s in typing.get_args(SliceId) if s not in NEEDS_PARAMS]
    results, failures, presigned = {}, [], []
    with TestClient(app_main.app, raise_server_exceptions=False) as client:
        for jid in a.jobs.split(","):
            db = SessionLocal()
            job = db.get(Job, uuid.UUID(jid))
            user = db.get(User, job.user_id)
            db.expunge(user)
            db.close()
            auth = {"Authorization": f"Bearer {_build_jwt(user)}"}
            links = client.get(f"/jobs/{jid}/artifact-links", headers=auth)
            formats = (links.json() if links.status_code == 200 else {}).get("formats") or {}
            link_urls = [f.get("url") for f in formats.values() if isinstance(f, dict) and f.get("url")]
            presigned.extend(link_urls)
            r = client.post("/api/slices", headers=auth, json={"bundleJobId": jid, "mode": "full",
                                                               "slices": slices, "outputFormat": a.output_format})
            sid = (r.json() if r.status_code in (200, 201) else {}).get("sliceJobId")
            man, t0 = {}, time.monotonic()
            while sid and time.monotonic() - t0 < 600:
                g = client.get(f"/api/slices/{sid}", headers=auth)
                man = g.json() if g.status_code == 200 else {}
                if man.get("status") in ("complete", "failed", "expired"):
                    break
                time.sleep(2)
            arts = man.get("artifacts") or []
            presigned.extend(x.get("downloadUrl") for x in arts[:1])
            ok = (links.status_code == 200 and len(link_urls) >= 1 and bool(sid) and man.get("status") == "complete"
                  and sorted({x["sliceId"] for x in arts}) == sorted(slices) and len(arts) == per_slice * len(slices))
            results[jid] = {"ok": ok, "output_format": a.output_format, "artifact_links_http": links.status_code, "artifact_link_count": len(link_urls),
                            "slice_submit_http": r.status_code, "slice_job": sid, "status": man.get("status"),
                            "artifacts": len(arts), "wall_s": round(time.monotonic() - t0, 1),
                            "error": (man.get("error") or "")[:300]}
            if not ok:
                failures.append(jid)
            print(f"[{'PASS' if ok else 'FAIL'}] {jid} slice_job={sid} status={man.get('status')} artifacts={len(arts)}",
                  flush=True)
    (out / ".presigned-urls.tmp.json").write_text(json.dumps([u for u in presigned if u]))
    (out / "api-slice-roundtrip.json").write_text(json.dumps(results, indent=2))
    print(f"API_SLICE_ROUNDTRIP={'PASS' if not failures else 'FAIL'} ({len(results) - len(failures)}/{len(results)})")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
