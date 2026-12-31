// SPDX-License-Identifier: AGPL-3.0-only
// app/demos/archive/page.tsx
import Link from "next/link";
import { ARCHIVE } from "@/lib/demos";
import { DemosShell } from "@/components/demos/DemosShell";

export const metadata = {
  title: "Demo archive",
  alternates: { canonical: "/demos/archive" },
  description: "Earlier sets of PViz demo analyses: the overview of every demo and a few focused slices.",
};

export default function DemoArchivePage() {
  return (
    <DemosShell
      demoCount={ARCHIVE.length}
      countLabel="Archived sets"
      title="Demo archive"
      subtitle={<>Earlier sets of demo analyses. The current set is on the <Link href="/demos" className="text-emerald-400 hover:text-emerald-300">demos page</Link>.</>}
    >
      <main id="main" tabIndex={-1} className="outline-none mx-auto max-w-7xl px-6 py-12">
        <div className="mb-8 rounded-xl border border-slate-700/60 bg-slate-900 p-5 text-sm text-slate-300">
          <p className="font-medium text-slate-100">What an archived set keeps</p>
          <p className="mt-1">
            Each archived demo keeps its overview: the headline numbers, call resolution, findings, limitations, the commit it was
            analyzed at and the analyzer revision. It keeps three focused slices (cycles, hubs and frameworks). The full bundles,
            the complete outputs and the other slices are published for the current set only. The numbers of an archived set are the
            analyzer&apos;s of that date and are not updated: a later analyzer resolves more calls.
          </p>
        </div>
        {ARCHIVE.length === 0 ? (
          <p className="text-slate-400">No earlier sets yet.</p>
        ) : (
          <ul className="grid gap-4 md:grid-cols-2">
            {ARCHIVE.map((s) => {
              const languages = new Set(s.demos.filter((d) => d.language !== "Polyglot").map((d) => d.language));
              return (
                <li key={s.id}>
                  <Link
                    href={`/demos/archive/${s.id}`}
                    className="flex h-full flex-col rounded-xl border border-slate-700/60 bg-slate-800/40 p-6 transition hover:border-emerald-500/40"
                  >
                    <div className="text-xl font-semibold text-white">{s.label}</div>
                    <div className="mt-1 text-sm text-slate-400">
                      {s.demos.length} analyses in {languages.size} languages · analyzer revision{s.analyzerRevisions.length > 1 ? "s" : ""}{" "}
                      <span className="font-mono">{s.analyzerRevisions.map((r) => r.slice(0, 8)).join(", ") || "n/a"}</span>
                    </div>
                    <div className="mt-3 text-sm text-slate-300">{[...languages].join(", ")}</div>
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </main>
    </DemosShell>
  );
}
