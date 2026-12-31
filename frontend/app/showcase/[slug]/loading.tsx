// SPDX-License-Identifier: AGPL-3.0-only
// app/showcase/[slug]/loading.tsx
//
// Palette aligned to slate/emerald design system.

export default function ShowcaseLoading() {
  return (
    <main id="main" tabIndex={-1} className="outline-none mx-auto max-w-6xl px-6 py-10">
      {/* Back nav skeleton */}
      <div className="mb-8 flex items-center justify-between">
        <div className="h-4 w-20 animate-pulse rounded bg-slate-800" />
        <div className="h-4 w-16 animate-pulse rounded bg-slate-800" />
      </div>

      {/* Tags row */}
      <div className="flex gap-2">
        {[60, 80, 64, 72].map((w) => (
          <div
            key={w}
            className="h-6 animate-pulse rounded-full bg-slate-800"
            style={{ width: w }}
          />
        ))}
      </div>

      {/* Title */}
      <div className="mt-4 h-9 w-3/4 animate-pulse rounded bg-slate-800" />
      <div className="mt-3 h-4 w-1/2 animate-pulse rounded bg-slate-800" />

      {/* Summary bullets */}
      <div className="mt-6 grid gap-2">
        {[90, 75, 80].map((w) => (
          <div
            key={w}
            className="h-4 animate-pulse rounded bg-slate-800/60"
            style={{ width: `${w}%` }}
          />
        ))}
      </div>

      {/* KPI row */}
      <div className="mt-8 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[1, 2, 3, 4].map((i) => (
          <div key={i} className="h-20 animate-pulse rounded-2xl bg-slate-800" />
        ))}
      </div>

      {/* Downloads card */}
      <div className="mt-8 h-40 animate-pulse rounded-2xl bg-slate-800" />

      {/* Block skeletons */}
      <div className="mt-10 grid gap-6">
        <div className="h-32 animate-pulse rounded-2xl bg-slate-800" />
        <div className="h-48 animate-pulse rounded-2xl bg-slate-800" />
        <div className="h-40 animate-pulse rounded-2xl bg-slate-800" />
      </div>
    </main>
  );
}