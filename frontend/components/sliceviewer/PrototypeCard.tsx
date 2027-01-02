// SPDX-License-Identifier: AGPL-3.0-only
// components/sliceviewer/PrototypeCard.tsx
// Says plainly what state the 3D viewer is in. The public page offers the samples and points signed-in visitors to the
// page where they can load their own slice; the signed-in page says where a slice comes from.

import Link from "next/link";

const LINK = "text-emerald-400 underline underline-offset-2 hover:text-emerald-300";

export function PrototypeCard({ variant, className = "" }: { variant: "public" | "signedIn"; className?: string }) {
  return (
    <aside
      aria-label="About this prototype"
      className={`rounded-xl border border-amber-400/40 bg-amber-400/10 p-4 text-sm text-slate-200 ${className}`}
    >
      <p className="font-semibold text-amber-200">
        <span className="mr-2 rounded-full border border-amber-400/60 px-2 py-0.5 text-xs uppercase tracking-wide">Prototype</span>
        This viewer is an early prototype.
      </p>
      {variant === "public" ? (
        <>
          <p className="mt-2">
            The samples below are slices of the public showcase repositories (one, shopdemo, is a small synthetic app written to show a database and
            events). Loading your own slice is built, and it is
            available when you are signed in:{" "}
            <Link href="/slices/viewer" className={LINK}>
              open the signed-in viewer
            </Link>
            . We are watching for demand before investing further, so if you would use it,{" "}
            <Link href="/contact" className={LINK}>
              tell us
            </Link>
            .
          </p>
          <p className="mt-2 text-slate-400">Samples come in two sizes where the slicer had trimmed them: Reduced (its default caps) and Full.</p>
        </>
      ) : (
        <p className="mt-2">
          Load a slice file made with the{" "}
          <Link href="/slices" className={LINK}>
            Slicer
          </Link>{" "}
          or the <code className="rounded bg-slate-800 px-1">pviz slice</code> command. It is read in your browser and nothing is uploaded. The samples
          from the showcase repositories are here too. A file of unused code or of changes between two revisions goes on the repository map that is
          open. It is a prototype, so expect rough edges, and tell us what you would change.
        </p>
      )}
    </aside>
  );
}
