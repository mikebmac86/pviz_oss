# SPDX-License-Identifier: AGPL-3.0-only
# schemas/jobs.py
"""Request and response bodies of the jobs API (validation/P4b/API_CONTRACT.md)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, constr

JobStatus = Literal["queued", "running", "completed", "failed", "cancel_requested", "canceled"]
UsageState = Literal["reserved", "consumed", "released", "rejected"]


class CreateJobRequest(BaseModel):
    """A GitHub repository: "owner/name" or a github.com URL (optionally with /tree/<ref>), an
    optional branch, tag or commit, and, for a private repository only, a GitHub access token
    with read access (`github_token`). The token is a credential: it is held as a SecretStr, never
    stored in the database or the queue, never echoed back, and is encrypted and short-lived while
    the job waits (services/job_secrets.py). No other field is accepted: every field of the retired
    commercial contract is refused with 422 (API_CONTRACT.md lists them)."""
    model_config = ConfigDict(extra="forbid")

    repo: constr(strip_whitespace=True, min_length=1, max_length=300)
    branch: Optional[constr(strip_whitespace=True, min_length=1, max_length=255)] = None
    github_token: Optional[SecretStr] = None


ProviderKey = Literal["github", "gitlab", "bitbucket"]


class CreateRepoJobRequest(BaseModel):
    """A repository on GitHub, GitLab.com or Bitbucket Cloud: its https URL on one of those hosts, or "owner/name"
    ("group/subgroup/name" on GitLab) together with `provider` (GitHub when omitted). An optional branch, tag or
    commit, and, for a private repository only, an access token with read access (`access_token`, in that provider's
    format). The token is a credential and is handled exactly as `github_token` is (see CreateJobRequest). No other field
    is accepted."""
    model_config = ConfigDict(extra="forbid")

    repo: constr(strip_whitespace=True, min_length=1, max_length=300)
    provider: Optional[ProviderKey] = None
    branch: Optional[constr(strip_whitespace=True, min_length=1, max_length=255)] = None
    access_token: Optional[SecretStr] = None


class ArtifactLink(BaseModel):
    url: str
    artifact_key: str
    size_bytes: Optional[int] = None
    format: str
    content_type: str = "application/json"


class SliceJobSummary(BaseModel):
    id: str
    source_job_id: str
    mode: str
    status: str
    output_format: str
    created_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None


FailureCategory = Literal["repository", "access", "limits", "service", "canceled"]
NextStep = Literal["check_address", "add_token", "see_limits", "reduce_scope", "try_again", "try_later", "send_feedback"]


class JobMeasured(BaseModel):
    """The numbers behind a size failure, as measured when the job failed (services.job_outcomes)."""
    kind: Literal["sloc", "files", "bytes"]
    value: int
    limit: int
    unit: str
    language_mix: Optional[dict[str, float]] = None   # sloc only: language -> percent of the lines in scope
    rule: Optional[str] = None                        # sloc only: which limit applied (one for all, by language mix, ...)


class JobFailure(BaseModel):
    """What a failed job means for the person who submitted it. Whose side (`category`), whether submitting the same
    repository again could succeed (`retryable`), what to do (`next_step`, a key: the wording is the client's) and,
    for a size failure, the numbers."""
    category: FailureCategory
    retryable: bool
    next_step: NextStep
    measured: Optional[JobMeasured] = None


class JobCycles(BaseModel):
    groups: int      # strongly connected groups of files that depend on each other
    largest: int     # files in the largest group


class JobCalls(BaseModel):
    """Where the call sites of a finished analysis went. `in_repo_pct` is resolved / (resolved + ambiguous + unresolved),
    the calls that could reach the repository's own code; libraries and calls decided at run time are not part of it."""
    scope: Literal["production", "combined"]
    sites: int
    resolved: int
    external: int
    ambiguous: int
    unresolved: int
    dynamic: int
    macro: int = 0
    in_repo_pct: Optional[int] = None


class JobSummary(BaseModel):
    """What a completed analysis found, in brief (jobs.result_summary). Either part may be absent."""
    cycles: Optional[JobCycles] = None
    calls: Optional[JobCalls] = None


class JobOut(BaseModel):
    id: UUID
    status: JobStatus
    repo_url: str
    provider: ProviderKey = "github"   # where repo_url is hosted
    branch: Optional[str] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    cancel_requested_at: Optional[datetime] = None
    canceled_at: Optional[datetime] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    failure: Optional[JobFailure] = None   # set when the job ended in failure or was canceled
    summary: Optional[JobSummary] = None   # set on a completed job whose analysis was summarized
    file_count: Optional[int] = None
    sloc: Optional[int] = None
    retry_count: int = 0
    artifacts_available: bool = False
    artifacts_expire_at: Optional[datetime] = None
    usage_state: Optional[UsageState] = None
    slices: list[SliceJobSummary] = Field(default_factory=list)


class CreateJobResponse(JobOut):
    # "queued": handed to the queue; "deferred": the queue did not confirm in time — the job
    # is accepted and will be queued by the reconciler (no new request needed).
    dispatch: Literal["queued", "deferred", "replayed"] = "queued"


class JobListResponse(BaseModel):
    total: int
    items: list[JobOut]


class ArtifactLinksResponse(BaseModel):
    job_id: str
    expires_seconds: int
    artifacts_expire_at: Optional[datetime] = None
    formats: dict[str, ArtifactLink]
    start_here: Optional[ArtifactLink] = None


class CancelResponse(BaseModel):
    status: JobStatus
