// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/forgot-password/page.tsx
"use client";

import { FormEvent, useRef, useState } from "react";
import Link from "next/link";
import { KeyRound, MailCheck } from "lucide-react";
import { requestPasswordReset } from "@/lib/api/auth";
import { errMessage, isApiError } from "@/lib/api/client";
import { formMessage } from "@/lib/api/errors";
import { TurnstileChallenge, useChallengeConfig, type ChallengeHandle } from "@/components/auth/TurnstileChallenge";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { config: challenge } = useChallengeConfig();
  const challengeOn = challenge?.enforced === true;
  const [challengeToken, setChallengeToken] = useState<string | null>(null);
  const challengeRef = useRef<ChallengeHandle>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (challengeOn && !challengeToken) {
      setError("Complete the verification check first.");
      return;
    }
    setSubmitting(true);
    setError(null);

    try {
      await requestPasswordReset(email, challengeToken ?? undefined);
      setDone(true);
    } catch (err: unknown) {
      setError((isApiError(err) ? formMessage(err) : errMessage(err)) ?? "Something went wrong.");
    } finally {
      // A token is single use: the next request needs a new one.
      challengeRef.current?.reset();
      setSubmitting(false);
    }
  }

  return (
    <div className="w-full max-w-md mx-auto">
      {/* Header */}
      <div className="text-center mb-8">
        <div className="inline-flex items-center justify-center h-12 w-12 rounded-xl bg-sky-900/30 border border-sky-700/40 mb-4">
          {done ? <MailCheck aria-hidden className="h-6 w-6 text-sky-300" /> : <KeyRound aria-hidden className="h-6 w-6 text-sky-300" />}
        </div>
        <h1 className="text-2xl font-bold tracking-tight mb-2">Reset your password</h1>
        <p className="text-sm text-slate-400">
          {done 
            ? "Check your email for the reset link" 
            : "We'll send you a link to reset your password"
          }
        </p>
      </div>

      {done ? (
        /* Success state */
        <div className="space-y-6">
          <div className="rounded-xl border border-emerald-500/40 bg-emerald-950/40 p-6 text-center">
            <div className="inline-flex items-center justify-center h-10 w-10 rounded-full bg-emerald-900/30 border border-emerald-700/40 mb-4">
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" className="h-5 w-5 text-emerald-400" fill="none" stroke="currentColor" strokeWidth="2.5">
                <path d="M20 6L9 17l-5-5" />
              </svg>
            </div>
            <p className="text-sm text-emerald-200 font-medium mb-2">Request received</p>
            <p className="text-xs text-emerald-300/80">
              If an account exists for <strong>{email}</strong>, a password reset link is on its way. The link
              works for one hour.
            </p>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
            <p className="text-xs text-slate-400 mb-3">
              <strong className="text-slate-300">Didn&apos;t receive the email?</strong>
              <br />
              Check your spam folder or try again in a few minutes.
            </p>
            <button
              onClick={() => setDone(false)}
              className="text-xs text-emerald-400 hover:text-emerald-300 transition-colors"
            >
              Try a different email →
            </button>
          </div>

          <div className="text-center">
            <Link
              href="/login"
              className="inline-flex items-center gap-1 text-sm text-slate-400 hover:text-slate-300 transition-colors"
            >
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M19 12H5M12 19l-7-7 7-7" />
              </svg>
              Back to sign in
            </Link>
          </div>
        </div>
      ) : (
        /* Form state */
        <div className="space-y-6">
          <div className="rounded-xl border border-slate-800 bg-slate-900 p-6">
            <form onSubmit={handleSubmit} className="space-y-4">
              {/* Email */}
              <div>
                <label className="block text-sm font-medium text-slate-200 mb-2" htmlFor="email">
                  Email address
                </label>
                <input
                  id="email"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-4 py-2.5 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-emerald-600/40 focus:border-emerald-600"
                  type="email"
                  autoComplete="email"
                  placeholder="you@example.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  required
                />
              </div>

              {challengeOn && challenge?.site_key && (
                <TurnstileChallenge
                  ref={challengeRef}
                  siteKey={challenge.site_key}
                  action="password_reset"
                  onToken={setChallengeToken}
                />
              )}

              {/* Error */}
              {error && (
                <div role="alert" className="rounded-lg border border-red-500/40 bg-red-950/40 p-3">
                  <p className="text-sm text-red-200">{error}</p>
                </div>
              )}

              {/* Submit */}
              <button
                type="submit"
                disabled={submitting}
                className="w-full rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-medium text-slate-950 hover:bg-emerald-500 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
              >
                {submitting ? (
                  <span className="flex items-center justify-center gap-2">
                    <svg className="animate-spin h-4 w-4" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
                      <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                      <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" />
                    </svg>
                    Sending link…
                  </span>
                ) : (
                  "Send reset link"
                )}
              </button>
            </form>
          </div>

          <div className="text-center">
            <Link
              href="/login"
              className="inline-flex items-center gap-1 text-sm text-slate-400 hover:text-slate-300 transition-colors"
            >
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M19 12H5M12 19l-7-7 7-7" />
              </svg>
              Back to sign in
            </Link>
          </div>
        </div>
      )}
    </div>
  );
}