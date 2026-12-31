// SPDX-License-Identifier: AGPL-3.0-only
// app/demos/[id]/page.tsx
import { notFound } from "next/navigation";
import { DEMOS, getDemo } from "@/lib/demos";
import { DemosShell } from "@/components/demos/DemosShell";
import { LanguageTabs } from "@/components/demos/LanguageTabs";
import { DemoDetail } from "@/components/demos/DemosDetail";

export function generateStaticParams() {
  return DEMOS.map((d) => ({ id: d.id }));
}

export async function generateMetadata({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const demo = getDemo(id);
  if (!demo) return { title: "Demo Not Found" };

  return {
    title: `${demo.name} analysis`,
    alternates: { canonical: `/demos/${demo.id}` },
    description: `${demo.name} (${demo.language}) - ${demo.description}.`,
  };
}

export default async function DemoPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const demo = getDemo(id);
  if (!demo) notFound();

  return (
    <DemosShell demoCount={DEMOS.length} activeDemo={demo}>
      <LanguageTabs activeDemoId={demo.id} />
      <main id="main" tabIndex={-1} className="outline-none mx-auto max-w-7xl px-6 py-12">
        <DemoDetail demo={demo} />
      </main>
    </DemosShell>
  );
}