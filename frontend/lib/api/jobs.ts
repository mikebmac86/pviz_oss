// SPDX-License-Identifier: AGPL-3.0-only
// lib/api/jobs.ts — analysis jobs (API contract v2).
import { apiFetch, apiRequest, type ApiError } from "@/lib/api/client";
import { displayPath, providerOfAddress, type ProviderKey } from "@/lib/providers";

export type JobStatus = "queued" | "running" | "completed" | "failed" | "cancel_requested" | "canceled";
export type UsageState = "reserved" | "consumed" | "released" | "rejected";

export interface SliceJobSummary {
  id: string;
  source_job_id: string;
  mode: string;
  status: string;
  output_format: string;
  created_at?: string | null;
  completed_at?: string | null;
  error_message?: string | null;
}

/** Whose side a failure is on (GET /jobs/{id} `failure.category`; the meaning of each code lives in the API). */
export type FailureCategory = "repository" | "access" | "limits" | "service" | "canceled";
export type NextStep = "check_address" | "add_token" | "see_limits" | "reduce_scope" | "try_again" | "try_later" | "send_feedback";

/** The numbers behind a size failure, as measured when the job failed. */
export interface JobMeasured {
  kind: "sloc" | "files" | "bytes";
  value: number;
  limit: number;
  unit: string;
  /** sloc only: language bucket -> percent of the lines in scope. */
  language_mix?: Record<string, number> | null;
  /** sloc only: which limit applied ("universal", "override", "predominant", "mixed", ...). */
  rule?: string | null;
}

/** What a failed job means for the person who submitted it. Absent on a job that did not fail, and on an older API. */
export interface JobFailure {
  category: FailureCategory;
  retryable: boolean;
  next_step: NextStep;
  measured?: JobMeasured | null;
}

/** What a completed analysis found, in brief (GET /jobs/{id} `summary`). Either part may be absent. */
export interface JobSummary {
  cycles?: { groups: number; largest: number } | null;
  calls?: {
    scope: "production" | "combined";
    sites: number;
    resolved: number;
    external: number;
    ambiguous: number;
    unresolved: number;
    dynamic: number;
    macro?: number;
    /** resolved / (resolved + ambiguous + unresolved); null when no call could reach the repository's own code. */
    in_repo_pct: number | null;
  } | null;
}

export interface Job {
  id: string;
  status: JobStatus;
  repo_url: string;
  /** Where repo_url is hosted; absent on an older response, which means GitHub. */
  provider?: ProviderKey;
  branch: string | null;
  created_at: string;
  started_at?: string | null;
  completed_at?: string | null;
  cancel_requested_at?: string | null;
  canceled_at?: string | null;
  error_code?: string | null;
  error_message?: string | null;
  failure?: JobFailure | null;
  summary?: JobSummary | null;
  file_count?: number | null;
  sloc?: number | null;
  retry_count: number;
  artifacts_available: boolean;
  artifacts_expire_at?: string | null;
  usage_state?: UsageState | null;
  slices: SliceJobSummary[];
}

export type Dispatch = "queued" | "deferred" | "replayed";

export interface CreateJobResponse extends Job {
  dispatch: Dispatch;
}

export interface JobListResponse {
  total: number;
  items: Job[];
}

export interface ArtifactLink {
  url: string;
  artifact_key: string;
  size_bytes?: number | null;
  format: string;
  content_type: string;
}

export interface ArtifactLinksResponse {
  job_id: string;
  expires_seconds: number;
  artifacts_expire_at?: string | null;
  formats: { standard?: ArtifactLink };
  start_here?: ArtifactLink | null;
}

export type ArtifactKind = "standard" | "start_here";

// ---------------------------------------------------------------------------- calls

export async function listJobs(skip = 0, limit = 50): Promise<JobListResponse> {
  return apiFetch<JobListResponse>({ path: `/jobs?skip=${skip}&limit=${limit}` });
}

export async function getJob(jobId: string): Promise<Job> {
  return apiFetch<Job>({ path: `/jobs/${encodeURIComponent(jobId)}` });
}

