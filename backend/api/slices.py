# SPDX-License-Identifier: AGPL-3.0-only
# backend/api/slices.py
"""
Slices of a completed analysis (backend/pviz_engine/slicer; all 29 public slice ids).

  POST /api/slices                     admit a slice job (Idempotency-Key optional)
  GET  /api/slices/capabilities        the slice ids the slicer runs
  GET  /api/slices/{slice_job_id}      the slice job's manifest (download URLs re-signed)

A request identical to one the user already has (same source job, mode, output format,
slices and params) returns that slice job instead of running again, without new usage:
queued/running ones always, completed ones only if the running engine version produced
them. Otherwise the request is admitted like an analysis (services/admission.py, pool
"slices"): per-user concurrency and daily quota, global slot and daily ceiling.
"""
from __future__ import annotations

import json
import logging
import typing
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from deps import get_db
from jobs_queue import enqueue_slice_job
from s0.models import Job, SliceJob, User
from schemas.slices import SliceCapabilities, SliceId, SliceRequest, SliceResultManifest
from security import require_verified_user
from services.admission import admit, request_fingerprint
from services.api_errors import ApiError, not_found
from services.artifacts import refresh_slice_manifest_urls
from services.engine_identity import engine_version
from services.rate_limit import consume_user_budget, user_rate_limit

router = APIRouter(prefix="/api/slices", tags=["slices"])
log = logging.getLogger(__name__)

# Short-window per-user throttle in Valkey, in front of the database quotas.
slice_creation_rate_limit = user_rate_limit("slices", "PVIZ_SLICE_RATE_LIMIT", default="30/60")

# Newest identical requests considered for reuse.
_CACHE_CANDIDATES = 25


def _params_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        data = value.model_dump()
        return data if isinstance(data, dict) else {}
    return value if isinstance(value, dict) else {}


def _validate_slice_request(payload: SliceRequest) -> None:
    requested = set(payload.slices)
    if "blast-radius" in requested:
        data = _params_dict(payload.paramsBySlice.get("blast-radius"))
        if not str(data.get("targetNodeId") or "").strip():
            raise ApiError(422, "invalid_parameter", "blast-radius requires paramsBySlice['blast-radius'].targetNodeId.")
    if "symbol-detail" in requested:
        data = _params_dict(payload.paramsBySlice.get("symbol-detail"))
        if not str(data.get("symbol") or "").strip():
            raise ApiError(422, "invalid_parameter", "symbol-detail requires paramsBySlice['symbol-detail'].symbol.")
        if str(data.get("match") or "exact").strip() not in {"exact", "suffix", "contains"}:
            raise ApiError(422, "invalid_parameter", "symbol-detail match must be one of: exact, suffix, contains.")


def _canonical(payload: SliceRequest) -> tuple[list[str], dict[str, Any]]:
    """Stable form of a request: equivalent requests (slice order, key order) compare equal."""
    slices = sorted(str(s) for s in payload.slices)
    params = {str(k): _params_dict(v) for k, v in payload.paramsBySlice.items()}
    return slices, json.loads(json.dumps(params, sort_keys=True))


def _manifest_response(slice_job: SliceJob, user_id) -> dict[str, Any]:
    """Completed: the stored manifest with re-signed URLs (a per-user budget,
    PVIZ_SLICE_LINK_RATE_LIMIT; polling a running job spends nothing). Otherwise a polling response."""
    if slice_job.status == "completed" and isinstance(slice_job.manifest, dict):
        consume_user_budget("slice_links", "PVIZ_SLICE_LINK_RATE_LIMIT", "60/3600,300/86400", user_id)
        manifest = dict(slice_job.manifest)
        if manifest.get("status") == "completed":
            manifest["status"] = "complete"
        try:
            manifest = refresh_slice_manifest_urls(manifest)
        except Exception as exc:
            log.warning("could not refresh URLs for slice job %s: %r", slice_job.id, exc)
        return manifest
    # A failed job also names its outcome (SLICE_FAILED, SLICE_BUDGET_EXCEEDED: P7-optimize Gate F).
    # A completed job without a manifest: its outputs expired with the source job's artifacts
    # (services.reconciler retention); it names that instead of looking like an empty result.
    expired = slice_job.status == "completed" and slice_job.error_code == "ARTIFACT_EXPIRED"
    return {"sliceJobId": str(slice_job.id), "status": "complete" if slice_job.status == "completed" else slice_job.status,
            "expiresAt": None, "artifacts": [], "error": slice_job.error_message,
            "errorCode": slice_job.error_code if (slice_job.status == "failed" or expired) else None}


