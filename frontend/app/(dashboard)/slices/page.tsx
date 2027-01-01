// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/slices/page.tsx — the slicer: focused views of a completed analysis.
"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { SliceDropzone } from "@/components/slicing/SliceDropzone";

export default function SlicesPage() {
  return (
    <Suspense fallback={null}>
      <SlicesInner />
    </Suspense>
  );
}

function SlicesInner() {
  const job = useSearchParams().get("job") ?? undefined;
  return (
    <div className="mx-auto max-w-5xl">
      <div className="mb-6">
        <h2 className="text-2xl font-semibold tracking-tight text-slate-50">Generate focused outputs from a completed analysis</h2>
        <p className="mt-2 max-w-3xl text-slate-300">
          Choose one of your completed analyses, pick a slice family, and generate smaller artifacts: nodes, edges,
          cycles, directories, tests, hubs, entrypoints, blast radius, language facts, symbols, frameworks, call
          diagnostics or affected tests.
        </p>
        <p className="mt-2 max-w-3xl text-sm text-slate-400">
          To see a slice as a 3D graph, open the{" "}
          <Link href="/slices/viewer" className="text-emerald-400 underline underline-offset-2 hover:text-emerald-300">
            3D slice viewer
          </Link>{" "}
          (a prototype) and load the file you generated.
        </p>
      </div>
      <SliceDropzone initialJobId={job} />
    </div>
  );
}
