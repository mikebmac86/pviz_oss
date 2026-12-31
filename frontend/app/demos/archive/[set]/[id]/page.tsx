// SPDX-License-Identifier: AGPL-3.0-only
// app/demos/archive/[set]/[id]/page.tsx
import Link from "next/link";
import { notFound } from "next/navigation";
import { ARCHIVE, getArchivedDemo, getArchivedSet } from "@/lib/demos";
import { DemosShell } from "@/components/demos/DemosShell";
import { DemoDetail } from "@/components/demos/DemosDetail";

export function generateStaticParams() {
  return ARCHIVE.flatMap((s) => s.demos.map((d) => ({ set: s.id, id: d.id })));
}

export async function generateMetadata({ params }: { params: Promise<{ set: string; id: string }> }) {
  const { set, id } = await params;
  const demo = getArchivedDemo(set, id);
  if (!demo) return { title: "Archived demo not found" };
  return {
    title: `Demo archive: ${demo.name} (${set})`,
    alternates: { canonical: `/demos/archive/${set}/${demo.id}` },
    description: `${demo.name} (${demo.language}), archived analysis of ${set} - ${demo.description}.`,
    robots: { index: false }, // the current demo is the page to find; archived pages stay reachable
  };
}

export default async function ArchivedDemoPage({ params }: { params: Promise<{ set: string; id: string }> }) {
  const { set, id } = await params;
  const s = getArchivedSet(set);
  const demo = getArchivedDemo(set, id);
  if (!s || !demo) notFound();
  return (
    <DemosShell activeDemo={demo} title={`${demo.name}: ${s.label}`} subtitle={<>An archived analysis.</>}>
      <main id="main" tabIndex={-1} className="outline-none mx-auto max-w-7xl px-6 py-12">
        <nav aria-label="Archive" className="mb-6 flex flex-wrap gap-x-4 gap-y-1 text-sm">
          <Link href={`/demos/archive/${s.id}`} className="text-emerald-400 hover:text-emerald-300">
            ← {s.label}
          </Link>
          <Link href="/demos/archive" className="text-slate-400 hover:text-slate-200">All archived sets</Link>
          <Link href={`/demos/${demo.id}`} className="text-slate-400 hover:text-slate-200">Current analysis of {demo.name}</Link>
        </nav>
        <DemoDetail demo={demo} archivedIn={{ id: s.id, label: s.label }} />
      </main>
    </DemosShell>
  );
}
