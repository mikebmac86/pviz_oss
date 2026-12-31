# SPDX-License-Identifier: AGPL-3.0-only
# workers/slice_task.py
"""
The slice worker task (RQ queue "slices"): one admitted slice job.

    run_slice_job(slice_job_id)

Same fenced lifecycle as the analysis worker (services/job_lifecycle.py): claim queued ->
running only while the slices-pool slot holds the slice job at its generation; the run
lease covers the whole bounded slicer run (PVIZ_SLICE_JOB_BUDGET_SECONDS + grace), so no
heartbeat is needed. Outcomes:

  completed  usage consumed   manifest stored (engine version recorded for cache reuse)
  failed     usage released   source job missing / not completed / artifacts expired,
                              slicer error, no output                    (SLICE_FAILED)
  failed     usage rejected   a command exceeded its time budget and was stopped; the
                              error names the slice and the budget (SLICE_BUDGET_EXCEEDED)
  (fenced)   —                the reconciler reclaimed the slot: uploaded outputs are deleted
"""
from __future__ import annotations

import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from db import SessionLocal
from s0.models import Job, SliceJob
from schemas.slices import SliceRequest
from services import job_lifecycle as life
from services.artifacts import (
    delete_slice_artifacts,
    download_artifact_to_file,
    download_side_files,
    save_slice_artifacts_bundle,
)
from services.slice_outputs import collect_slice_outputs
from services.slice_runner import SLICE_JOB_BUDGET_SECONDS, SliceBudgetExceeded, SliceRunnerError, run_slice_request


def _backend_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _slice_work_root() -> Path:
    return Path("/tmp/pviz_slices")


RUN_LEASE = timedelta(seconds=SLICE_JOB_BUDGET_SECONDS + 300)


def _finish(db, claim, *, status: str, usage: str, message: str | None, manifest=None,
            code: str = "SLICE_FAILED") -> bool:
    fields = {"manifest": manifest} if manifest is not None else None
    done = life.finish(db, "slice", claim.target.id, generation=claim.generation, status=status, usage_state=usage,
                       error_code=None if status == "completed" else code, error_message=message,
                       fields=fields)
    print(f"[SLICE_WORKER] SliceJob {claim.target.id}: {status} usage={usage} "
          f"({'recorded' if done else 'not recorded: no longer the holder'})")
    return done


def run_slice_job(slice_job_id: str) -> None:
    db = SessionLocal()
    work_dir: Path | None = None
    claim = None
    manifest = None
    try:
        claim = life.claim(db, "slice", uuid.UUID(str(slice_job_id)), run_lease=RUN_LEASE)
        if claim is None:
            print(f"[SLICE_WORKER] SliceJob {slice_job_id}: not claimable; nothing to do.")
            return
        slice_job: SliceJob = claim.target
        source_job = db.get(Job, slice_job.source_job_id)
        db.rollback()
        now = datetime.now(timezone.utc)
        problem = (
            "Source analysis job not found." if source_job is None else
            "Source job ownership mismatch." if source_job.user_id != slice_job.user_id else
            "Source job is not completed." if source_job.status != "completed" else
            "No standard artifact is available for this source job." if not source_job.artifact_path else
            "The source job's artifacts have expired." if (source_job.artifacts_expire_at is not None
                                                             and source_job.artifacts_expire_at <= now) else None
        )
        if problem:
            _finish(db, claim, status="failed", usage="released", message=problem)
            return

        payload = SliceRequest(bundleJobId=str(source_job.id), mode=slice_job.mode, slices=list(slice_job.slices),
                               outputFormat=slice_job.output_format, paramsBySlice=dict(slice_job.params or {}))
        work_dir = _slice_work_root() / str(slice_job.user_id) / str(source_job.id) / str(slice_job.id)
        output_dir, bundle_path = work_dir / "outputs", work_dir / "bundle.json"

        download_artifact_to_file(artifact_key=str(source_job.artifact_path), destination_path=bundle_path)
        side_states = download_side_files(standard_key=str(source_job.artifact_path), bundle_path=bundle_path)
        print(f"[SLICE_WORKER] Side files for slice_job={slice_job.id}: {side_states}")

        executed = run_slice_request(request=payload, bundle_path=bundle_path, output_dir=output_dir,
                                     backend_root=_backend_root())
        engine_version = executed[0]["engine_version"] if executed else None
        output_records = collect_slice_outputs(output_dir=output_dir, requested_slices=list(slice_job.slices))
        if not output_records:
            raise SliceRunnerError("Slice commands completed, but no output files were found.")

        if not life.still_holder(db, "slice", slice_job.id, claim.generation):
            print(f"[SLICE_WORKER] SliceJob {slice_job.id}: fenced before publishing; nothing published.")
            return
        manifest = save_slice_artifacts_bundle(artifact_paths=output_records, source_job_id=str(source_job.id),
                                               slice_job_id=str(slice_job.id), user_id=str(slice_job.user_id),
                                               engine_version=engine_version)
        if not _finish(db, claim, status="completed", usage="consumed", message=None, manifest=manifest):
            delete_slice_artifacts(manifest)
            return
        print(f"[SLICE_WORKER] Completed slice_job={slice_job.id} artifacts={len(manifest.get('artifacts', []))}")

    except SliceBudgetExceeded as exc:
        print(f"[SLICE_WORKER] Slice budget exceeded for {slice_job_id}: {exc}")
        if claim is not None:
            _finish(db, claim, status="failed", usage="rejected", message=str(exc), code=exc.code)
    except SliceRunnerError as exc:
        print(f"[SLICE_WORKER] Slice runner failed for {slice_job_id}: {exc!r}")
        if claim is not None:
            _finish(db, claim, status="failed", usage="released", message=str(exc))
    except Exception as exc:
        print(f"[SLICE_WORKER] Unhandled failure for {slice_job_id}: {exc!r}")
        if claim is not None and not _finish(db, claim, status="failed", usage="released",
                                             message=f"Slice job failed: {exc!r}") and manifest:
            delete_slice_artifacts(manifest)
    finally:
        if work_dir is not None:
            shutil.rmtree(work_dir, ignore_errors=True)
        db.close()
        print(f"[SLICE_WORKER] Finished run_slice_job for {slice_job_id}")
