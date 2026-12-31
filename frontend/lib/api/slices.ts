// SPDX-License-Identifier: AGPL-3.0-only
// lib/api/slices.ts — slicer (API contract v2): capabilities, slice jobs, manifests.
import { apiFetch } from "@/lib/api/client";
import type { SliceCapabilities, SliceRequestPayload, SliceResultManifest } from "@/types/slicing";

export async function getSliceCapabilities(): Promise<SliceCapabilities> {
  return apiFetch<SliceCapabilities>({ path: "/api/slices/capabilities" });
}

/**
 * POST /api/slices. Returns the slice job's manifest: status "queued" for a new job, or an
 * identical earlier job reused as is (no new usage). Errors: 409 job_not_completed,
 * 410 artifact_expired, 409 concurrency_limit, 429 quota_exhausted, 503 slicing_paused /
 * capacity_exhausted.
 */
export async function submitSliceJob(
  payload: SliceRequestPayload,
  idempotencyKey: string,
): Promise<SliceResultManifest> {
  return apiFetch<SliceResultManifest>({
    path: "/api/slices",
    method: "POST",
    body: payload,
    headers: { "Idempotency-Key": idempotencyKey },
    timeoutMs: 30_000,
  });
}

/** The manifest with freshly signed download URLs (re-signed on every GET). */
export async function getSliceJob(sliceJobId: string): Promise<SliceResultManifest> {
  return apiFetch<SliceResultManifest>({ path: `/api/slices/${encodeURIComponent(sliceJobId)}` });
}

export function isSliceTerminal(status: string): boolean {
  return status === "complete" || status === "completed" || status === "failed" || status === "expired";
}
