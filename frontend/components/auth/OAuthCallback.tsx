// SPDX-License-Identifier: AGPL-3.0-only
// components/auth/OAuthCallback.tsx — finishes GitHub / Google sign-in (GET /auth/<p>/callback).
//
// The API checks the state cookie, exchanges the code with the provider and sets the session
// cookie. Failures are explained by their stable code (identity_conflict,
// provider_email_unverified, oauth_state_invalid, oauth_provider_unavailable, ...); the raw
// server response is never shown.
"use client";

import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { ApiErrorPanel } from "@/components/ui/ApiErrorPanel";
import { apiFetch, type ApiError, isApiError } from "@/lib/api/client";

export function OAuthCallback({ provider, label }: { provider: "github" | "google"; label: string }) {
  const router = useRouter();
  const params = useSearchParams();
  const [error, setError] = useState<ApiError | null>(null);

  // The provider reports a refusal or failure in `error` (OAuth 2.0: access_denied when the user declined) and
  // sends no code. That used to be ignored and the API called with an empty code; now the page says what
  // happened and the API is not called. The provider's free-text error_description is not shown.
  const providerError = params.get("error");
  const callbackProblem: ApiError | null =
    providerError || !params.get("code")
      ? {
          status: 0,
          code: providerError === "access_denied" ? "oauth_access_denied" : "oauth_callback_incomplete",
          message:
            providerError === "access_denied"
              ? `${label} sign-in was cancelled: access was not granted. You can try again or use email and password.`
              : `${label} did not complete the sign-in. Please try again.`,
          extra: {},
        }
      : null;
  const shownError = callbackProblem ?? error;

  useEffect(() => {
    const code = params.get("code");
    const state = params.get("state");
    if (params.get("error") || !code) return;   // callbackProblem: nothing to send
    let cancelled = false;
    const q = new URLSearchParams({ code, state: state ?? "" });
    apiFetch({ path: `/auth/${provider}/callback?${q.toString()}`, noAuthRedirect: true })
      .then(() => {
        if (!cancelled) router.replace("/dashboard");
      })
      .catch((e) => {
        if (cancelled) return;
        setError(
          isApiError(e)
            ? e
            : { status: 0, code: "oauth_failed", message: `${label} sign-in failed.`, extra: {} },
        );
      });
    return () => {
      cancelled = true;
    };
  }, [params, provider, label, router]);

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900 p-6 text-center sm:p-8">
      {shownError ? (
        <div className="space-y-4 text-left">
          <h1 className="text-lg font-semibold text-slate-50">{label} sign-in did not complete</h1>
          <ApiErrorPanel error={shownError} />
          <Link href="/login" className="inline-flex min-h-10 items-center text-sm font-medium text-emerald-300 underline underline-offset-4">
            Back to sign in
          </Link>
        </div>
      ) : (
        <p role="status" className="flex items-center justify-center gap-2 text-slate-200">
          <Loader2 aria-hidden className="h-5 w-5 animate-spin text-emerald-400 motion-reduce:animate-none" />
          Signing you in with {label}…
        </p>
      )}
    </div>
  );
}