export async function getJobSlices(jobId: string): Promise<{ source_job_id: string; slices: SliceJobSummary[] }> {
  return apiFetch({ path: `/jobs/${encodeURIComponent(jobId)}/slices` });
}

export async function cancelJob(jobId: string): Promise<{ status: JobStatus }> {
  return apiFetch<{ status: JobStatus }>({ path: `/jobs/${encodeURIComponent(jobId)}/cancel`, method: "POST" });
}

/**
 * Fresh presigned links, requested when the user starts a download (never cached across
 * renders: links expire after `expires_seconds`). 409 job_not_completed, 410 artifact_expired.
 */
export async function getArtifactLinks(jobId: string): Promise<ArtifactLinksResponse> {
  return apiFetch<ArtifactLinksResponse>({ path: `/jobs/${encodeURIComponent(jobId)}/artifact-links?prefer=standard` });
}

/** The fresh URL of one artifact, for a download the user just asked for. */
export async function freshArtifactUrl(jobId: string, kind: ArtifactKind): Promise<string> {
  const links = await getArtifactLinks(jobId);
  const link = kind === "start_here" ? links.start_here : links.formats[kind];
  if (!link) {
    const error: ApiError = {
      status: 404,
      code: "artifact_unavailable",
      message: "This file is not available for this analysis.",
      extra: {},
    };
    throw error;
  }
  return link.url;
}

/**
 * Submit a repository from any supported host. GitHub goes to POST /jobs/github exactly as before; GitLab and Bitbucket
 * go to POST /jobs/repo {repo, provider?, branch?, access_token?}. `provider` is sent only for a bare "name/repo" (a
 * full address already names its host, and the server refuses a provider that disagrees with it).
 */
export async function createRepoJob(input: {
  provider: ProviderKey;
  repo: string;
  branch?: string;
  accessToken?: string;
  idempotencyKey: string;
  timeoutMs?: number;
}): Promise<{ job: CreateJobResponse; replayed: boolean }> {
  if (input.provider === "github") {
    return createGithubJob({
      repo: input.repo,
      branch: input.branch,
      githubToken: input.accessToken,
      idempotencyKey: input.idempotencyKey,
      timeoutMs: input.timeoutMs,
    });
  }
  const body: { repo: string; provider?: ProviderKey; branch?: string; access_token?: string } = { repo: input.repo.trim() };
  if (!providerOfAddress(body.repo)) body.provider = input.provider;
  if (input.branch && input.branch.trim()) body.branch = input.branch.trim();
  if (input.accessToken && input.accessToken.trim()) body.access_token = input.accessToken.trim();
  const res = await apiRequest<CreateJobResponse>({
    path: "/jobs/repo",
    method: "POST",
    body,
    headers: { "Idempotency-Key": input.idempotencyKey },
    timeoutMs: input.timeoutMs ?? 30_000,
  });
  const replayed = res.status === 200 || res.headers.get("Idempotent-Replayed") === "true" || res.data.dispatch === "replayed";
  return { job: res.data, replayed };
}

/**
 * POST /jobs/github {repo, branch?, github_token?} with an Idempotency-Key. The key belongs to one
 * submission intent: the caller keeps it for retries of the same intent (timeouts included) and makes
 * a new one when the input changes. 201 new job (dispatch queued / deferred); 200 replay.
 *
 * `githubToken` is only for a private repository: a GitHub access token with read access. It is sent
 * once, over HTTPS, in the request body; the server keeps it encrypted and short-lived and deletes it
 * when the analysis ends. It is never part of the idempotency key, a URL, storage or a log.
 */
export async function createGithubJob(input: {
  repo: string;
  branch?: string;
  githubToken?: string;
  idempotencyKey: string;
  timeoutMs?: number;
}): Promise<{ job: CreateJobResponse; replayed: boolean }> {
  const body: { repo: string; branch?: string; github_token?: string } = { repo: input.repo.trim() };
  if (input.branch && input.branch.trim()) body.branch = input.branch.trim();
  if (input.githubToken && input.githubToken.trim()) body.github_token = input.githubToken.trim();
  const res = await apiRequest<CreateJobResponse>({
    path: "/jobs/github",
    method: "POST",
    body,
    headers: { "Idempotency-Key": input.idempotencyKey },
    timeoutMs: input.timeoutMs ?? 30_000,
  });
  const replayed = res.status === 200 || res.headers.get("Idempotent-Replayed") === "true" || res.data.dispatch === "replayed";
  return { job: res.data, replayed };
}

