// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/signup/SignupPageInner.tsx
"use client";

import { useState, useEffect, useRef, FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { signup, fetchCurrentUser, getGithubAuthUrl, getGoogleAuthUrl } from "@/lib/api/auth";
import { errMessage, isApiError } from "@/lib/api/client";
import { formMessage, whenRetry } from "@/lib/api/errors";
import { safeNext } from "@/lib/safeNext";
import { TurnstileChallenge, useChallengeConfig, type ChallengeHandle } from "@/components/auth/TurnstileChallenge";
import { PVizMark } from "@/components/PVizMark";

export function SignupPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const rawNext = searchParams.get("next");
  const nextPath = safeNext(rawNext);
  const loginHref = rawNext
    ? `/login?next=${encodeURIComponent(rawNext)}`
    : "/login";
  const verifyPendingHref = rawNext
    ? `/signup/verify-pending?next=${encodeURIComponent(rawNext)}`
    : "/signup/verify-pending";

  const [email, setEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [githubLoading, setGithubLoading] = useState(false);
  const [googleLoading, setGoogleLoading] = useState(false);
  // An OAuth error in the URL is shown from the first render.
  const [error, setError] = useState<string | null>(() => {
    const oauthError = searchParams.get("error");
    if (oauthError === "github_failed") return "GitHub sign in failed. Please try again or use email.";
    if (oauthError === "google_failed") return "Google sign in failed. Please try again or use email.";
    return null;
  });

  const oauthBusy = githubLoading || googleLoading || submitting;

  // Server-verified Turnstile (the API decides; GET /auth/challenge says whether it is on).
  const { config: challenge, failed: challengeConfigFailed } = useChallengeConfig();
  const challengeOn = challenge?.enforced === true;
  const [challengeToken, setChallengeToken] = useState<string | null>(null);
  const challengeRef = useRef<ChallengeHandle>(null);

  useEffect(() => {
    let cancelled = false;

    async function check() {
      try {
        await fetchCurrentUser({ noAuthRedirect: true });
        if (!cancelled) router.replace(nextPath); // already signed in
      } catch {
        // not signed in: the form is already shown (no layout shift)
      }
    }

    check();
    return () => {
      cancelled = true;
    };
  }, [router, nextPath]);

  async function handleGithubSignin() {
    setGithubLoading(true);
    setError(null);
    try {
      const url = await getGithubAuthUrl();
      window.location.href = url;
    } catch {
      setError("Failed to initiate GitHub sign in. Please try again.");
      setGithubLoading(false);
    }
  }

  async function handleGoogleSignin() {
    setGoogleLoading(true);
    setError(null);
    try {
      const url = await getGoogleAuthUrl();
      window.location.href = url;
    } catch {
      setError("Failed to initiate Google sign in. Please try again.");
      setGoogleLoading(false);
    }
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (challengeOn && !challengeToken) {
      setError("Complete the verification check above the button first.");
      return;
    }
    setSubmitting(true);
    setError(null);

    try {
      await signup({ email, turnstile_token: challengeToken ?? undefined });
      router.replace(verifyPendingHref);
    } catch (err: unknown) {
      const retry = isApiError(err) ? whenRetry(err) : null;
      setError([(isApiError(err) ? formMessage(err) : errMessage(err)) ?? "Sign-up failed.", retry].filter(Boolean).join(" "));
      // A token is single use: get a fresh one for the next attempt.
      challengeRef.current?.reset();
      setSubmitting(false);
      return;
    }
  }

  return (
    <div className="w-full max-w-2xl mx-auto">
      <div className="mb-6 text-center">
        <Link
          href="/"
          className="text-sm text-slate-400 hover:text-emerald-400 transition-colors"
        >
          ← Back to PViz
        </Link>
      </div>

      {/* Header */}
      <div className="text-center mb-8">
        <div className="mb-5 inline-flex justify-center">
          <PVizMark size={88} alt="PViz logo" priority />
        </div>
        <h1 className="text-2xl font-bold tracking-tight mb-2">Create your account</h1>
        <p className="text-sm text-slate-400">
          Free to use with an account, within fair-use limits
        </p>
      </div>

      <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
        {/* What the free service includes (after the form) */}
        <div className="order-2 rounded-xl border border-emerald-500/20 bg-slate-900 p-6">
          <div className="flex items-center gap-2 mb-4">
            <div className="flex items-center justify-center h-8 w-8 rounded-lg bg-emerald-600/20">
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" className="h-5 w-5 text-emerald-400" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M12 22c5.523 0 10-4.477 10-10S17.523 2 12 2 2 6.477 2 12s4.477 10 10 10z" />
                <path d="m9 12 2 2 4-4" />
              </svg>
            </div>
            <h3 className="text-sm font-semibold text-emerald-400">What&apos;s Included Free</h3>
          </div>

          <ul className="space-y-3">
            <li className="flex items-start gap-3">
              <svg className="h-5 w-5 text-emerald-400 flex-shrink-0 mt-0.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
              </svg>
              <div>
                <p className="text-sm font-medium text-slate-200">Free with an account</p>
                <p className="text-xs text-slate-300 mt-0.5">Analyze GitHub, GitLab and Bitbucket repositories at no cost, public or private. Sign-up needs a verified email address.</p>
              </div>
            </li>
            <li className="flex items-start gap-3">
              <svg className="h-5 w-5 text-emerald-400 flex-shrink-0 mt-0.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
              </svg>
              <div>
                <p className="text-sm font-medium text-slate-200">Fair-use limits</p>
                <p className="text-xs text-slate-300 mt-0.5">A small number of analyses per day, with repository size limits. Your usage page shows your exact limits.</p>
              </div>
            </li>
            <li className="flex items-start gap-3">
              <svg className="h-5 w-5 text-emerald-400 flex-shrink-0 mt-0.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
              </svg>
              <div>
                <p className="text-sm font-medium text-slate-200">Nothing to buy</p>
                <p className="text-xs text-slate-300 mt-0.5">Free to use. No payment details are needed.</p>
              </div>
            </li>
          </ul>
        </div>

        {/* Form card - Right Side */}
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-6">

          {/* OAuth buttons */}
          <div className="space-y-3 mb-4">
            {/* GitHub */}
            <button
              type="button"
              onClick={handleGithubSignin}
              disabled={oauthBusy}
              className="w-full flex items-center justify-center gap-3 rounded-lg border border-slate-700 bg-slate-950 px-4 py-2.5 text-sm font-medium text-slate-200 hover:bg-slate-800 hover:border-slate-600 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
            >
              {githubLoading ? (
                <svg className="animate-spin h-4 w-4" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" />
                </svg>
              ) : (
                <svg viewBox="0 0 24 24" className="h-5 w-5 fill-current" xmlns="http://www.w3.org/2000/svg">
                  <path d="M12 0C5.374 0 0 5.373 0 12c0 5.302 3.438 9.8 8.207 11.387.599.111.793-.261.793-.577v-2.234c-3.338.726-4.033-1.416-4.033-1.416-.546-1.387-1.333-1.756-1.333-1.756-1.089-.745.083-.729.083-.729 1.205.084 1.839 1.237 1.839 1.237 1.07 1.834 2.807 1.304 3.492.997.107-.775.418-1.305.762-1.604-2.665-.305-5.467-1.334-5.467-5.931 0-1.311.469-2.381 1.236-3.221-.124-.303-.535-1.524.117-3.176 0 0 1.008-.322 3.301 1.23A11.509 11.509 0 0 1 12 5.803c1.02.005 2.047.138 3.006.404 2.291-1.552 3.297-1.23 3.297-1.23.653 1.653.242 2.874.118 3.176.77.84 1.235 1.911 1.235 3.221 0 4.609-2.807 5.624-5.479 5.921.43.372.823 1.102.823 2.222v3.293c0 .319.192.694.801.576C20.566 21.797 24 17.3 24 12c0-6.627-5.373-12-12-12z" />
                </svg>
              )}
              {githubLoading ? "Redirecting to GitHub…" : "Continue with GitHub"}
            </button>

            {/* Google */}
            <button
              type="button"
              onClick={handleGoogleSignin}
              disabled={oauthBusy}
              className="w-full flex items-center justify-center gap-3 rounded-lg border border-slate-700 bg-slate-950 px-4 py-2.5 text-sm font-medium text-slate-200 hover:bg-slate-800 hover:border-slate-600 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
            >
              {googleLoading ? (
                <svg className="animate-spin h-4 w-4" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" />
                </svg>
              ) : (
                <svg viewBox="0 0 24 24" className="h-5 w-5" xmlns="http://www.w3.org/2000/svg">
                  <path d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" fill="#4285F4" />
                  <path d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" fill="#34A853" />
                  <path d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z" fill="#FBBC05" />
                  <path d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" fill="#EA4335" />
                </svg>
              )}
              {googleLoading ? "Redirecting to Google…" : "Continue with Google"}
            </button>
          </div>

          {/* Divider */}
          <div className="relative mb-4">
            <div className="absolute inset-0 flex items-center">
              <div className="w-full border-t border-slate-700" />
            </div>
            <div className="relative flex justify-center text-xs">
              <span className="bg-slate-900 px-2 text-slate-400">or continue with email</span>
            </div>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            {/* Email */}
            <div>
              <label className="block text-sm font-medium text-slate-200 mb-2" htmlFor="email">
                Email address
              </label>
              <input
                id="email"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-4 py-2.5 text-sm text-slate-100 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-emerald-600/40 focus:border-emerald-600"
                type="email"
                autoComplete="email"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </div>

            <p className="text-xs text-slate-400">
              We&apos;ll email you a link. You choose your password when you open it, which also confirms the address is yours.
            </p>

            {/* Verification check (Turnstile), verified by the API */}
            {challengeOn && challenge?.site_key && (
              <TurnstileChallenge ref={challengeRef} siteKey={challenge.site_key} action="signup" onToken={setChallengeToken} />
            )}
            {challengeConfigFailed && (
              <p className="text-xs text-slate-400">
                The verification check could not be prepared. If sign-up is refused, reload the page.
              </p>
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
              disabled={oauthBusy}
              className="w-full rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-medium text-slate-950 hover:bg-emerald-500 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
            >
              {submitting ? (
                <span className="flex items-center justify-center gap-2">
                  <svg className="animate-spin h-4 w-4" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
                    <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                    <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" />
                  </svg>
                  Sending your link…
                </span>
              ) : (
                "Start analyzing for free"
              )}
            </button>

            {/* No credit card required */}
            <p className="text-xs text-center text-slate-400 flex items-center justify-center gap-1.5">
              <svg className="h-3.5 w-3.5 flex-shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
                <path strokeLinecap="round" strokeLinejoin="round" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z" />
              </svg>
              No payment details needed
            </p>

            {/* Terms */}
            <p className="text-xs text-center text-slate-400">
              By creating an account, you agree to our{" "}
              <Link href="/terms" className="text-emerald-400 underline underline-offset-2 hover:text-emerald-300">
                Terms of Service
              </Link>
            </p>
          </form>
        </div>
      </div>

      {/* Login link */}
      <div className="mt-6 text-center">
        <p className="text-sm text-slate-400">
          Already have an account?{" "}
          <Link
            href={loginHref}
            className="font-medium text-emerald-400 hover:text-emerald-300 transition-colors"
          >
            Sign in
          </Link>
        </p>
      </div>
    </div>
  );
}