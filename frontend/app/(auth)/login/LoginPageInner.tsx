// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/login/LoginPageInner.tsx
"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { login, fetchCurrentUser, getGithubAuthUrl, getGoogleAuthUrl } from "@/lib/api/auth";
import { errMessage, isApiError } from "@/lib/api/client";
import { formMessage, whenRetry } from "@/lib/api/errors";
import { safeNext } from "@/lib/safeNext";
import { TurnstileChallenge, useChallengeConfig, type ChallengeHandle } from "@/components/auth/TurnstileChallenge";
import { PVizMark } from "@/components/PVizMark";

export function LoginPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const rawNext = searchParams.get("next");
  const nextPath = safeNext(rawNext);
  const signupHref = rawNext
    ? `/signup?next=${encodeURIComponent(rawNext)}`
    : "/signup";

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [githubLoading, setGithubLoading] = useState(false);
  const [googleLoading, setGoogleLoading] = useState(false);
  // An OAuth error in the URL is shown from the first render (same as the signup page).
  const [error, setError] = useState<string | null>(() => {
    const oauthError = searchParams.get("error");
    if (oauthError === "github_failed") return "GitHub sign in failed. Please try again or use email.";
    if (oauthError === "google_failed") return "Google sign in failed. Please try again or use email.";
    return null;
  });

  const oauthBusy = githubLoading || googleLoading || submitting;

  // After repeated failed sign-ins the API asks for a Turnstile check (challenge_required).
  const { config: challenge } = useChallengeConfig();
  const [needChallenge, setNeedChallenge] = useState(false);
  const [challengeToken, setChallengeToken] = useState<string | null>(null);
  const challengeRef = useRef<ChallengeHandle>(null);

  useEffect(() => {
    let cancelled = false;

    // Already signed in? Go on. The form renders immediately (no layout shift while checking).
    async function check() {
      try {
        await fetchCurrentUser({ noAuthRedirect: true });
        if (!cancelled) router.replace(nextPath);
      } catch {
        // not signed in: stay on the form
      }
    }

    check();
    return () => {
      cancelled = true;
    };
  }, [router, nextPath, searchParams]);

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
    if (needChallenge && !challengeToken) {
      setError("Complete the verification check, then sign in.");
      return;
    }
    setSubmitting(true);
    setError(null);

    try {
      await login({ email, password, turnstile_token: challengeToken ?? undefined });
      router.replace(nextPath);
    } catch (err: unknown) {
      const retry = isApiError(err) ? whenRetry(err) : null;
      if (isApiError(err) && (err.code === "challenge_required" || err.code === "challenge_failed")) {
        setNeedChallenge(true);
        setError(
          err.code === "challenge_required"
            ? "For your protection, complete the verification check, then sign in again."
            : "The verification check did not succeed. Complete it again, then sign in.",
        );
      } else {
        const hint = isApiError(err) && err.code === "invalid_credentials"
          ? "If you signed up but never opened the email link, sign up again with the same address to get a new one."
          : null;
        setError([(isApiError(err) ? formMessage(err) : errMessage(err)) ?? "Sign-in failed.", retry, hint].filter(Boolean).join(" "));
      }
      // A token is single use.
      challengeRef.current?.reset();
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="w-full max-w-md mx-auto">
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
        <h1 className="text-2xl font-bold tracking-tight mb-2">
          Welcome back
        </h1>
        <p className="text-sm text-slate-400">
          Sign in to access your PViz dashboard
        </p>
      </div>

      {/* Form card */}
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

          {/* Password */}
          <div>
            <label
              className="block mb-2 text-sm font-medium text-slate-200"
              htmlFor="password"
            >
              Password
            </label>
            <input
              id="password"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-4 py-2.5 text-sm text-slate-100 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-emerald-600/40 focus:border-emerald-600"
              type="password"
              autoComplete="current-password"
              placeholder="••••••••"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
            <div className="mt-2 text-right">
              <Link
                href="/forgot-password"
                className="text-xs text-emerald-400 hover:text-emerald-300 transition-colors"
              >
                Forgot password?
              </Link>
            </div>
          </div>

          {/* Verification check, only after the API asked for one */}
          {needChallenge && challenge?.site_key && (
            <TurnstileChallenge ref={challengeRef} siteKey={challenge.site_key} action="login" onToken={setChallengeToken} />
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
                Signing in…
              </span>
            ) : (
              "Sign in"
            )}
          </button>
        </form>
      </div>

      {/* Sign up link */}
      <div className="mt-6 text-center">
        <p className="text-sm text-slate-400">
          Don&apos;t have an account?{" "}
          <Link
            href={signupHref}
            className="font-medium text-emerald-400 hover:text-emerald-300 transition-colors"
          >
            Create one now
          </Link>
        </p>
      </div>
    </div>
  );
}