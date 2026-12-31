// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/layout.tsx — sign-in, sign-up, verification and password pages.
//
// Dark, like the rest of the site (P1-V02 / V-05: the light layout clashed with the pages'
// dark panels and made success and error text unreadable), and filling the viewport on every
// screen size (P1-V03: the light background stopped below the card on small screens).
import Link from "next/link";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { PVizMark } from "@/components/PVizMark";

// Rendered per request so the pages' search-parameter reads (`next`, tokens, OAuth errors) happen on the
// server: a static build would ship only the Suspense fallbacks and swap in the forms after hydration,
// which moved the whole card (P1-V04 layout shift).
export const dynamic = "force-dynamic";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col bg-slate-950 text-slate-50">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[60] focus:rounded-md focus:bg-emerald-600 focus:px-4 focus:py-2 focus:text-slate-950"
      >
        Skip to content
      </a>
      <header className="flex h-16 items-center px-4 sm:px-6">
        <Link href="/" className="flex items-center gap-2 rounded-md focus-visible:outline-2 focus-visible:outline-emerald-400">
          <PVizMark size={32} priority />
          <span className="text-lg font-bold tracking-tight">PViz</span>
        </Link>
      </header>
      <main id="main" tabIndex={-1} className="flex flex-1 outline-none justify-center px-4 pb-12 pt-4 sm:items-center sm:pt-0">
        <div className="w-full max-w-md">{children}</div>
      </main>
      <SiteFooter variant="compact" />
    </div>
  );
}
