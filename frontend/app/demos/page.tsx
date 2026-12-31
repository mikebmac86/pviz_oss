// SPDX-License-Identifier: AGPL-3.0-only
// app/demos/page.tsx
import Link from "next/link";
import { DEMOS, ANALYSIS_DATE, DEMO_LANGUAGE_COUNT } from "@/lib/demos";
import { DemosShell } from "@/components/demos/DemosShell";

export const metadata = {
  title: "Demos",
  alternates: { canonical: "/demos" },
  description: `Structural analyses of open-source repositories in ${DEMO_LANGUAGE_COUNT} languages, generated with the PViz analyzer.`,
};

export default function DemosIndexPage() {
  return (
    <DemosShell demoCount={DEMOS.length}>
      <main id="main" tabIndex={-1} className="outline-none mx-auto max-w-7xl px-6 py-12">
        <div className="mb-8 rounded-xl border border-slate-700/60 bg-slate-900 p-5 text-sm text-slate-200">
          <p className="font-medium">About these demos</p>
          <p className="mt-1 text-slate-300">
            These demos were analyzed on {ANALYSIS_DATE}{" "}
            with the analyzer that hosted analyses use. Every number on these pages comes from the analysis output, and the
            findings marked &ldquo;Cross-checked&rdquo; were compared with a second, separate reading of the source. These are
            spot checks of one repository each, not proof that an analysis is complete or correct. Each page links the exact
            commit and offers the full output for download.
          </p>
        </div>

        <p className="mb-6 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-slate-400">
          <Link
            href="/demos/archive"
            className="inline-flex items-center gap-2 rounded-md border border-slate-600 px-3 py-1.5 font-medium text-slate-100 hover:border-emerald-500/60 hover:text-emerald-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400"
          >
            Past demo sets <span aria-hidden>→</span>
          </Link>
          <span>Earlier sets are kept in the demo archive: each analysis&apos;s overview and a few slices.</span>
        </p>

        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {DEMOS.map((d) => (
            <Link
              key={d.id}
              href={`/demos/${d.id}`}
              className="flex flex-col rounded-xl border border-slate-700/60 bg-slate-800/40 p-6 backdrop-blur-sm transition hover:border-emerald-500/40"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-xl font-semibold text-white">{d.name}</div>
                  <div className="text-sm text-slate-400">{d.description}</div>
                </div>
                <div className={`shrink-0 rounded-full bg-gradient-to-r ${d.color} px-3 py-1 text-sm font-medium text-on-color`}>
                  {d.language}
                </div>
              </div>

              <p className="mt-4 text-sm leading-relaxed text-slate-300">{d.insight}</p>

              <div className="mt-4 grid grid-cols-2 gap-3 text-sm text-slate-300">
                <Stat label="Files" value={d.headline.files.toLocaleString()} />
                <Stat label="Source lines" value={d.headline.sloc.toLocaleString()} />
                <Stat
                  label="Largest cycle"
                  value={d.headline.largestCycle ? `${d.headline.largestCycle} files` : "none"}
                />
                <Stat
                  label={d.headline.callScope === "production" ? "In-repo calls resolved (production)" : "In-repo calls resolved"}
                  value={`${d.headline.inRepoPct}%`}
                />
              </div>

              <div className="mt-auto flex items-center justify-between gap-2 pt-5 text-xs text-slate-400">
                <span className="font-mono">
                  {d.provenance.commit.slice(0, 10)} · {d.provenance.commitDate}
                </span>
                <span>analyzed {d.provenance.analyzedOn}</span>
              </div>
            </Link>
          ))}
        </div>
      </main>
    </DemosShell>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-slate-400">{label}</div>
      <div className="font-semibold text-slate-100">{value}</div>
    </div>
  );
}
