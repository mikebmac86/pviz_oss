// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/verify-email/VerifyEmailPageInner.tsx
"use client";

import { FormEvent, useEffect, useState } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import Link from "next/link";

import { verifyEmail } from "@/lib/api/auth";
import { safeNext } from "@/lib/safeNext";
import { errMessage, isApiError } from "@/lib/api/client";

// The link from the verification email. Signing up asks for an address only: the person who owns the address
// chooses the password here, when they open the link, so no one else can ever have set one for it. The token goes
// once in the body of POST /auth/verify with the password, which also signs this browser in.
export function VerifyEmailPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const token = searchParams.get("token") ?? "";
  const rawNext = searchParams.get("next") ?? null;
  const nextPath = safeNext(rawNext);

  // A missing token is an error from the first render.
  const [status, setStatus] = useState<"form" | "success" | "error">(token ? "form" : "error");
  const [message, setMessage] = useState<string>(token ? "" : "Missing verification token.");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [countdown, setCountdown] = useState(3);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setFormError(null);
    if (password !== confirm) {
      setFormError("Passwords do not match.");
      return;
    }
    if (password.length < 8) {
      setFormError("Password must be at least 8 characters.");
      return;
    }
    setSubmitting(true);
    try {
      // API v2: 200 {message} on success; 400 verification_token_invalid / _expired when the link is dead.
      const res = await verifyEmail(token, password);
      setStatus("success");
      setMessage(res.message || "Your email has been verified and your password is set.");
    } catch (err: unknown) {
      if (isApiError(err) && (err.code === "verification_token_invalid" || err.code === "verification_token_expired")) {
        setStatus("error");
        setMessage(errMessage(err) || "Verification failed.");
      } else {
        // The link may still be good (a mistyped field, a network error): stay on the form.
        setFormError(errMessage(err) || "Verification failed. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  // Countdown and redirect on success
  useEffect(() => {
    if (status !== "success") return;

    const timer = setInterval(() => {
      setCountdown((prev) => {
        if (prev <= 1) {
          router.replace(nextPath);
          return 0;
        }
        return prev - 1;
      });
    }, 1000);

    return () => clearInterval(timer);
  }, [status, router, nextPath]);

  if (status === "form") {
    return (
      <div className="w-full max-w-md mx-auto">
        <div className="text-center mb-8">
          <div className="inline-flex items-center justify-center h-12 w-12 rounded-xl bg-sky-900/30 border border-sky-700/40 mb-4">
            <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" className="h-6 w-6 text-sky-400" fill="none" stroke="currentColor" strokeWidth="2">
              <rect x="3" y="11" width="18" height="11" rx="2" ry="2" />
              <path d="M7 11V7a5 5 0 0 1 10 0v4" />
            </svg>
          </div>
          <h1 className="text-2xl font-bold tracking-tight mb-2">Choose your password</h1>
          <p className="text-sm text-slate-400">
            This confirms your email address and finishes creating your PViz account
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900 p-6">
          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="block text-sm font-medium text-slate-200 mb-2" htmlFor="password">
                Password
              </label>
              <input
                id="password"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-4 py-2.5 text-sm text-slate-100 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-emerald-600/40 focus:border-emerald-600"
                type="password"
                autoComplete="new-password"
                placeholder="••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </div>

            <div>
              <label className="block text-sm font-medium text-slate-200 mb-2" htmlFor="confirm">
                Confirm password
              </label>
              <input
                id="confirm"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-4 py-2.5 text-sm text-slate-100 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-emerald-600/40 focus:border-emerald-600"
                type="password"
                autoComplete="new-password"
                placeholder="••••••••"
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
                required
              />
              <p className="mt-1.5 text-xs text-slate-400">Must be at least 8 characters</p>
            </div>

            {formError && (
              <div role="alert" className="rounded-lg border border-red-500/40 bg-red-950/40 p-3">
                <p className="text-sm text-red-200">{formError}</p>
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-medium text-slate-950 hover:bg-emerald-500 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
            >
              {submitting ? "Verifying…" : "Verify email and set password"}
            </button>
          </form>
        </div>
      </div>
    );
  }

  if (status === "success") {
    return (
      <div className="w-full max-w-md mx-auto">
        <div className="text-center mb-8">
          <div className="inline-flex items-center justify-center h-12 w-12 rounded-xl bg-emerald-900/30 border border-emerald-700/40 mb-4">
            <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" className="h-6 w-6 text-emerald-400" fill="none" stroke="currentColor" strokeWidth="2.5">
              <path d="M20 6L9 17l-5-5" />
            </svg>
          </div>
          <h1 className="text-2xl font-bold tracking-tight mb-2 text-emerald-400">
            Email verified!
          </h1>
          <p className="text-sm text-slate-400">{message}</p>
        </div>

        <div className="rounded-xl border border-emerald-500/40 bg-emerald-950/40 p-6 mb-6 text-center">
          <p className="text-sm text-emerald-200 mb-2">
            Your account is now active and you are signed in
          </p>
          <p className="text-xs text-emerald-300/80">
            Continuing in {countdown} second{countdown !== 1 ? 's' : ''}…
          </p>
        </div>

        <div className="text-center">
          <Link
            href={nextPath}
            className="inline-block rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-medium text-slate-950 hover:bg-emerald-500 transition-colors"
          >
            Continue
          </Link>
        </div>
      </div>
    );
  }

  // Error state
  return (
    <div className="w-full max-w-md mx-auto">
      <div className="text-center mb-8">
        <div className="inline-flex items-center justify-center h-12 w-12 rounded-xl bg-red-900/30 border border-red-700/40 mb-4">
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" className="h-6 w-6 text-red-400" fill="none" stroke="currentColor" strokeWidth="2">
            <circle cx="12" cy="12" r="10" />
            <path d="M12 8v4M12 16h.01" />
          </svg>
        </div>
        <h1 className="text-2xl font-bold tracking-tight mb-2 text-red-400">
          Verification failed
        </h1>
        <p className="text-sm text-slate-400">{message}</p>
      </div>

      <div className="rounded-xl border border-red-500/40 bg-red-950/40 p-6 mb-6">
        <p className="text-sm text-red-200 mb-4 text-center">
          The verification link may be invalid, expired, or already used.
        </p>
        <div className="flex flex-col gap-2">
          <Link
            href="/signup/verify-pending"
            className="w-full rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-medium text-center text-slate-950 hover:bg-emerald-500 transition-colors"
          >
            Get a new link
          </Link>
          <Link
            href="/login"
            className="w-full rounded-lg border border-slate-700 bg-slate-900 px-4 py-2.5 text-sm font-medium text-center text-slate-200 hover:bg-slate-800 transition-colors"
          >
            Back to sign in
          </Link>
        </div>
      </div>
    </div>
  );
}