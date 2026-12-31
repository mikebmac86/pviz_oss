// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/signup/verify-pending/VerifyPendingPageInner.tsx
"use client";

import { useEffect, useState } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import Link from "next/link";

import { fetchCurrentUser, resendVerificationEmail } from "@/lib/api/auth";
import { safeNext } from "@/lib/safeNext";
import { errMessage } from "@/lib/api/client";

export function VerifyPendingPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const rawNext = searchParams.get("next");
  const nextPath = safeNext(rawNext);

  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(true);
  // Only an account that already existed before passwords moved to verification can be signed in while unverified.
  const [signedIn, setSignedIn] = useState(false);
  const [resendSuccess, setResendSuccess] = useState(false);

  useEffect(() => {
    let cancelled = false;

    async function check() {
      try {
        const user = await fetchCurrentUser({ noAuthRedirect: true });

        if (!cancelled) {
          if (user.is_verified) {
            router.replace(nextPath);
            return;
          }
          setSignedIn(true);
          setChecking(false);
        }
      } catch {
        if (!cancelled) setChecking(false);
      }
    }

    check();
    return () => {
      cancelled = true;
    };
  }, [router, nextPath]);

  if (checking) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900 p-6 text-center">
        <p className="text-sm text-slate-400">Checking account status…</p>
      </div>
    );
  }

  async function handleResend() {
    setSending(true);
    setError(null);
    setResendSuccess(false);

    try {
      await resendVerificationEmail();
      setResendSuccess(true);
    } catch (err: unknown) {
      setError(errMessage(err) ?? "Failed to resend verification email.");
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="w-full max-w-md mx-auto">
      {/* Header */}
      <div className="text-center mb-8">
        <div className="inline-flex items-center justify-center h-12 w-12 rounded-xl bg-sky-900/30 border border-sky-700/40 mb-4">
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" className="h-6 w-6 text-sky-400" fill="none" stroke="currentColor" strokeWidth="2">
            <rect x="3" y="5" width="18" height="14" rx="2" />
            <path d="M3 7l9 6 9-6" />
          </svg>
        </div>
        <h1 className="text-2xl font-bold tracking-tight mb-2">Check your email</h1>
        <p className="text-sm text-slate-400">
          We&apos;ve sent you a verification link
        </p>
      </div>

      {/* Instructions card */}
      <div className="rounded-xl border border-slate-800 bg-slate-900 p-6 mb-6">
        <div className="space-y-4">
          <div className="flex items-start gap-3">
            <div className="flex-shrink-0 flex items-center justify-center h-6 w-6 rounded-full bg-emerald-900/30 border border-emerald-700/40 text-emerald-400 text-xs font-bold">
              1
            </div>
            <div>
              <p className="text-sm font-medium text-slate-200 mb-1">Check your inbox</p>
              <p className="text-xs text-slate-400">
                Look for an email from PViz with the subject &quot;Verify your PViz account&quot;
              </p>
            </div>
          </div>

          <div className="flex items-start gap-3">
            <div className="flex-shrink-0 flex items-center justify-center h-6 w-6 rounded-full bg-emerald-900/30 border border-emerald-700/40 text-emerald-400 text-xs font-bold">
              2
            </div>
            <div>
              <p className="text-sm font-medium text-slate-200 mb-1">Click the verification link</p>
              <p className="text-xs text-slate-400">
                Open it to confirm your address and choose your password
              </p>
            </div>
          </div>

          <div className="flex items-start gap-3">
            <div className="flex-shrink-0 flex items-center justify-center h-6 w-6 rounded-full bg-emerald-900/30 border border-emerald-700/40 text-emerald-400 text-xs font-bold">
              3
            </div>
            <div>
              <p className="text-sm font-medium text-slate-200 mb-1">You are signed in</p>
              <p className="text-xs text-slate-400">
                Once your password is set you go straight in
              </p>
            </div>
          </div>
        </div>
      </div>

      {/* Success message for resend */}
      {resendSuccess && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-950/40 p-4 mb-6">
          <p className="text-sm text-emerald-200 text-center">
            ✓ Verification email resent successfully
          </p>
        </div>
      )}

      {/* Error */}
      {error && (
        <div className="rounded-xl border border-red-500/40 bg-red-950/40 p-4 mb-6">
          <p className="text-sm text-red-200">{error}</p>
        </div>
      )}

      {signedIn ? (
        <>
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-6 mb-6">
          <p className="text-sm font-medium text-slate-200 mb-3 text-center">
            Didn&apos;t receive the email?
          </p>
          <button
            onClick={handleResend}
            disabled={sending}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-4 py-2.5 text-sm font-medium text-slate-200 hover:bg-slate-900 hover:border-slate-600 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
          >
            {sending ? (
              <span className="flex items-center justify-center gap-2">
                <svg className="animate-spin h-4 w-4" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" />
                </svg>
                Sending…
              </span>
            ) : (
              "Resend verification email"
            )}
          </button>

          <p className="text-xs text-slate-400 text-center mt-3">
            Check your spam folder if you don&apos;t see it
          </p>
        </div>
        </>
      ) : (
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-6 mb-6">
          <p className="text-sm font-medium text-slate-200 mb-3 text-center">
            Didn&apos;t receive the email?
          </p>
          <p className="text-xs text-slate-400 text-center mb-3">
            Check your spam folder. If it isn&apos;t there, enter the same address on the sign-up page again and we will
            send a new link. The newest link is the one that works.
          </p>
          <Link
            href={rawNext ? `/signup?next=${encodeURIComponent(rawNext)}` : "/signup"}
            className="block w-full rounded-lg border border-slate-700 bg-slate-950 px-4 py-2.5 text-sm font-medium text-center text-slate-200 hover:bg-slate-900 hover:border-slate-600 transition-colors"
          >
            Back to sign up
          </Link>
        </div>
      )}

      {/* Sign in link */}
      <div className="text-center">
        <p className="text-sm text-slate-400">
          Already verified?{" "}
          <Link
            href={`/login${rawNext ? `?next=${encodeURIComponent(rawNext)}` : ""}`}
            className="font-medium text-emerald-400 hover:text-emerald-300 transition-colors"
          >
            Sign in
          </Link>
        </p>
      </div>
    </div>
  );
}