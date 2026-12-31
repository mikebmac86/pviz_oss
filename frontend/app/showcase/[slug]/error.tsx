// SPDX-License-Identifier: AGPL-3.0-only
// app/showcase/[slug]/error.tsx
//
// Fixes applied vs. original draft:
//   - reset prop added so users can retry without full navigation.
//   - Palette aligned to slate/emerald design system.

"use client";

import Link from "next/link";

export default function ShowcaseErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main id="main" tabIndex={-1} className="outline-none mx-auto max-w-6xl px-6 py-10">
      <h1 className="text-2xl font-semibold tracking-tight text-slate-50">
        Something went wrong
      </h1>
      <p className="mt-2 text-sm text-slate-400">
        {error?.message || "Unable to load this showcase."}
      </p>
      <div className="mt-6 flex gap-3">
        <button
          onClick={reset}
          className="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-slate-950 transition-colors hover:bg-emerald-500"
        >
          Try again
        </button>
        <Link
          href="/showcase/archive"
          className="rounded-lg border border-slate-700/60 bg-slate-800/60 px-4 py-2 text-sm font-medium text-slate-200 transition-colors hover:bg-slate-800/80 hover:text-slate-50"
        >
          Back to archive
        </Link>
      </div>
    </main>
  );
}