def _reusable(candidates: list[SliceJob], version: str) -> Optional[SliceJob]:
    for c in candidates:
        if c.status != "completed":
            return c
        if isinstance(c.manifest, dict) and c.manifest.get("engineVersion") == version:
            return c
    return None


@router.post("", response_model=SliceResultManifest,
             dependencies=[Depends(require_verified_user), Depends(slice_creation_rate_limit)])
def create_slice_job(
    payload: SliceRequest,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_user),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key", max_length=200),
) -> dict[str, Any]:
    _validate_slice_request(payload)
    try:
        bundle_job_id = UUID(payload.bundleJobId)
    except ValueError:
        raise ApiError(422, "invalid_parameter", "bundleJobId must be a job id (UUID).") from None
    source = db.execute(select(Job).where(Job.id == bundle_job_id, Job.user_id == current_user.id)).scalar_one_or_none()
    if source is None:
        raise not_found("Source job")
    if source.status != "completed" or not source.artifact_path:
        raise ApiError(409, "job_not_completed", "The source job has no completed analysis yet.")
    if source.artifacts_expire_at is not None and source.artifacts_expire_at <= datetime.now(timezone.utc):
        raise ApiError(410, "artifact_expired", "The source job's artifacts have expired and were deleted.")

    slices, params = _canonical(payload)
    candidates = db.execute(
        select(SliceJob).where(SliceJob.user_id == current_user.id, SliceJob.source_job_id == source.id,
                               SliceJob.mode == payload.mode, SliceJob.output_format == payload.outputFormat,
                               SliceJob.slices == slices, SliceJob.params == params,
                               SliceJob.status.in_(("queued", "running", "completed")))
        .order_by(SliceJob.created_at.desc()).limit(_CACHE_CANDIDATES)).scalars().all()
    existing = _reusable(list(candidates), engine_version())
    if existing is not None:
        db.rollback()
        return _manifest_response(existing, current_user.id)

    key = (idempotency_key or "").strip() or None
    admission = admit(
        db, user_id=current_user.id, kind="slice",
        create_target=lambda: SliceJob(user_id=current_user.id, source_job_id=source.id, mode=payload.mode,
                                       output_format=payload.outputFormat, slices=slices, params=params,
                                       status="queued"),
        idempotency_key=key,
        fingerprint=request_fingerprint({"source": str(source.id), "mode": payload.mode,
                                         "format": payload.outputFormat, "slices": slices,
                                         "params": params}) if key else None,
    )
    slice_job = admission.target
    if admission.replayed:
        response.headers["Idempotent-Replayed"] = "true"
        return _manifest_response(slice_job, current_user.id)
    try:
        enqueue_slice_job(str(slice_job.id))
    except Exception as e:
        log.warning("enqueue of slice job %s not confirmed (%r); the reconciler will dispatch it", slice_job.id, e)
    return {"sliceJobId": str(slice_job.id), "status": "queued", "expiresAt": None, "artifacts": [], "error": None,
            "errorCode": None}


@router.get("/capabilities", response_model=SliceCapabilities)
def get_slice_capabilities(current_user: User = Depends(require_verified_user)) -> dict[str, Any]:
    """Every public slice id (backend/pviz_engine/slicer). unavailableSliceIds is always empty."""
    return {"availableSliceIds": list(typing.get_args(SliceId)), "unavailableSliceIds": []}


@router.get("/{slice_job_id}", response_model=SliceResultManifest)
def get_slice_job(slice_job_id: UUID, db: Session = Depends(get_db),
                  current_user: User = Depends(require_verified_user)) -> dict[str, Any]:
    slice_job = db.execute(select(SliceJob).where(SliceJob.id == slice_job_id,
                                                  SliceJob.user_id == current_user.id)).scalar_one_or_none()
    if slice_job is None:
        raise not_found("Slice job")
    return _manifest_response(slice_job, current_user.id)
