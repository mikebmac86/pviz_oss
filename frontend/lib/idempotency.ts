// SPDX-License-Identifier: AGPL-3.0-only
// lib/idempotency.ts — one Idempotency-Key per submission intent.
//
// The key is derived from nothing secret: a random UUID created when the user starts a new
// intent. useSubmissionKey() keeps it while the input is unchanged (so a retry after a timeout
// or a network error reuses it and the API replays instead of creating a second job) and makes
// a new one as soon as the input changes or after a submission succeeded.
import { useCallback, useRef } from "react";

export function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;
}

export function useSubmissionKey() {
  const ref = useRef<{ fingerprint: string; key: string } | null>(null);
  /** The key for this input: the same key while the input is the same. */
  const keyFor = useCallback((fingerprint: string): string => {
    if (!ref.current || ref.current.fingerprint !== fingerprint) {
      ref.current = { fingerprint, key: newIdempotencyKey() };
    }
    return ref.current.key;
  }, []);
  /** Forget the key (after a definitive answer): the next submission is a new intent. */
  const reset = useCallback(() => {
    ref.current = null;
  }, []);
  return { keyFor, reset };
}
