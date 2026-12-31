# SPDX-License-Identifier: AGPL-3.0-only
# api/jobs.py
"""
Analysis jobs of the free service (validation/P4b/API_CONTRACT.md).

  POST /jobs/repo                  submit a repository from GitHub, GitLab.com or Bitbucket Cloud (Idempotency-Key optional)
  POST /jobs/github                the same for GitHub only, the original contract (kept as it was)
  GET  /jobs                       the user's jobs, newest first
  GET  /jobs/{job_id}              one job
  POST /jobs/{job_id}/cancel       queued: canceled at once; running: cancel_requested
  GET  /jobs/{job_id}/artifact-links   presigned links to the bundles and START_HERE
  GET  /jobs/{job_id}/slices       the slice jobs of one job

Submission is synchronous admission only (services/admission.py): no clone or scan runs in
the API. The worker measures the repository and enforces the limits.

Every route needs a verified account; another user's job is 404, like a missing one.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from deps import get_db
from jobs_queue import analysis_rq_job_id, discard_rq_job, enqueue_analysis_job
from s0.models import Job, SliceJob, UsageEvent, User
from schemas.jobs import (
    ArtifactLink,
    ArtifactLinksResponse,
    CancelResponse,
    CreateJobRequest,
    CreateRepoJobRequest,
    CreateJobResponse,
    JobListResponse,
    JobSummary,
    JobOut,
    SliceJobSummary,
)
from security import require_verified_user
from services import job_lifecycle as life
from services.admission import admit, request_fingerprint
from services.api_errors import ApiError, not_found
from services.artifacts import generate_artifact_download_url, stored_artifact_size
from services.download_links import DOWNLOAD_URL_EXPIRES_SECONDS
from services.job_outcomes import describe
from services.job_secrets import JobTokenUnavailable, discard_job_token, store_job_token
from services.rate_limit import RouteRateLimiter as RateLimiter, consume_user_budget, user_rate_limit
from services.repo_providers import validate_repo_submission, validate_token
from services.repo_validation import validate_github_token, validate_repo_request
from services.start_here import start_here_key

router = APIRouter(prefix="/jobs", tags=["jobs"])
log = logging.getLogger(__name__)

STANDARD_FORMAT = "pviz-llm-bundle@v1.1"     # deterministic bundle format id (a file-format contract)

# Short-window per-user throttle in Valkey, in front of the database quotas.
job_submission_rate_limit = user_rate_limit("jobs", "PVIZ_JOB_RATE_LIMIT", default="10/3600")


def _owned_job(db: Session, user: User, job_id: UUID, *, lock: bool = False) -> Job:
    q = select(Job).where(Job.id == job_id, Job.user_id == user.id)
    if lock:
        q = q.with_for_update()
    job = db.execute(q).scalar_one_or_none()
    if job is None:
        raise not_found("Job")
    return job


def _usage_states(db: Session, job_ids: list[UUID]) -> dict[UUID, str]:
    if not job_ids:
        return {}
    rows = db.execute(select(UsageEvent.job_id, UsageEvent.state).where(UsageEvent.job_id.in_(job_ids))).all()
    return {r[0]: r[1] for r in rows}


def _slice_summary(s: SliceJob) -> SliceJobSummary:
    # The slice vocabulary of the manifests (SliceResultManifest): "complete", not "completed".
    status = "complete" if s.status == "completed" else s.status
    return SliceJobSummary(id=str(s.id), source_job_id=str(s.source_job_id), mode=s.mode, status=status,
                           output_format=s.output_format, created_at=s.created_at, completed_at=s.completed_at,
                           error_message=s.error_message)


def _artifacts_live(job: Job, now: Optional[datetime] = None) -> bool:
    now = now or datetime.now(timezone.utc)
    return (job.status == "completed" and bool(job.artifact_path)
            and (job.artifacts_expire_at is None or job.artifacts_expire_at > now))


def _failure(job: Job) -> Optional[dict]:
    """The `failure` of a job that failed or was canceled (what it means for the user), else None. A job that completed
    with a note (ANALYSIS_PARTIAL and the like) is not a failure."""
    if job.status not in ("failed", "canceled"):
        return None
    return describe(job.error_code, job.error_detail)


def _summary(job: Job) -> Optional[JobSummary]:
    """The stored summary of a completed job, if it has one and it reads (a bad row must never make the job unreadable)."""
    if job.status != "completed" or not isinstance(job.result_summary, dict):
        return None
    try:
        return JobSummary.model_validate(job.result_summary)
    except ValueError:
        return None


def job_out(job: Job, usage_state: Optional[str] = None, slices: Optional[list[SliceJob]] = None) -> JobOut:
    return JobOut(
        id=job.id, status=job.status, repo_url=job.repo_url, provider=job.provider, branch=job.branch, created_at=job.created_at,
        started_at=job.started_at, completed_at=job.completed_at, cancel_requested_at=job.cancel_requested_at,
        canceled_at=job.canceled_at, error_code=job.error_code, error_message=job.error_message,
        failure=_failure(job), summary=_summary(job),
        file_count=job.file_count, sloc=job.sloc, retry_count=job.retry_count,
        artifacts_available=_artifacts_live(job), artifacts_expire_at=job.artifacts_expire_at,
        usage_state=usage_state, slices=[_slice_summary(s) for s in (slices or [])],
    )


# ------------------------------------------------------------------------------ submit

_SUBMIT_DEPENDENCIES = [
    # The verified gate runs first: an unverified request consumes no per-user budget.
    # Limiter outages fail open here: quotas and admission in PostgreSQL are authoritative.
    Depends(require_verified_user), Depends(RateLimiter(times=30, seconds=3600, fail_open=True)),
    Depends(job_submission_rate_limit),
]


@router.post("/github", response_model=CreateJobResponse, status_code=status.HTTP_201_CREATED,
             dependencies=_SUBMIT_DEPENDENCIES)
def create_github_job(
    payload: CreateJobRequest,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_user),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key", max_length=200),
) -> CreateJobResponse:
    """The GitHub-only contract, unchanged: POST /jobs/repo is the same submission for every provider."""
    try:
        repo_url, ref = validate_repo_request(payload.repo, payload.branch)
    except ValueError as e:                                   # RepoInputError and malformed input
        raise ApiError(422, "invalid_repository", str(e)) from None
    token: Optional[str] = None
    if payload.github_token is not None:
        try:
            token = validate_github_token(payload.github_token.get_secret_value())
        except ValueError as e:                               # the message never contains the value
            raise ApiError(422, "invalid_token", str(e)) from None
    return _submit(provider="github", repo_url=repo_url, ref=ref, token=token, response=response, db=db,
                   current_user=current_user, idempotency_key=idempotency_key)


@router.post("/repo", response_model=CreateJobResponse, status_code=status.HTTP_201_CREATED,
             dependencies=_SUBMIT_DEPENDENCIES)
def create_repo_job(
    payload: CreateRepoJobRequest,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_user),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key", max_length=200),
) -> CreateJobResponse:
    """Submit a repository from GitHub, GitLab.com or Bitbucket Cloud (services/repo_providers.py has the rules)."""
    try:
        provider, repo_url, ref = validate_repo_submission(payload.repo, payload.branch, payload.provider)
    except ValueError as e:                                   # RepoInputError and malformed input
        raise ApiError(422, "invalid_repository", str(e)) from None
    token: Optional[str] = None
    if payload.access_token is not None:
        try:
            token = validate_token(provider, payload.access_token.get_secret_value())
        except ValueError as e:                               # the message never contains the value
            raise ApiError(422, "invalid_token", str(e)) from None
    return _submit(provider=provider.key, repo_url=repo_url, ref=ref, token=token, response=response, db=db,
                   current_user=current_user, idempotency_key=idempotency_key)


def _submit(*, provider: str, repo_url: str, ref: Optional[str], token: Optional[str], response: Response,
            db: Session, current_user: User, idempotency_key: Optional[str]) -> CreateJobResponse:
    """Admit and queue one validated submission (everything after the input checks, the same for every provider)."""
    key = (idempotency_key or "").strip() or None
    # A private repository's token is stored (encrypted, short-lived, services/job_secrets.py) under the
    # job's id BEFORE the job exists, and removed on every path that does not create that job.
    job_id = uuid.uuid4()
    if token is not None:
        try:
            store_job_token(job_id, token)
        except JobTokenUnavailable:
            raise ApiError(503, "private_repositories_unavailable",
                           "Private repository analysis is temporarily unavailable. Try again later, or "
                           "analyze a public repository.", retry_after=300) from None
    try:
        admission = admit(
            db, user_id=current_user.id, kind="analysis",
            create_target=lambda: Job(id=job_id, user_id=current_user.id, repo_url=repo_url, provider=provider,
                                      branch=ref, status="queued", max_retries=_max_retries()),
            idempotency_key=key,
            fingerprint=request_fingerprint({"repo": repo_url, "branch": ref, "private": token is not None,
                                             **({"provider": provider} if provider != "github" else {})})
            if key else None,
        )
    except BaseException:
        if token is not None:
            discard_job_token(job_id)
        raise
    job = admission.target
    if token is not None and (admission.replayed or job.id != job_id):
        discard_job_token(job_id)                              # an idempotent replay: another job answered
    if admission.replayed:
        response.status_code = status.HTTP_200_OK
        response.headers["Idempotent-Replayed"] = "true"
        dispatch = "replayed"
    else:
        try:
            enqueue_analysis_job(str(job.id), attempt=0)
            dispatch = "queued"
        except Exception as e:
            # The broker may or may not have the entry (a timeout is ambiguous). The job is
            # admitted either way; the reconciler (re)enqueues under the same deterministic id
            # and the worker's fenced claim runs it at most once.
            log.warning("enqueue of job %s not confirmed (%r); the reconciler will dispatch it", job.id, e)
            dispatch = "deferred"
    db.refresh(job)
    out = job_out(job, _usage_states(db, [job.id]).get(job.id))
    return CreateJobResponse(**out.model_dump(), dispatch=dispatch)


def _max_retries() -> int:
    from settings import settings
    return max(0, min(int(settings.pviz_max_job_retries), 10))


# ------------------------------------------------------------------------------ read

@router.get("", response_model=JobListResponse, summary="The user's jobs, newest first")
def list_jobs(skip: int = 0, limit: int = 50, db: Session = Depends(get_db),
              current_user: User = Depends(require_verified_user)) -> JobListResponse:
    skip, limit = max(skip, 0), min(max(limit, 1), 200)
    total = db.execute(select(func.count()).select_from(Job).where(Job.user_id == current_user.id)).scalar_one()
    jobs = db.execute(select(Job).where(Job.user_id == current_user.id).order_by(Job.created_at.desc())
                      .offset(skip).limit(limit)).scalars().all()
    ids = [j.id for j in jobs]
    states = _usage_states(db, ids)
    slices: dict[UUID, list[SliceJob]] = {}
    if ids:
        for s in db.execute(select(SliceJob).where(SliceJob.user_id == current_user.id,
                                                   SliceJob.source_job_id.in_(ids))
                            .order_by(SliceJob.created_at.desc())).scalars():
            slices.setdefault(s.source_job_id, []).append(s)
    return JobListResponse(total=total, items=[job_out(j, states.get(j.id), slices.get(j.id)) for j in jobs])


@router.get("/{job_id}", response_model=JobOut, summary="One job")
def get_job_detail(job_id: UUID, db: Session = Depends(get_db),
                   current_user: User = Depends(require_verified_user)) -> JobOut:
    job = _owned_job(db, current_user, job_id)
    slices = db.execute(select(SliceJob).where(SliceJob.source_job_id == job.id)
                        .order_by(SliceJob.created_at.desc())).scalars().all()
    return job_out(job, _usage_states(db, [job.id]).get(job.id), slices)


@router.get("/{job_id}/slices", summary="The slice jobs of one job")
def list_job_slices(job_id: UUID, db: Session = Depends(get_db),
                    current_user: User = Depends(require_verified_user)) -> dict:
    job = _owned_job(db, current_user, job_id)
    slices = db.execute(select(SliceJob).where(SliceJob.source_job_id == job.id)
                        .order_by(SliceJob.created_at.desc())).scalars().all()
    return {"source_job_id": str(job.id), "slices": [_slice_summary(s).model_dump(mode="json") for s in slices]}


# ------------------------------------------------------------------------------ cancel

@router.post("/{job_id}/cancel", response_model=CancelResponse)
def cancel_job(job_id: UUID, db: Session = Depends(get_db),
               current_user: User = Depends(require_verified_user)) -> CancelResponse:
    """queued: canceled now (reservation released, slot freed, queue entry discarded);
    running: cancel_requested (the worker stops at its next checkpoint; if it is gone, the
    reconciler completes the cancellation when the lease expires)."""
    job = _owned_job(db, current_user, job_id, lock=True)
    if job.status == "queued":
        attempt = job.retry_count
        db.rollback()
        if life.finish(db, "analysis", job_id, generation=None, status="canceled", usage_state="released",
                       error_code="CANCELED", error_message="Canceled by user before it started.",
                       from_statuses=("queued",), require_holder=False):
            discard_rq_job(analysis_rq_job_id(str(job_id), attempt))
            discard_job_token(job_id)
            return CancelResponse(status="canceled")
        job = _owned_job(db, current_user, job_id, lock=True)     # it moved on meanwhile
    if job.status == "running":
        job.status = "cancel_requested"
        job.cancel_requested_at = datetime.now(timezone.utc)
        db.commit()
        return CancelResponse(status="cancel_requested")
    if job.status in ("cancel_requested", "canceled"):
        db.rollback()
        return CancelResponse(status=job.status)
    db.rollback()
    raise ApiError(409, "job_not_cancelable", f"A {job.status} job cannot be canceled.")


# ------------------------------------------------------------------------------ artifacts

def _no_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    response.headers["Vary"] = "Authorization"


@router.get(
    "/{job_id}/artifact-links",
    response_model=ArtifactLinksResponse,
    dependencies=[Depends(RateLimiter(times=10, seconds=60)), Depends(RateLimiter(times=200, seconds=86400))],
)
def get_job_artifact_links(job_id: UUID, response: Response, prefer: str = "both", db: Session = Depends(get_db),
                           current_user: User = Depends(require_verified_user)) -> ArtifactLinksResponse:
    """Presigned download links (PVIZ_ARTIFACT_URL_TTL_SECONDS). Fetch them when needed:
    they are not stored."""
    _no_cache(response)
    prefer = (prefer or "both").strip().lower()
    if prefer not in ("standard", "both"):   # "both" is kept for callers that send it; there is one bundle now
        raise ApiError(422, "invalid_parameter", "prefer must be one of: standard, both")
    job = _owned_job(db, current_user, job_id)
    if job.status != "completed":
        raise ApiError(409, "job_not_completed", f"The job is {job.status}; artifacts exist only for completed jobs.")
    if not job.artifact_path or (job.artifacts_expire_at is not None
                                 and job.artifacts_expire_at <= datetime.now(timezone.utc)):
        raise ApiError(410, "artifact_expired", "The artifacts of this job have expired and were deleted.")
    # Bundle downloads are the storage-egress cost: a per-user budget (PVIZ_ARTIFACT_LINK_RATE_LIMIT).
    consume_user_budget("artifact_links", "PVIZ_ARTIFACT_LINK_RATE_LIMIT", "10/3600,30/86400", current_user.id)
    ttl = int(DOWNLOAD_URL_EXPIRES_SECONDS)
    formats: dict[str, ArtifactLink] = {}
    try:
        formats["standard"] = ArtifactLink(url=generate_artifact_download_url(job.artifact_path, expires_seconds=ttl),
                                           artifact_key=job.artifact_path, size_bytes=job.artifact_size_bytes,
                                           format=STANDARD_FORMAT)
    except Exception:
        raise ApiError(503, "artifact_unavailable", "Artifact storage is unavailable. Try again.", retry_after=30) \
            from None
    if not formats:
        raise ApiError(404, "artifact_unavailable", f"No {prefer} artifact exists for this job.")
    start_here = None
    key = start_here_key(job.artifact_path)
    try:
        size = stored_artifact_size(key)
        if size is not None:
            start_here = ArtifactLink(url=generate_artifact_download_url(key, expires_seconds=ttl), artifact_key=key,
                                      size_bytes=size, format="pviz-start-here", content_type="text/plain")
    except Exception as e:
        log.warning("START_HERE lookup failed for %s: %r", key, e)
    return ArtifactLinksResponse(job_id=str(job.id), expires_seconds=ttl, artifacts_expire_at=job.artifacts_expire_at,
                                 formats=formats, start_here=start_here)
