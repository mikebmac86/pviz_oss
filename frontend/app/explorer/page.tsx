// SPDX-License-Identifier: AGPL-3.0-only
// app/explorer/page.tsx
import { Explorer } from "@/components/explorer/Explorer";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { SiteNav } from "@/components/SiteNav";

export const metadata = {
  title: "Explorer",
  alternates: { canonical: "/explorer" },
  description: "Browse a PViz bundle's files, dependencies, calls and import cycles, and compare two runs, in your browser.",
};

export default function ExplorerPage() {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-50">
      <SiteNav />
      <main id="main" tabIndex={-1} className="outline-none mx-auto max-w-7xl px-6 py-12">
        <h1 className="text-3xl font-semibold text-white">Explorer</h1>
        <p className="mt-2 max-w-3xl text-sm text-slate-300">
          Open a bundle to browse its files by how many other files depend on them, and follow any file to what it
          depends on, what depends on it, its resolved calls and its import cycle. Add a baseline bundle of an earlier run
          to see what changed between the two: files added, removed or changed, dependencies and calls added or removed,
          and import cycles that are new, changed or resolved.
        </p>
        <div className="mt-8">
          <Explorer />
        </div>
      </main>
      <SiteFooter className="mt-16" />
    </div>
  );
}
