// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/account/page.tsx — profile, verification, password, sign-out (API v2).
"use client";

import { CheckCircle2, Loader2, MailWarning } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { ApiErrorPanel } from "@/components/ui/ApiErrorPanel";
import { changePassword, type CurrentUser, fetchCurrentUser, logout, resendVerificationEmail } from "@/lib/api/auth";
import { type ApiError, isApiError } from "@/lib/api/client";
import { formatLocalTime } from "@/lib/api/errors";
import { ThemeToggle } from "@/components/ThemeToggle";

const input =
  "mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2.5 text-slate-100 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40";

export default function AccountPage() {
  const router = useRouter();
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [resend, setResend] = useState<"idle" | "sending" | "sent">("idle");
  const [resendError, setResendError] = useState<ApiError | null>(null);
  const [signingOut, setSigningOut] = useState(false);
  const [signOutError, setSignOutError] = useState<ApiError | null>(null);

  useEffect(() => {
    fetchCurrentUser()
      .then(setUser)
      .catch((e) => isApiError(e) && setError(e));
  }, []);

  async function doResend() {
    setResend("sending");
    setResendError(null);
    try {
      await resendVerificationEmail();
      setResend("sent");
    } catch (e) {
      if (isApiError(e)) setResendError(e);
      setResend("idle");
    }
  }

  // A failed sign-out used to be unhandled and still went to /login, as if every session had ended. Now only a
  // confirmed sign-out (or a 401: the session had already ended) leaves the page; otherwise the user is told the
  // sessions are still open and can try again.
  async function signOut() {
    setSigningOut(true);
    setSignOutError(null);
    try {
      await logout();
      router.push("/login");
    } catch (e) {
      if (isApiError(e) && e.status === 401) {
        router.push("/login");
        return;
      }
      setSignOutError({
        status: isApiError(e) ? e.status : 0,
        code: isApiError(e) ? e.code : "logout_failed",
        message: "Sign-out did not complete: you are still signed in on your devices. Try again.",
        extra: {},
      });
      setSigningOut(false);
    }
  }

  if (error) return <ApiErrorPanel error={error} />;
  if (!user) {
    return (
      <p role="status" className="flex items-center gap-2 text-slate-300">
        <Loader2 aria-hidden className="h-4 w-4 animate-spin motion-reduce:animate-none" /> Loading account…
      </p>
    );
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <section aria-labelledby="profile-title" className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6">
        <h2 id="profile-title" className="text-lg font-semibold text-slate-100">Profile</h2>
        <dl className="mt-4 space-y-4 text-sm">
          <div>
            <dt className="text-slate-400">Email</dt>
            <dd className="mt-0.5 break-all font-medium text-slate-100">{user.email}</dd>
          </div>
          <div>
            <dt className="text-slate-400">Email verification</dt>
            <dd className="mt-1">
              {user.is_verified ? (
                <span className="inline-flex items-center gap-1.5 text-emerald-200">
                  <CheckCircle2 aria-hidden className="h-4 w-4" /> Verified
                </span>
              ) : (
                <span className="flex flex-wrap items-center gap-3">
                  <span className="inline-flex items-center gap-1.5 text-amber-200">
                    <MailWarning aria-hidden className="h-4 w-4" /> Not verified
                  </span>
                  <button
                    type="button"
                    onClick={doResend}
                    disabled={resend !== "idle"}
                    className="min-h-9 rounded-md border border-slate-700 px-3 text-slate-100 hover:bg-slate-800 disabled:opacity-60"
                  >
                    {resend === "sent" ? "Verification email sent" : resend === "sending" ? "Sending…" : "Resend verification email"}
                  </button>
                </span>
              )}
            </dd>
            {resendError && <ApiErrorPanel className="mt-3" error={resendError} />}
          </div>
          {user.created_at && (
            <div>
              <dt className="text-slate-400">Member since</dt>
              <dd className="mt-0.5 text-slate-100">{formatLocalTime(user.created_at)}</dd>
            </div>
          )}
        </dl>
      </section>

      <ChangePassword />

      <section aria-labelledby="appearance-title" className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6">
        <h2 id="appearance-title" className="text-lg font-semibold text-slate-100">Appearance</h2>
        <p className="mt-1 text-sm text-slate-400">System follows your device and changes with it. Light and Dark stay as you set them, on this browser.</p>
        <ThemeToggle className="mt-4" />
      </section>

      <section aria-labelledby="signout-title" className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6">
        <h2 id="signout-title" className="text-lg font-semibold text-slate-100">Sign out</h2>
        <p className="mt-1 text-sm text-slate-400">Signing out ends your sessions on every device.</p>
        <button
          type="button"
          onClick={signOut}
          disabled={signingOut}
          className="mt-4 inline-flex min-h-10 items-center gap-2 rounded-lg border border-slate-700 px-4 text-sm font-medium text-slate-100 hover:bg-slate-800 disabled:opacity-60"
        >
          {signingOut && <Loader2 aria-hidden className="h-4 w-4 animate-spin motion-reduce:animate-none" />}
          Sign out everywhere
        </button>
        {signOutError && <ApiErrorPanel className="mt-3" error={signOutError} />}
      </section>
    </div>
  );
}

function ChangePassword() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setDone(false);
    setError(null);
    setLocalError(null);
    if (next.length < 8) return setLocalError("The new password must have at least 8 characters.");
    if (next !== confirm) return setLocalError("The new passwords do not match.");
    setBusy(true);
    try {
      await changePassword(current, next); // the API sets a new session cookie for this browser
      setDone(true);
      setCurrent("");
      setNext("");
      setConfirm("");
    } catch (err) {
      if (isApiError(err)) setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="password-title" className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6">
      <h2 id="password-title" className="text-lg font-semibold text-slate-100">Change password</h2>
      <p className="mt-1 text-sm text-slate-400">
        You stay signed in here; every other session of your account is signed out. Accounts created with GitHub or
        Google sign-in have no password; use “Forgot password” on the sign-in page to set one.
      </p>
      <form onSubmit={submit} className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2" noValidate>
        <div className="sm:col-span-2">
          <label htmlFor="current-password" className="text-sm text-slate-200">Current password</label>
          <input id="current-password" type="password" autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} className={input} />
        </div>
        <div>
          <label htmlFor="new-password" className="text-sm text-slate-200">New password</label>
          <input id="new-password" type="password" autoComplete="new-password" required minLength={8} value={next} onChange={(e) => setNext(e.target.value)} aria-describedby="new-password-help" className={input} />
          <p id="new-password-help" className="mt-1 text-xs text-slate-400">At least 8 characters.</p>
        </div>
        <div>
          <label htmlFor="confirm-password" className="text-sm text-slate-200">Confirm new password</label>
          <input id="confirm-password" type="password" autoComplete="new-password" required value={confirm} onChange={(e) => setConfirm(e.target.value)} className={input} />
        </div>
        <div className="sm:col-span-2 space-y-3">
          {localError && <p role="alert" className="text-sm text-red-200">{localError}</p>}
          {error && <ApiErrorPanel error={error} />}
          {done && (
            <p role="status" className="rounded-lg border border-emerald-600/40 bg-emerald-950/40 p-3 text-sm text-emerald-50">
              Password changed. Other sessions were signed out.
            </p>
          )}
          <button
            type="submit"
            disabled={busy || !current || !next}
            className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-emerald-600 px-4 text-sm font-medium text-slate-950 hover:bg-emerald-500 disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400"
          >
            {busy && <Loader2 aria-hidden className="h-4 w-4 animate-spin motion-reduce:animate-none" />}
            Change password
          </button>
        </div>
      </form>
    </section>
  );
}
