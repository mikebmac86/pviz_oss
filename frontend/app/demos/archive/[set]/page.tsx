// SPDX-License-Identifier: AGPL-3.0-only
// app/demos/archive/[set]/page.tsx
import Link from "next/link";
import { notFound } from "next/navigation";
import { ARCHIVE, getArchivedSet } from "@/lib/demos";
import { DemosShell } from "@/components/demos/DemosShell";

export function generateStaticParams() {
  return ARCHIVE.map((s) => ({ set: s.id }));
}

export async function generateMetadata({ params }: { params: Promise<{ set: string }> }) {
  const { set } = await params;
  const s = getArchivedSet(set);
  return s ? { title: `Demo archive: ${s.label}`,
    alternates: { canonical: `/demos/archive/${s.id}` }, description: `${s.demos.length} archived demo analyses, ${s.label}.` } : { title: "Archived set not found" };
}

export default async function ArchivedSetPage({ params }: { params: Promise<{ set: string }> }) {
  const { set } = await params;
  const s = getArchivedSet(set);
  if (!s) notFound();
  return (
    <DemosShell
      demoCount={s.demos.length}
      title={s.label}
      subtitle={<>An archived set. <Link href="/demos/archive" className="text-emerald-400 hover:text-emerald-300">All archived sets</Link> · <Link href="/demos" className="text-emerald-400 hover:text-emerald-300">current demos</Link></>}
    >
      <main id="main" tabIndex={-1} className="outline-none mx-auto max-w-7xl px-6 py-12">
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {s.demos.map((d) => (
            <Link
              key={d.id}
              href={`/demos/archive/${s.id}/${d.id}`}
              className="flex flex-col rounded-xl border border-slate-700/60 bg-slate-800/40 p-6 transition hover:border-emerald-500/40"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-xl font-semibold text-white">{d.name}</div>
                  <div className="text-sm text-slate-400">{d.description}</div>
                </div>
                <div className={`shrink-0 rounded-full bg-gradient-to-r ${d.color} px-3 py-1 text-sm font-medium text-on-color`}>{d.language}</div>
              </div>
              <div className="mt-4 grid grid-cols-2 gap-3 text-sm text-slate-300">
                <div>
                  <div className="text-slate-400">Files</div>
                  <div className="font-semibold text-slate-100">{d.headline.files.toLocaleString()}</div>
                </div>
                <div>
                  <div className="text-slate-400">{d.headline.callScope === "production" ? "In-repo calls resolved (production)" : "In-repo calls resolved"}</div>
                  <div className="font-semibold text-slate-100">{d.headline.inRepoPct}%</div>
                </div>
              </div>
              <div className="mt-auto pt-5 font-mono text-xs text-slate-400">
                {d.provenance.commit.slice(0, 10)} · {d.provenance.commitDate}
              </div>
            </Link>
          ))}
        </div>
      </main>
    </DemosShell>
  );
}
