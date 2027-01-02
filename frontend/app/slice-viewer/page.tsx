// SPDX-License-Identifier: AGPL-3.0-only
// app/slice-viewer/page.tsx — the public 3D slice viewer: samples only (loading your own slice is on /slices/viewer).
import { SiteFooter } from "@/components/layout/SiteFooter";
import { SiteNav } from "@/components/SiteNav";
import { PrototypeCard } from "@/components/sliceviewer/PrototypeCard";
import { SliceViewer } from "@/components/sliceviewer/SliceViewer";

export const metadata = {
  title: "3D slice viewer",
  alternates: { canonical: "/slice-viewer" },
  description:
    "Explore slices of public repositories as 3D graphs in your browser: blast radius, import cycles, request paths, one function's calls, duplicated code, unused code and changes between revisions. A prototype.",
};

export default function SliceViewerPage() {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-50">
      <SiteNav />
      <main id="main" tabIndex={-1} className="outline-none mx-auto max-w-7xl px-6 py-12">
        <h1 className="text-3xl font-semibold text-white">3D slice viewer</h1>
        <p className="mt-2 max-w-3xl text-sm text-slate-300">
          A slice is a focused view of an analysis: the files that depend on one file, the path from one file to another, an import cycle, a request
          followed through the code, one function&apos;s callers and callees, duplicated code, or the external packages a repository uses. Unused code
          and the changes between two revisions are laid over a repository map. Pick one of the samples and turn it around: where a dot sits tells you
          which directory it belongs to and how far it is from the centre of the question.
        </p>
        <PrototypeCard variant="public" className="mt-6" />
        <div className="mt-8">
          <SliceViewer fileLoading={false} />
        </div>
      </main>
      <SiteFooter className="mt-16" />
    </div>
  );
}
