// SPDX-License-Identifier: AGPL-3.0-only
// components/usage/UsageMeters.tsx — the user's allowance as meters (GET /usage).
import { formatLocalTime } from "@/lib/api/errors";
import { formatBytes } from "@/lib/api/jobs";
import { LANGUAGE_LABELS, slocLimitSummary, type Usage, type UsageWindow } from "@/lib/api/usage";

export function Meter({ label, used, limit, hint }: { label: string; used: number; limit: number | null; hint?: string | null }) {
  const pct = limit && limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  const full = limit !== null && used >= limit;
  return (
    <div className="min-w-0 rounded-xl border border-slate-800 bg-slate-950/50 p-4">
      <div className="flex items-baseline justify-between gap-3">
        <p className="text-sm text-slate-300">{label}</p>
        <p className={`shrink-0 text-sm font-semibold ${full ? "text-amber-200" : "text-slate-100"}`}>
          {used} <span className="font-normal text-slate-400">of {limit ?? "—"}</span>
        </p>
      </div>
      <div
        className="mt-2 h-2 overflow-hidden rounded-full bg-slate-800"
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={limit ?? undefined}
        aria-valuenow={used}
      >
        <div className={`h-full rounded-full ${full ? "bg-amber-400" : "bg-emerald-500"}`} style={{ width: `${pct}%` }} />
      </div>
      {hint && <p className="mt-2 text-xs text-slate-400">{hint}</p>}
    </div>
  );
}

function resetHint(w: UsageWindow): string | null {
  const when = formatLocalTime(w.resets_at);
  return when ? `Oldest counted use frees up at ${when}.` : null;
}

export function AnalysisMeters({ usage }: { usage: Usage }) {
  const a = usage.analyses;
  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
      <Meter label="Running or queued now" used={a.active} limit={a.concurrent_limit} />
      <Meter label="Last 24 hours" used={a.last_24h.used} limit={a.last_24h.limit} hint={resetHint(a.last_24h)} />
      {a.last_30d && <Meter label="Last 30 days" used={a.last_30d.used} limit={a.last_30d.limit} hint={resetHint(a.last_30d)} />}
    </div>
  );
}

function MeterSkeleton({ hint }: { hint?: boolean }) {
  return (
    <div aria-hidden className="min-w-0 rounded-xl border border-slate-800 bg-slate-950/50 p-4">
      <div className="flex h-5 items-center justify-between gap-3">
        <span className="h-3 w-28 rounded bg-slate-800" />
        <span className="h-3 w-12 rounded bg-slate-800" />
      </div>
      <div className="mt-2 h-2 rounded-full bg-slate-800" />
      {hint && (
        <div className="mt-2 flex h-4 items-center">
          <span className="h-2.5 w-40 max-w-full rounded bg-slate-800" />
        </div>
      )}
    </div>
  );
}

/** Placeholder with the meters' footprint, so the page does not shift when usage arrives. */
export function AnalysisMetersSkeleton() {
  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
      <MeterSkeleton />
      <MeterSkeleton hint />
      <MeterSkeleton hint />
    </div>
  );
}

export function RepositoryLimits({ usage }: { usage: Usage }) {
  const rows = [
    ["Lines of code", slocLimitSummary(usage)],
    ["Source files", usage.limits.max_files.toLocaleString()],
    ["Checkout size", formatBytes(usage.limits.max_repo_bytes)],
  ];
  const ll = usage.language_limits;
  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        {rows.map(([k, v]) => (
          <div key={k} className="rounded-xl border border-slate-800 bg-slate-950/50 p-4">
            <dt className="text-sm text-slate-400">{k}</dt>
            <dd className="mt-1 text-lg font-semibold text-slate-100">{v}</dd>
          </div>
        ))}
      </dl>
      {ll?.enabled && <LanguageLimitTable limits={ll} />}
    </div>
  );
}

/** The lines-of-code limit per predominant language, with the rule for mixed repositories. */
function LanguageLimitTable({ limits }: { limits: NonNullable<Usage["language_limits"]> }) {
  const langs = Object.keys(LANGUAGE_LABELS).filter((l) => l in limits.by_language);
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-4">
      <p className="text-sm text-slate-300">
        Repository size limits vary by programming language. A repository is measured after download; a language
        that makes up at least {limits.predominant_share_pct} % of its code sets the limit. Otherwise the lowest
        limit among its languages with at least {limits.material_share_pct} % applies, and other repositories use{" "}
        {limits.fallback_max_sloc.toLocaleString()} lines.
      </p>
      <dl className="mt-3 grid grid-cols-1 gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
        {langs.map((l) => (
          <div key={l} className="flex justify-between gap-3 border-b border-slate-800/70 pb-1">
            <dt className="text-slate-400">{LANGUAGE_LABELS[l]}</dt>
            <dd className="font-medium text-slate-100">{limits.by_language[l].toLocaleString()} lines</dd>
          </div>
        ))}
      </dl>
      <p className="mt-3 text-xs text-slate-400">
        Some repositories may exceed the available processing resources even when they are below the stated limit.
      </p>
    </div>
  );
}
