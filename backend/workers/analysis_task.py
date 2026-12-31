# SPDX-License-Identifier: AGPL-3.0-only
# workers/analysis_task.py
"""
The analysis worker task (RQ queue "analysis"): one attempt of one admitted job.

    run_full_analysis_job(job_id, attempt)        RQ arguments carry no credentials

Flow (services/job_lifecycle.py for the fenced transitions):
  1. claim       queued -> running, only if the admission slot still holds the job at its
                 generation (a duplicate, stale or reclaimed delivery does nothing);
                 a heartbeat thread then extends the slot lease while the job runs.
  2. clone       public repository through the hardened git boundary, bounded in time
                 (PVIZ_CLONE_TIMEOUT_SECONDS) and stopped promptly by a cancel or fence (git's whole
                 process group; the partial clone is removed); size of the checkout <= max_repo_bytes.
  3. measure     the analysis scope (services.analysis_scope) <= max_files, max_sloc
                 (the user's effective policy, services.usage_policy).
  4. analyze     backend/pviz_engine only, in a supervised child process
                 (services.analyzer_process): the work-horse polls it, and on a cancel
                 request, a lost slot (fence) or its deadline stops the child's whole
                 process group at once (SIGTERM, then SIGKILL) instead of waiting for a
                 checkpoint. The child's exit is classified (OOM kill from the cgroup's
                 memory.events, other kill, crash, engine error).
  5. validate    services.validation against the measured scope.
  6. publish     job id injected, bundle size checked,
                 artifacts, side files and START_HERE uploaded.
  7. finish      completed + usage consumed + slot released, in one fenced transaction.

Outcomes and usage settlement (validation/P4b/USAGE_ADMISSION_VERIFICATION.md):

  completed                       consumed   valid artifacts (VALIDATION_WARNING: metrics differ
                                             from the scope within the documented soft class;
                                             ANALYSIS_PARTIAL: reduced coverage named in the message;
                                             SYNTAX_RECOVERED: complete, files read with syntax
                                             recovery named in the message)
  failed REPO_TOO_LARGE_BYTES,    rejected   the repository exceeded a limit (user-caused);
         REPO_TOO_MANY_FILES,                not counted against the daily quota, counted
         REPO_TOO_MANY_SLOC,                 against rejected_per_day
         BUNDLE_TOO_LARGE,
         ANALYSIS_TIMEOUT,
         ANALYSIS_MEMORY_LIMIT,              (the analyzer was OOM-killed at the worker's limit)
         REPO_NOT_FOUND, CLONE_TIMEOUT
  failed ARTIFACT_INVALID         released   output missing or structurally invalid: never a warning
  failed ANALYZER_ERROR           released   the engine failed, or its process crashed or was
                                             killed (not by the memory limit)
  retry  CLONE_FAILED,            reserved   requeued with the same slot and reservation,
         ARTIFACT_SAVE_FAILED,               attempt + 1, up to max_retries; then failed + released
         WORKER_EXCEPTION
  canceled                        released   cancel requested while running (the analyzer
                                             child is stopped within seconds; checkpoints
                                             elsewhere)
  (fenced)                        —          the reconciler reclaimed the slot: nothing is
                                             published; uploaded objects are deleted

Work-horse death (OOM kill of the supervisor itself, e.g. during validation): the RQ main
process (worker_analysis.AnalysisWorker) stops the analyzer group the work-horse left
behind, fails the job at once (ANALYSIS_MEMORY_LIMIT if the cgroup recorded an OOM kill,
else WORKER_LOST; only the attempt that died, only while its slot generation holds) and
removes its scratch (handle_lost_work_horse). A dead container is recovered by the
reconciler when the run lease expires. REMEDIATION Phase 2 item 4: WORKER_LOST (either path) queues
the job's next attempt under a new slot generation while retry_count < max_retries
(job_lifecycle.requeue_lost); only then does it fail. ANALYSIS_MEMORY_LIMIT is never retried.
"""
from __future__ import annotations

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

import json
import os
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from rq.timeouts import JobTimeoutException

