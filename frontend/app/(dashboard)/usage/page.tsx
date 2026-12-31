// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/usage/page.tsx — usage and limits of the free service (GET /usage).
"use client";

import { Loader2 } from "lucide-react";
import { useCallback, useState } from "react";
import { AnalysisMeters, Meter, RepositoryLimits } from "@/components/usage/UsageMeters";
import { ApiErrorPanel } from "@/components/ui/ApiErrorPanel";
import { type ApiError, isApiError } from "@/lib/api/client";
import { formatLocalTime } from "@/lib/api/errors";
import { getUsage, type Usage } from "@/lib/api/usage";
import { useLoad } from "@/lib/usePolling";

export default function UsagePage() {
  const [usage, setUsage] = useState<Usage | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  const load = useCallback(async () => {
    try {
      setUsage(await getUsage());
      setError(null);
    } catch (e) {
      if (isApiError(e)) setError(e);
    }
  }, []);
  useLoad(load);

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight text-slate-50">Usage and limits</h2>
        <p className="mt-2 max-w-3xl text-slate-300">
          PViz is free to use with an account. To keep it available for everyone, each account has limits on how many
          analyses and slices it can run and on repository size. Limits count over <strong>rolling windows</strong> (the
          last 24 hours and the last 30 days), not calendar days: each use frees up 24 hours or 30 days after it started.
        </p>
      </div>

      {error && <ApiErrorPanel error={error} onRetry={() => void load()} />}
      {!usage && !error && (
        <p role="status" className="flex items-center gap-2 text-slate-300">
          <Loader2 aria-hidden className="h-4 w-4 animate-spin motion-reduce:animate-none" /> Loading usage…
        </p>
      )}

      {usage && (
        <>
          {(!usage.service.submissions_enabled || !usage.service.slicing_enabled) && (
            <div role="status" className="rounded-xl border border-amber-500/40 bg-amber-950/40 p-4 text-sm text-amber-50">
              {!usage.service.submissions_enabled && <p>New analyses are temporarily paused.</p>}
              {!usage.service.slicing_enabled && <p>Slicing is temporarily paused.</p>}
            </div>
          )}

          <Section title="Analyses" text="Analyses that are queued, running or completed count. Analyses you cancel, and analyses that fail because of a problem on our side, do not.">
            <AnalysisMeters usage={usage} />
          </Section>

          <Section title="Slices" text="Slice jobs generate focused views of a completed analysis.">
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <Meter label="Running or queued now" used={usage.slices.active} limit={usage.slices.concurrent_limit} />
              <Meter
                label="Last 24 hours"
                used={usage.slices.last_24h.used}
                limit={usage.slices.last_24h.limit}
                hint={formatLocalTime(usage.slices.last_24h.resets_at) ? `Oldest counted use frees up at ${formatLocalTime(usage.slices.last_24h.resets_at)}.` : null}
              />
            </div>
          </Section>

          <Section title="Repository limits" text="Repositories over a limit are refused after they are downloaded. Refusals do not use your allowance, but repeated refusals are limited.">
            <RepositoryLimits usage={usage} />
            <div className="mt-3">
              <Meter label="Refused submissions in the last 24 hours" used={usage.rejected_analyses_24h} limit={usage.rejected_analyses_limit} />
            </div>
          </Section>

          {usage.overridden.length > 0 && (
            <p className="text-sm text-slate-400">Some of your limits were adjusted for your account ({usage.overridden.join(", ")}).</p>
          )}
          <p className="text-xs text-slate-400">Times are shown in your local time zone.</p>
        </>
      )}
    </div>
  );
}

function Section({ title, text, children }: { title: string; text: string; children: React.ReactNode }) {
  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6">
      <h3 className="text-lg font-semibold text-slate-100">{title}</h3>
      <p className="mt-1 mb-4 text-sm text-slate-400">{text}</p>
      {children}
    </section>
  );
}
