// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/slices/viewer/page.tsx — the signed-in 3D slice viewer: the samples, and a slice file of your own.
import { PrototypeCard } from "@/components/sliceviewer/PrototypeCard";
import { SliceViewer } from "@/components/sliceviewer/SliceViewer";

export default function SignedInSliceViewerPage() {
  return (
    <div className="mx-auto max-w-6xl">
      <h2 className="text-2xl font-semibold tracking-tight text-slate-50">3D slice viewer</h2>
      <PrototypeCard variant="signedIn" className="mt-4" />
      <div className="mt-6">
        <SliceViewer fileLoading />
      </div>
    </div>
  );
}