from db import SessionLocal
from jobs_queue import ANALYSIS_JOB_TIMEOUT, enqueue_analysis_job
from s0.models import Job, User
from services import job_lifecycle as life
from services.analysis_scope import AnalysisScope, measure_analysis_scope
from services.analyzer import AnalyzerFailure, AnalyzerResult, job_work_root
from services.analyzer_engine import load_engine
from services.analyzer_process import (
    AnalyzerProcessError,
    AnalyzerStopped,
    oom_kill_count,
    run_analyzer_isolated,
    stop_recorded_group,
)
from services.artifacts import (
    delete_job_artifacts,
    save_artifacts,
)
from services.analyzer_sandbox import isolation_mode, run_analyzer_in_sandbox, stop_recorded_sandbox
from services.emailer import job_page_url, send_job_complete_email
from services.engine_identity import engine_identity
from services.job_outcomes import size_detail
from services.result_summary import summarize_bundle
from services.job_secrets import JobTokenUnavailable, discard_job_token, load_job_token
from services.redaction import redact
from services.repo_providers import get_provider
from services.repo_clone import CloneStopped, RepoTooLarge, clone_repo_to_temp
from services.start_here import build_and_store_start_here
from services.usage_policy import effective_policy, sloc_limit_for
from services.validation import OUTPUT_MISSING_PREFIX, validate_artifact

RETRYABLE_ERROR_CODES = frozenset({"CLONE_FAILED", "ARTIFACT_SAVE_FAILED", "WORKER_EXCEPTION"})
# Time the analyzer child may run: the rest of the RQ job timeout minus this reserve for
# validation, publication and START_HERE (never more than PVIZ_ANALYZER_TIMEOUT_SECONDS).
ANALYZER_TIMEOUT_SECONDS = int(os.getenv("PVIZ_ANALYZER_TIMEOUT_SECONDS", "1500"))
POST_ANALYSIS_RESERVE_SECONDS = int(os.getenv("PVIZ_POST_ANALYSIS_RESERVE_SECONDS", "240"))
SCRATCH_FILE = "job_scratch.json"
MAX_BUNDLE_BYTES = int(os.getenv("PVIZ_MAX_BUNDLE_BYTES", str(300 * 1024 * 1024)))

# What jobs.error_message holds, and the API returns to the owner, for a failure that is the service's own. The exception
# text (file paths, host and bucket names, addresses, engine internals) goes to the worker log only (2026-12 security
# review: it used to be stored and returned verbatim, so a submission built to crash the analyzer could read the
# internal topology back from GET /jobs/{id}).
MSG_INTERNAL = "The analysis stopped because of an internal error."
MSG_ARTIFACT_SAVE = "The analysis finished, but its results could not be saved."
MSG_ANALYZER = "The analyzer could not process this repository."
MSG_ANALYZER_START = "The analyzer could not be started."
ARTIFACT_RETENTION = timedelta(days=int(os.getenv("PVIZ_ARTIFACT_RETENTION_DAYS", "30")))

# Job-visible warning marker (job completes, artifact saved)
VALIDATION_WARNING_CODE = "VALIDATION_WARNING"
# Completed, but the engine reports files or a minor stage it could not analyze (PVIZ-RELAUNCH-013).
ANALYSIS_PARTIAL_CODE = "ANALYSIS_PARTIAL"
# Completed and complete, but some files were read only with the parser's syntax-error recovery (PSQ01): disclosed,
# never a failure and never "partial".
SYNTAX_RECOVERED_CODE = "SYNTAX_RECOVERED"


class Outcome(Exception):
    """A decided end of this attempt: job status, usage settlement and error code."""

    def __init__(self, status: str, usage: str, code: str, message: str, detail: Optional[dict] = None):
        super().__init__(f"{code}: {message}")
        self.status, self.usage, self.code, self.message = status, usage, code, message
        # stored as jobs.error_detail: the numbers behind a size failure (services.job_outcomes.size_detail)
        self.detail = detail


class Fenced(Exception):
    """This worker no longer holds the job's admission slot: it must not publish."""


class Scratch:
    """What one invocation created: its clone and the objects it uploaded."""

    def __init__(self) -> None:
        self.repo: Optional[str] = None
        self.uploaded: Optional[str] = None

    def record_repo(self, job_id: str, repo: str) -> None:
        """Remember the clone, also on disk for the RQ main process if this work-horse dies."""
        self.repo = repo
        try:
            root = job_work_root(job_id)
            root.mkdir(parents=True, exist_ok=True)
            (root / SCRATCH_FILE).write_text(json.dumps({"repo": repo}), encoding="utf-8")
        except OSError as e:
            print(f"[WORKER] Could not record the scratch of job {job_id}: {e!r}")


def _validation_error_code(reason: str) -> str:
    """Map validator failure reasons to stable, queryable error codes."""
    r = reason or ""
    if r.startswith(OUTPUT_MISSING_PREFIX):
        return "VALIDATION_FAILED_OUTPUT_MISSING"
    if "mismatch" in r:
        return "VALIDATION_FAILED_REPO_METADATA"
    if "Missing required top-level key" in r or "Missing top-level key" in r or "must be" in r:
        return "VALIDATION_FAILED_STRUCTURE"
    if ("Invalid JSON" in r) or ("not valid JSON" in r) or ("JSONDecodeError" in r) or ("not found" in r):
        return "VALIDATION_FAILED_JSON_INVALID"
    return "VALIDATION_FAILED"