// ---------------------------------------------------------------------------- presentation

export const TERMINAL_STATUSES: JobStatus[] = ["completed", "failed", "canceled"];

export function isTerminal(status: JobStatus): boolean {
  return TERMINAL_STATUSES.includes(status);
}

export const STATUS_LABEL: Record<JobStatus, string> = {
  queued: "Queued",
  running: "Running",
  completed: "Completed",
  failed: "Failed",
  cancel_requested: "Canceling",
  canceled: "Canceled",
};

/** What a terminal or failed job means for the user, from its outcome code. */
export const OUTCOME_TEXT: Record<string, string> = {
  REPO_NOT_FOUND: "The repository was not found, or it is private and the access token (if any) cannot read it.",
  TOKEN_EXPIRED: "The access token expired before the analysis could start. Submit the repository again with a token.",
  PRIVATE_ACCESS_UNAVAILABLE: "Private repository access was temporarily unavailable. Submit the repository again later.",
  INVALID_REPOSITORY: "The repository address could not be used.",
  REPO_TOO_MANY_SLOC: "The repository has more lines of code than the limit for its languages.",
  REPO_TOO_MANY_FILES: "The repository has more source files than your analysis limit.",
  REPO_TOO_LARGE_BYTES: "The repository checkout is larger than your size limit.",
  BUNDLE_TOO_LARGE: "The analysis result was larger than the service can store.",
  CLONE_TIMEOUT: "Downloading the repository took too long.",
  CLONE_FAILED: "The repository could not be downloaded after several attempts.",
  ANALYSIS_TIMEOUT: "The analysis took longer than the time limit.",
  ANALYSIS_MEMORY_LIMIT: "The analysis needed more memory than the service allows for one repository.",
  ANALYZER_ERROR: "The analyzer could not process this repository.",
  ARTIFACT_INVALID: "The analysis produced incomplete results, so they were not published.",
  ARTIFACT_SAVE_FAILED: "The results could not be stored after several attempts.",
  WORKER_EXCEPTION: "The analysis stopped because of an internal error.",
  WORKER_LOST: "The analysis stopped unexpectedly on our side.",
  QUEUE_TIMEOUT: "The analysis did not start in time because the service was busy.",
  CANCELED: "The analysis was canceled.",
  VALIDATION_WARNING: "The analysis completed; some repository statistics could not be confirmed.",
  ANALYSIS_INCOMPLETE: "The analysis could not cover a substantial part of the repository, so no result was published.",
  ANALYSIS_PARTIAL: "The analysis completed, but part of the repository could not be analyzed.",
  SYNTAX_RECOVERED:
    "The analysis completed. Some files contain syntax the parser could only partly read, so relationships in those parts may be missing.",
};

/** Whether this attempt counted against the user's limits, as the API settled it. */
export function usageNote(state: UsageState | null | undefined): string | null {
  switch (state) {
    case "reserved":
      return "Reserved against your usage until the analysis finishes.";
    case "consumed":
      return "Counted against your analysis allowance.";
    case "released":
      return "Not counted against your analysis allowance.";
    case "rejected":
      return "Not counted against your allowance, but counted as a refused submission (repeated refusals are limited per day).";
    default:
      return null;
  }
}

/** "owner/name" (GitLab: "group/subgroup/name") for display. */
export function repoDisplayName(repoUrl: string): string {
  return displayPath(repoUrl);
}

export function formatBytes(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return "—";
  const fixed = (v: number, digits: number) => v.toFixed(digits).replace(/\.0+$/, ""); // "250 MB", not "250.0 MB"
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${fixed(n / 1024, 1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${fixed(n / (1024 * 1024), 1)} MB`;
  return `${fixed(n / (1024 * 1024 * 1024), 2)} GB`;
}
