// SPDX-License-Identifier: AGPL-3.0-only
// components/ui/ApiErrorPanel.tsx — one consistent explanation of an API error with its recovery.
"use client";

import { AlertTriangle, Clock } from "lucide-react";
import Link from "next/link";
import type { ApiError } from "@/lib/api/client";
import { explain, whenRetry } from "@/lib/api/errors";

export function ApiErrorPanel({
  error,
  onRetry,
  className = "",
}: {
  error: ApiError;
  onRetry?: () => void;
  className?: string;
}) {
  const ex = explain(error);
  const when = whenRetry(error);
  const Icon = ex.temporary ? Clock : AlertTriangle;
  const tone = ex.temporary
    ? "border-amber-500/40 bg-amber-950/40 text-amber-50"
    : "border-red-500/40 bg-red-950/40 text-red-50";
  return (
    <div role="alert" data-error-code={error.code} className={`rounded-xl border p-4 ${tone} ${className}`}>
      <div className="flex gap-3">
        <Icon aria-hidden className="mt-0.5 h-5 w-5 shrink-0" />
        <div className="min-w-0 space-y-1.5 text-sm">
          <p className="font-semibold">{ex.title}</p>
          {error.message && error.message !== ex.title && <p className="break-words opacity-90">{error.message}</p>}
          {error.fieldErrors && error.fieldErrors.length > 0 && (
            <ul className="list-disc pl-5 opacity-90">
              {error.fieldErrors.map((f, i) => (
                <li key={i}>{f.msg}</li>
              ))}
            </ul>
          )}
          {when && <p className="opacity-90">{when}</p>}
          <RecoveryAction action={ex.action} onRetry={onRetry} />
        </div>
      </div>
    </div>
  );
}

function RecoveryAction({ action, onRetry }: { action: string; onRetry?: () => void }) {
  const link = "inline-flex min-h-9 items-center font-medium underline underline-offset-4 hover:no-underline";
  switch (action) {
    case "sign-in":
      return <Link className={link} href="/login">Sign in</Link>;
    case "verify-email":
      return <Link className={link} href="/signup/verify-pending">Verify your email</Link>;
    case "view-usage":
      return <Link className={link} href="/usage">See your usage and limits</Link>;
    case "new-analysis":
      return <Link className={link} href="/jobs/new">Start a new analysis</Link>;
    case "contact":
      return <Link className={link} href="/contact">Contact us</Link>;
    case "retry":
      return onRetry ? (
        <button type="button" className={link} onClick={onRetry}>
          Try again
        </button>
      ) : null;
    default:
      return null;
  }
}