# Soft: the artifact is complete and usable; its metrics differ from the measured scope
# beyond the tolerance in a way that loses no language's output. Everything else is hard:
# missing output, invalid structure or JSON never completes a job.
_SOFT_VALIDATION_CODES = frozenset({"VALIDATION_FAILED_REPO_METADATA"})


def _classify_validation_failure(validation_result) -> tuple[str, bool]:
    """(error_code, is_soft)."""
    code = _validation_error_code((getattr(validation_result, "reason", "") or "").strip())
    return code, code in _SOFT_VALIDATION_CODES


def _analysis_scope(repo_path: str) -> AnalysisScope:
    """What the analyzer is expected to cover in the clone (services.analysis_scope)."""
    return measure_analysis_scope(repo_path, load_engine().scope_exclusions)


def _tree_bytes(root: str) -> int:
    total = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for f in filenames:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
    return total


def _load_standard_bundle(bundle_path: str) -> Optional[dict]:
    """
    Parse the standard bundle once for the post-analysis steps (validation, job-id injection,
    recompression). None when it cannot be read or is not a JSON object: validate_artifact then
    loads it itself and reports the failure exactly as before.
    """
    try:
        with Path(bundle_path).open("r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as _exc:
        swallowed("workers/analysis_task:_load_standard_bundle", _exc)
        return None
    return data if isinstance(data, dict) else None


def _publish_ready_bundles(*, data: dict, bundle_path: str, job_id: str) -> None:
    """
    The published form from the bundle parsed by _load_standard_bundle, with no further parse: the
    same result as _inject_job_id_into_bundle. The job id and engine identity are added at the end of
    the top level and the bundle is written (indent 2).
    """
    data["job_id"] = str(job_id)
    data["pviz_engine"] = engine_identity()
    std_path = Path(bundle_path)
    with std_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _inject_job_id_into_bundle(*, bundle_path: str, job_id: str) -> None:
    """
    Add the owning job id and the producing engine's identity ("pviz_engine": name,
    version, source tree sha256) to the top level of the bundle.
    """
    path = Path(bundle_path)
    if not path.exists():
        raise FileNotFoundError(f"Bundle JSON not found: {path}")
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Bundle root must be a JSON object: {path}")
    data["job_id"] = str(job_id)
    data["pviz_engine"] = engine_identity()
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _cleanup_job_dirs(job_id: str, repo_path: Optional[str]) -> None:
    """
    Remove a job's local scratch: the cloned repository and the analyzer's work root
    ($PVIZ_WORK_DIR/<job_id>). Only paths of exactly those shapes are removed; failures are
    logged, never raised.
    """
    try:
        if repo_path:
            repo = Path(repo_path).resolve()
            if repo.parent == Path(tempfile.gettempdir()).resolve() and repo.name.startswith("pviz-repo-"):
                shutil.rmtree(repo, ignore_errors=True)
        root = job_work_root(job_id)
        if root.name == job_id and root.is_dir():
            shutil.rmtree(root, ignore_errors=True)
    except Exception as e:
        print(f"[WORKER] Cleanup of local scratch for job {job_id} failed: {e!r}")


# Free space the worker's scratch volume must have before a clone starts (PVIZ_MIN_FREE_SCRATCH_BYTES): a clone may
# write up to twice the repository limit (see services.repo_clone), and jobs run side by side. Below this the job is
# retried a little later instead of risking the disk. 0 turns the check off.
MIN_FREE_SCRATCH_BYTES = int(os.getenv("PVIZ_MIN_FREE_SCRATCH_BYTES", str(2 * 1024 ** 3)))


def _require_working_space() -> None:
    if MIN_FREE_SCRATCH_BYTES <= 0:
        return
    free = shutil.disk_usage(tempfile.gettempdir()).free
    if free < MIN_FREE_SCRATCH_BYTES:
        print(f"[WORKER] Only {free:,} bytes free for working files (floor {MIN_FREE_SCRATCH_BYTES:,}): not cloning now")
        raise Outcome("failed", "released", "CLONE_FAILED",
                      "The service is short of working space right now. Please try again in a few minutes.")


def _too_large_outcome(big: RepoTooLarge, max_repo_bytes: int) -> Outcome:
    """The clone helper found the repository over a limit before or while writing it (services.repo_clone)."""
    if big.kind == "bytes" and big.exact:
        return Outcome("failed", "rejected", "REPO_TOO_LARGE_BYTES",
                       f"The repository checkout is {big.value:,} bytes; the limit is {big.limit:,}.",
                       detail=size_detail("bytes", big.value, big.limit, "bytes"))
    if big.kind == "bytes":
        # stopped part-way: only a lower bound is known, so no number is claimed
        return Outcome("failed", "rejected", "REPO_TOO_LARGE_BYTES",
                       f"The repository is larger than the {max_repo_bytes:,}-byte limit. The download was stopped "
                       f"part-way, so its exact size is not known.")
    return Outcome("failed", "rejected", "REPO_TOO_MANY_FILES",
                   f"The repository has more than {big.limit:,} files in total, far over the analysis limit.")


def _classify_clone_error(e: Exception) -> Outcome:
    msg = str(e)
    low = msg.lower()
    if "refusing to clone" in low:
        return Outcome("failed", "rejected", "INVALID_REPOSITORY", msg)
    if "timeout" in low:
        return Outcome("failed", "rejected", "CLONE_TIMEOUT", msg)
    if "not found" in low or "not public" in low:
        return Outcome("failed", "rejected", "REPO_NOT_FOUND", msg)
    return Outcome("failed", "released", "CLONE_FAILED", msg)


def _discard_token_if_terminal(job_uuid: uuid.UUID) -> None:
    """Delete a private repository's access token once the job has ENDED (completed, failed or
    canceled). A fenced or requeued job is not terminal: its next attempt still needs the token
    (the token's expiry is the backstop for everything else)."""
    db = SessionLocal()
    try:
        job = db.get(Job, job_uuid)
        if job is not None and job.status in ("completed", "failed", "canceled"):
            discard_job_token(job_uuid)
    except Exception as e:                       # best effort: the expiry removes it anyway
        print(f"[WORKER] Could not check job {job_uuid} for token clean-up: {redact(repr(e))}")
    finally:
        db.close()


# --- Worker ------------------------------------------------------------------

def run_full_analysis_job(job_id: str, attempt: int = 0) -> None:
    """Run one attempt of an admitted analysis job (see the module docstring)."""
    job_uuid = uuid.UUID(str(job_id))
    db = SessionLocal()
    scratch = Scratch()
    retry_attempt: Optional[int] = None
    claim = None
    try:
        claim = life.claim(db, "analysis", job_uuid)
        if claim is None:
            print(f"[WORKER] Job {job_id} attempt {attempt}: not claimable (stale, duplicate, canceled or "
                  "reclaimed delivery); nothing to do.")
            return
        job: Job = claim.target
        generation = claim.generation
        print(f"[WORKER] Job {job.id} attempt {job.retry_count} claimed (slot {job.admission_slot_no}, "
              f"generation {generation})")

        with life.Heartbeat(SessionLocal, "analysis", job, generation) as hb:
            def stop_reason() -> Optional[str]:
                if hb.fenced.is_set() or not life.still_holder(db, "analysis", job.id, generation):
                    return "fenced"
                if life.cancel_requested(db, "analysis", job.id):
                    return "canceled"
                return None

            def checkpoint(where: str) -> None:
                reason = stop_reason()
                if reason == "fenced":
                    raise Fenced(where)
                if reason == "canceled":
                    raise Outcome("canceled", "released", "CANCELED", f"Canceled by user ({where}).")

            retry_attempt = _run_attempt(db, job, generation, checkpoint, lambda: hb.fenced.is_set(), scratch,
                                         stop_reason)

    except Fenced as f:
        print(f"[WORKER] Job {job_id}: fenced at {f} — the slot was reclaimed; nothing published.")
        if scratch.uploaded:
            delete_job_artifacts(scratch.uploaded)
    except Exception as e:                       # never leave a claimed job running
        print(f"[WORKER] Unhandled exception for job {job_id}: {redact(repr(e))}")
        if claim is not None:
            _finish(db, claim, Outcome("failed", "released", "WORKER_EXCEPTION", MSG_INTERNAL))
    finally:
        try:
            db.close()
        finally:
            if claim is not None:
                _cleanup_job_dirs(str(job_uuid), scratch.repo)
                if retry_attempt is None:
                    _discard_token_if_terminal(job_uuid)
            if retry_attempt is not None:
                try:
                    enqueue_analysis_job(str(job_uuid), attempt=retry_attempt)
                except Exception as e:
                    # The job stays queued with its slot lease; the reconciler enqueues it.
                    print(f"[WORKER] Re-enqueue of job {job_uuid} attempt {retry_attempt} failed: {e!r}")
            print(f"[WORKER] Finished run_full_analysis_job for job_id={job_id} attempt={attempt}")


def _finish(db, claim, outcome: Outcome, *, measured=None, fields=None) -> bool:
    if outcome.detail is not None:
        fields = {**(fields or {}), "error_detail": outcome.detail}
    done = life.finish(db, "analysis", claim.target.id, generation=claim.generation, status=outcome.status,
                       usage_state=outcome.usage, error_code=outcome.code, error_message=outcome.message,
                       measured=measured, fields=fields)
    print(f"[WORKER] Job {claim.target.id}: {outcome.status} {outcome.code} usage={outcome.usage} "
          f"({'recorded' if done else 'not recorded: no longer the holder'})")
    return done


def _analyzer_deadline(attempt_started: float) -> float:
    """Seconds the analyzer child may still run in this attempt (see ANALYZER_TIMEOUT_SECONDS)."""
    left = ANALYSIS_JOB_TIMEOUT - (time.monotonic() - attempt_started) - POST_ANALYSIS_RESERVE_SECONDS
    return max(30.0, min(float(ANALYZER_TIMEOUT_SECONDS), left))


def _analyze(repo: str, job: Job, stop_reason, attempt_started: float) -> AnalyzerResult:
    """The analyzer child, its stop requests and its abnormal ends as Outcomes."""
    try:
        if isolation_mode() == "container":
            # REMEDIATION Phase 2 item 1: one container per analysis, built by the sandbox launcher
            return run_analyzer_in_sandbox(repo_path=repo, job_id=str(job.id), should_stop=stop_reason,
                                           timeout_s=_analyzer_deadline(attempt_started),
                                           attempt=int(job.retry_count or 0))
        return run_analyzer_isolated(repo_path=repo, job_id=str(job.id), should_stop=stop_reason,
                                     timeout_s=_analyzer_deadline(attempt_started))
    except AnalyzerFailure as e:
        print(f"[WORKER] Job {job.id}: analyzer error: {redact(str(e))}")
        raise Outcome("failed", "released", "ANALYZER_ERROR", MSG_ANALYZER) from None
    except AnalyzerStopped as s:
        if s.reason == "fenced":
            raise Fenced("analyze") from None
        if s.reason == "canceled":
            raise Outcome("canceled", "released", "CANCELED",
                          f"Canceled by user (analysis stopped in {s.timings.group_empty}s).") from None
        raise Outcome("failed", "rejected", "ANALYSIS_TIMEOUT", "The analysis exceeded its time limit.") from None
    except AnalyzerProcessError as e:
        tail = redact(e.stderr_tail.strip().splitlines()[-1] if e.stderr_tail.strip() else "")[:300]
        print(f"[WORKER] Analyzer process of job {job.id} ended abnormally: {e.kind} rc={e.returncode} "
              f"oom_kills={e.oom_kills} stderr_tail={tail!r}")
        if e.kind == "oom_killed":
            raise Outcome("failed", "rejected", "ANALYSIS_MEMORY_LIMIT",
                          "The analysis needed more memory than the worker's limit.") from None
        if e.kind == "start_failed":
            raise Outcome("failed", "released", "WORKER_EXCEPTION", MSG_ANALYZER_START) from None
        raise Outcome("failed", "released", "ANALYZER_ERROR", f"The analyzer process ended unexpectedly ({e.kind}).") from None


def _run_attempt(db, job: Job, generation: int, checkpoint, fenced, scratch: Scratch,
                 stop_reason=lambda: None) -> Optional[int]:
    """Returns the next attempt number if the job was requeued for a retry, else None."""
    claim = life.Claim(job, generation)
    measured: dict = {}
    attempt_started = time.monotonic()
    try:
        user = db.get(User, job.user_id)
        policy = effective_policy(db, user)
        db.rollback()

        # 1) Clone
        checkpoint("before_clone")
        # A private repository's access token (services/job_secrets.py): read here, handed to git only,
        # dropped from this frame as soon as the clone ends.
        try:
            token, had_token = load_job_token(job.id)
        except JobTokenUnavailable:
            raise Outcome("failed", "released", "PRIVATE_ACCESS_UNAVAILABLE",
                          "Private repository access is temporarily unavailable. Submit the repository again "
                          "later.") from None
        if had_token and token is None:
            raise Outcome("failed", "released", "TOKEN_EXPIRED",
                          f"The {get_provider(job.provider).label} access token expired before the analysis could start. Submit the "
                          "repository again with a token.")
        print(f"[WORKER] Cloning repo {job.repo_url!r} (branch={job.branch!r}, "
              f"{'with an access token' if token else 'public'})")
        _require_working_space()
        try:
            repo = clone_repo_to_temp(repo_url=job.repo_url, branch=job.branch, should_stop=stop_reason,
                                      on_temp_dir=lambda d: scratch.record_repo(str(job.id), d), token=token,
                                      max_bytes=policy.max_repo_bytes, max_files=policy.max_files)
        except CloneStopped as s:
            if s.reason == "fenced":
                raise Fenced("clone") from None
            raise Outcome("canceled", "released", "CANCELED",
                          f"Canceled by user (clone stopped in {s.elapsed:.1f}s).") from None
        except RepoTooLarge as big:
            raise _too_large_outcome(big, policy.max_repo_bytes) from None
        except Exception as e:
            raise _classify_clone_error(e) from None
        scratch.record_repo(str(job.id), repo)
        token = None                                  # the clone is done; nothing after it needs the credential

        # 2) Measure and enforce repository limits
        repo_bytes = _tree_bytes(repo)
        measured["measured_bytes"] = repo_bytes
        if repo_bytes > policy.max_repo_bytes:
            raise Outcome("failed", "rejected", "REPO_TOO_LARGE_BYTES",
                          f"The repository checkout is {repo_bytes:,} bytes; the limit is {policy.max_repo_bytes:,}.",
                          detail=size_detail("bytes", repo_bytes, policy.max_repo_bytes, "bytes"))
        scope = _analysis_scope(repo)
        measured.update(measured_files=scope.files, measured_sloc=scope.sloc)
        if scope.files > policy.max_files:
            raise Outcome("failed", "rejected", "REPO_TOO_MANY_FILES",
                          f"The repository has {scope.files:,} analyzable files; the limit is {policy.max_files:,}.",
                          detail=size_detail("files", scope.files, policy.max_files, "files"))
        # The SLOC limit follows the measured language composition when language caps are on
        # (services.usage_policy.sloc_limit_for, PVIZ-RELAUNCH-013); otherwise it is max_sloc.
        sloc_limit = sloc_limit_for(scope.sloc_by_language, policy)
        if scope.sloc > sloc_limit.limit:
            mix = ", ".join(f"{lang} {pct:g} %" for lang, pct in sorted(sloc_limit.composition.items(),
                                                                        key=lambda kv: -kv[1]))
            limit_text = ("the limit is" if sloc_limit.rule in ("universal", "override")
                          else "the limit for this language mix is")
            raise Outcome("failed", "rejected", "REPO_TOO_MANY_SLOC",
                          f"The repository has {scope.sloc:,} lines of code in scope ({mix}); {limit_text} "
                          f"{sloc_limit.limit:,} ({sloc_limit.detail}).",
                          detail=size_detail("sloc", scope.sloc, sloc_limit.limit, "lines", language_mix=sloc_limit.composition,
                                             rule=sloc_limit.rule))

        # 3) Analyze (backend/pviz_engine in a supervised child process)
        checkpoint("before_analyze")
        t0 = datetime.now(timezone.utc)
        result = _analyze(repo, job, stop_reason, attempt_started)
        measured["runtime_ms"] = int((datetime.now(timezone.utc) - t0).total_seconds() * 1000)
        checkpoint("after_analyze")

        # 4) Validate against the measured scope. The standard bundle is parsed once here and the same
        #    object serves validation, job-id injection and recompression (step 5).
        bundle_data = _load_standard_bundle(result.standard_json)
        validation = validate_artifact(json_path=result.standard_json, artifacts_root=result.artifacts_root,
                                       expected_file_count=scope.files, expected_sloc=scope.sloc, scope=scope,
                                       bundle_data=bundle_data)
        warning: Optional[str] = None
        warning_code: Optional[str] = None
        if not validation.ok:
            code, soft = _classify_validation_failure(validation)
            if not soft:
                raise Outcome("failed", "released", "ARTIFACT_INVALID", f"{code}: {validation.reason}")
            warning = f"{code}: {validation.reason}"
            print(f"[WORKER] Soft validation warning for job {job.id}: {warning}")
        # The engine's own account of what it could not analyze (services.validation.assess_completeness)
        completeness = (validation.details or {}).get("completeness") or {}
        if completeness.get("verdict") == "incomplete":
            raise Outcome("failed", "released", "ANALYSIS_INCOMPLETE",
                          "The analysis could not cover a material part of the repository: "
                          + "; ".join(completeness.get("problems") or [])[:900])
        if completeness.get("verdict") == "partial" and not warning:
            warning_code = ANALYSIS_PARTIAL_CODE
            warning = "Completed with reduced coverage: " + "; ".join(completeness.get("problems") or [])[:900]
        elif completeness.get("verdict") == "complete" and completeness.get("notes") and not warning:
            warning_code = SYNTAX_RECOVERED_CODE
            warning = "Completed; some files were read with syntax recovery: " + "; ".join(completeness["notes"])[:900]
        checkpoint("after_validate")

        # What the analysis found, in brief, while the bundle is still parsed (it is dropped just below to free memory)
        result_summary = summarize_bundle(bundle_data)

        # 5) Prepare the published form (job id and engine identity; no compressed file is written any more)
        if bundle_data is not None:
            _publish_ready_bundles(data=bundle_data, bundle_path=result.standard_json, job_id=str(job.id))
        else:
            _inject_job_id_into_bundle(bundle_path=result.standard_json, job_id=str(job.id))
        bundle_data = None
        checkpoint("after_publish_form")
        bundle_bytes = Path(result.standard_json).stat().st_size
        if bundle_bytes > MAX_BUNDLE_BYTES:
            raise Outcome("failed", "rejected", "BUNDLE_TOO_LARGE",
                          f"The analysis bundle is {bundle_bytes:,} bytes; the limit is {MAX_BUNDLE_BYTES:,}.")

        # 6) Publish (objects are visible only once the job row points at them)
        checkpoint("before_publish")
        try:
            standard_key, standard_size, created_at = save_artifacts(
                result=result, job_id=str(job.id), user_id=str(job.user_id))
        except Exception as e:
            print(f"[WORKER] Job {job.id}: artifact save failed: {redact(repr(e))}")
            raise Outcome("failed", "released", "ARTIFACT_SAVE_FAILED", MSG_ARTIFACT_SAVE) from None
        scratch.uploaded = standard_key
        build_and_store_start_here(standard_json=result.standard_json, standard_key=standard_key, job_id=str(job.id))
        if fenced():
            raise Fenced("after_publish")

        # 7) Complete
        now = datetime.now(timezone.utc)
        fields = {
            "artifact_path": standard_key,
            "artifact_size_bytes": standard_size,
            "artifact_created_at": created_at.replace(tzinfo=timezone.utc) if created_at.tzinfo is None else created_at,
            "artifacts_expire_at": now + ARTIFACT_RETENTION,
            "file_count": scope.files, "sloc": scope.sloc,
            "result_summary": result_summary,
        }
        outcome = Outcome("completed", "consumed", (warning_code or VALIDATION_WARNING_CODE) if warning else None,
                          warning or "")
        if checkpoint_cancel_wins(db, job):
            raise Outcome("canceled", "released", "CANCELED", "Canceled by user (before completion).")
        if not life.finish(db, "analysis", job.id, generation=generation, status="completed", usage_state="consumed",
                           error_code=outcome.code, error_message=warning, measured=measured, fields=fields):
            raise Fenced("finish")
        print(f"[WORKER] Job {job.id} completed: {standard_key}")
        _notify(db, job, standard_key)
        return None

    except JobTimeoutException as _exc:
        swallowed("workers/analysis_task:_run_attempt", _exc)
        _finish(db, claim, _cancel_wins(db, job, Outcome("failed", "rejected", "ANALYSIS_TIMEOUT",
                                                         "The analysis exceeded its time limit.")), measured=measured)
        return None
    except Outcome as o:
        if scratch.uploaded:                         # published objects of an attempt that did not complete
            delete_job_artifacts(scratch.uploaded)
            scratch.uploaded = None
        o = _cancel_wins(db, job, o)
        if o.code in RETRYABLE_ERROR_CODES and job.retry_count < job.max_retries:
            nxt = life.requeue(db, job.id, generation=generation, error_code=o.code, error_message=o.message)
            if nxt is None:
                raise Fenced("requeue") from None
            print(f"[WORKER] Job {job.id}: {o.code}; retry {nxt}/{job.max_retries} queued")
            return nxt
        if not _finish(db, claim, o, measured=measured):
            raise Fenced(o.code) from None
        return None
    except (Fenced, JobTimeoutException):
        raise
    except Exception as e:
        print(f"[WORKER] Job {job.id}: worker exception: {redact(repr(e))}")
        o = _cancel_wins(db, job, Outcome("failed", "released", "WORKER_EXCEPTION", MSG_INTERNAL))
        if o.code in RETRYABLE_ERROR_CODES and job.retry_count < job.max_retries:
            nxt = life.requeue(db, job.id, generation=generation, error_code=o.code, error_message=o.message)
            if nxt is None:
                raise Fenced("requeue") from None
            return nxt
        _finish(db, claim, o, measured=measured)
        return None


def checkpoint_cancel_wins(db, job: Job) -> bool:
    return life.cancel_requested(db, "analysis", job.id)


def _cancel_wins(db, job: Job, o: Outcome) -> Outcome:
    """A cancel requested while the attempt ran wins over the attempt's failure: the job ends
    canceled and released (no retry, nothing counted as a rejected submission). Found by the
    Gate E run: a cancel during a slow clone used to end as CLONE_TIMEOUT / rejected."""
    if o.status == "canceled" or not checkpoint_cancel_wins(db, job):
        return o
    return Outcome("canceled", "released", "CANCELED", f"Canceled by user (the attempt had ended with {o.code}).")


def _notify(db, job: Job, standard_key: str) -> None:
    """Completion e-mail (best effort; never changes the job)."""
    try:
        user = db.get(User, job.user_id)
        db.rollback()
        if user is not None and user.email:
            # Phase 2 item 4: a link to the job's page, never a presigned storage URL. Mail is stored,
            # forwarded and scanned by third parties; whoever holds a presigned link has the bundle.
            # The page asks for a sign-in and mints a fresh link per download.
            send_job_complete_email(to_email=user.email, job_id=str(job.id), job_url=job_page_url(str(job.id)),
                                    expires_at=job.artifacts_expire_at)
    except Exception as e:
        print(f"[WORKER] Failed to send completion email for job {job.id}: {e!r}")


# --- RQ main process: a work-horse died ------------------------------------------

def handle_lost_work_horse(job_id: str, attempt: int, ret_val: Optional[int],
                           oom_kills_before: Optional[int]) -> Optional[str]:
    """The work-horse of (job_id, attempt) ended without finishing (killed or crashed). Runs in
    the RQ main process right after RQ noticed: stops the analyzer group the work-horse left
    behind, fails the job if this attempt still holds its slot, and removes the scratch.
    Returns the error code recorded (None if the job had moved on to another attempt, which
    is then left entirely alone: its scratch and analyzer may be live)."""
    job_uuid = uuid.UUID(str(job_id))
    sig = os.WTERMSIG(ret_val) if ret_val and os.WIFSIGNALED(ret_val) else None
    db = SessionLocal()
    try:
        job = db.get(Job, job_uuid)
        db.rollback()
        if job is not None and job.retry_count != int(attempt) and job.status in ("queued", "running",
                                                                                  "cancel_requested"):
            print(f"[WORKER] Lost work-horse for job {job_id} attempt {attempt}: the job is at attempt "
                  f"{job.retry_count}; left alone")
            return None
        stopped = stop_recorded_group(job_id) or stop_recorded_sandbox(job_id)
        after = oom_kill_count()
        oom = (after - oom_kills_before) if (after is not None and oom_kills_before is not None) else 0
        if sig == 9 and oom > 0:
            outcome = Outcome("failed", "rejected", "ANALYSIS_MEMORY_LIMIT",
                              "The analysis needed more memory than the worker's limit.")
        else:
            outcome = Outcome("failed", "released", "WORKER_LOST",
                              f"The worker process stopped unexpectedly (status {ret_val}).")
        code = None
        if job is not None:
            if life.cancel_requested(db, "analysis", job_uuid):
                outcome = Outcome("canceled", "released", "CANCELED", "Canceled by user (worker process gone).")
            retried = None
            if outcome.code == "WORKER_LOST":
                # Phase 2 item 4: the process died, not the analysis: next attempt while retries are left
                # (an OOM kill is ANALYSIS_MEMORY_LIMIT and is never retried: it would die again).
                retried = life.requeue_lost(db, job_uuid, generation=job.admission_generation,
                                            expect_attempt=int(attempt),
                                            error_message=outcome.message + " The job was queued again.")
            if retried is not None:
                code = outcome.code
                try:
                    enqueue_analysis_job(str(job_uuid), attempt=retried)
                except Exception as e:          # the reconciler's dispatch pass enqueues it
                    print(f"[WORKER] Job {job_id}: enqueue of attempt {retried} failed: {e!r}")
                print(f"[WORKER] Job {job_id}: WORKER_LOST; retry {retried}/{job.max_retries} queued")
            elif life.finish(db, "analysis", job_uuid, generation=job.admission_generation, status=outcome.status,
                           usage_state=outcome.usage, error_code=outcome.code, error_message=outcome.message,
                           expect_attempt=int(attempt)):
                code = outcome.code
    finally:
        db.close()
    repo = None
    try:
        repo = json.loads((job_work_root(str(job_uuid)) / SCRATCH_FILE).read_text(encoding="utf-8")).get("repo")
    except (OSError, ValueError) as _exc:
        swallowed("workers/analysis_task:handle_lost_work_horse", _exc)
        pass
    _cleanup_job_dirs(str(job_uuid), repo)
    print(f"[WORKER] Lost work-horse for job {job_id} attempt {attempt}: status {ret_val}, signal {sig}, "
          f"oom_kills {oom}, analyzer group {stopped}, recorded {code or 'nothing (no longer the holder)'}")
    return code
