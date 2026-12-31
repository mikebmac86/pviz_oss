// SPDX-License-Identifier: AGPL-3.0-only
// lib/api/errors.ts
//
// What the UI says about an API error, keyed by the stable `error` code of API contract v2.
// `temporary` = the same request can succeed later (show when, never retry automatically);
// `action` = the recovery the UI offers.
import type { ApiError } from "@/lib/api/client";

export type RecoveryAction =
  | "sign-in"
  | "verify-email"
  | "wait"
  | "view-usage"
  | "new-analysis"
  | "fix-input"
  | "retry"
  | "contact"
  | "none";

export interface ErrorExplanation {
  title: string;
  temporary: boolean;
  action: RecoveryAction;
}

const CATALOGUE: Record<string, ErrorExplanation> = {
  authentication_required: { title: "Please sign in", temporary: false, action: "sign-in" },
  invalid_credentials: { title: "Incorrect email or password", temporary: false, action: "fix-input" },
  account_suspended: { title: "Account suspended", temporary: false, action: "contact" },
  email_unverified: { title: "Verify your email address first", temporary: false, action: "verify-email" },
  admin_required: { title: "Administrator access required", temporary: false, action: "none" },
  cross_site_request: { title: "Request blocked", temporary: false, action: "retry" },
  not_found: { title: "Not found", temporary: false, action: "none" },
  identity_conflict: { title: "This sign-in is linked to a different account", temporary: false, action: "contact" },
  provider_email_unverified: { title: "The provider did not confirm your email", temporary: false, action: "none" },
  oauth_state_invalid: { title: "The sign-in attempt expired", temporary: false, action: "retry" },
  oauth_failed: { title: "Sign-in with the provider failed", temporary: false, action: "retry" },
  oauth_provider_unavailable: { title: "The sign-in provider is unavailable", temporary: true, action: "wait" },
  oauth_not_configured: { title: "This sign-in method is not available", temporary: false, action: "none" },
  verification_token_invalid: { title: "This verification link is invalid or already used", temporary: false, action: "verify-email" },
  verification_token_expired: { title: "This verification link has expired", temporary: false, action: "verify-email" },
  reset_token_invalid: { title: "This reset link is invalid or already used", temporary: false, action: "fix-input" },
  reset_token_expired: { title: "This reset link has expired", temporary: false, action: "fix-input" },
  invalid_repository: { title: "That repository address is not supported", temporary: false, action: "fix-input" },
  validation_failed: { title: "Please check the information you entered", temporary: false, action: "fix-input" },
  invalid_parameter: { title: "Invalid request", temporary: false, action: "fix-input" },
  concurrency_limit: { title: "You already have an analysis in progress", temporary: true, action: "wait" },
  quota_exhausted: { title: "Usage limit reached", temporary: true, action: "view-usage" },
  too_many_rejected_submissions: { title: "Too many refused submissions", temporary: true, action: "view-usage" },
  capacity_exhausted: { title: "The service is at capacity", temporary: true, action: "wait" },
  daily_capacity_exhausted: { title: "Today's service capacity is used up", temporary: true, action: "wait" },
  submissions_paused: { title: "New analyses are paused", temporary: true, action: "wait" },
  slicing_paused: { title: "Slicing is paused", temporary: true, action: "wait" },
  idempotency_conflict: { title: "Your previous submission is still being processed", temporary: true, action: "retry" },
  idempotency_key_reused: { title: "This submission changed while it was being sent", temporary: false, action: "retry" },
  job_not_completed: { title: "The analysis has not completed", temporary: true, action: "wait" },
  job_not_cancelable: { title: "This analysis can no longer be canceled", temporary: false, action: "none" },
  artifact_expired: { title: "These results have expired", temporary: false, action: "new-analysis" },
  artifact_unavailable: { title: "The download is not available", temporary: true, action: "retry" },
  challenge_required: { title: "Complete the verification check", temporary: false, action: "fix-input" },
  challenge_failed: { title: "The verification check did not succeed", temporary: false, action: "fix-input" },
  challenge_unavailable: { title: "The verification service is unavailable", temporary: true, action: "wait" },
  signup_velocity_limited: { title: "Too many new accounts from your network today", temporary: true, action: "wait" },
  feedback_unavailable: { title: "The feedback form is unavailable", temporary: true, action: "contact" },
  rate_limited: { title: "Too many requests", temporary: true, action: "wait" },
  rate_limit_unavailable: { title: "The service is temporarily unavailable", temporary: true, action: "wait" },
  invalid_token: { title: "That access token is not valid", temporary: false, action: "fix-input" },
  private_repositories_unavailable: { title: "Private repositories are unavailable right now", temporary: true, action: "wait" },
  network_error: { title: "Could not reach the server", temporary: true, action: "retry" },
  timeout: { title: "The server did not answer in time", temporary: true, action: "retry" },
};

/**
 * The text a form shows for a refusal: the API's own message for 4xx answers; for a 5xx answer
 * (whose body is never shown) the catalogue title of its code when there is one, e.g. "The
 * verification service is unavailable", else the client's generic text.
 */
export function formMessage(err: ApiError): string {
  if (err.status >= 500 && CATALOGUE[err.code]) return `${CATALOGUE[err.code].title}.`;
  return err.message;
}

export function explain(err: ApiError): ErrorExplanation {
  return (
    CATALOGUE[err.code] ?? {
      title: err.status >= 500 ? "Something went wrong" : "The request could not be completed",
      temporary: err.status >= 500 || err.status === 0,
      action: err.status >= 500 ? "retry" : "none",
    }
  );
}

/** "in 3 minutes", "in about 2 hours" for a Retry-After delay. */
export function formatDelay(seconds: number): string {
  if (seconds < 60) return `in ${Math.max(1, Math.round(seconds))} seconds`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `in ${minutes} minute${minutes === 1 ? "" : "s"}`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `in about ${hours} hour${hours === 1 ? "" : "s"}`;
  return `in about ${Math.round(hours / 24)} days`;
}

/** A local date-time ("28 Oct, 14:35") for an ISO timestamp from the API, or null. */
export function formatLocalTime(iso: unknown): string | null {
  if (typeof iso !== "string" || !iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** One sentence on when the request can be tried again, from resets_at or Retry-After. */
export function whenRetry(err: ApiError): string | null {
  const reset = formatLocalTime(err.extra.resets_at);
  if (reset) return `You can submit again after ${reset}.`;
  if (err.retryAfter && err.retryAfter > 0) return `Try again ${formatDelay(err.retryAfter)}.`;
  return null;
}
