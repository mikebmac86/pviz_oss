// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/ShowcaseShell.tsx

import type { ReactNode } from "react";
import Link from "next/link";
import { SiteNav } from "@/components/SiteNav";
import { SiteFooter } from "@/components/layout/SiteFooter";

export function ShowcaseShell({ children }: { children: ReactNode }) {
  return (
    <>
      <SiteNav />
      {/* min-h-dvh: the footer starts below the fold, so it does not jump when a client-loaded page (evidence) fills in. */}
      <main id="main" tabIndex={-1} className="outline-none mx-auto min-h-dvh max-w-7xl px-4 py-8 sm:px-6 sm:py-10">
        <div className="mb-8">
          <Link href="/showcase/archive" className="text-sm text-slate-300 transition-colors hover:text-emerald-300">
            ← Showcase archive
          </Link>
        </div>
        {children}
      </main>
      <SiteFooter className="mt-16" />
    </>
  );
}
