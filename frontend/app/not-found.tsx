// SPDX-License-Identifier: AGPL-3.0-only
// app/not-found.tsx — the site-wide 404 (P1-V07: was Next.js's unstyled default page).
import Link from "next/link";
import { SiteNav } from "@/components/SiteNav";
import { SiteFooter } from "@/components/layout/SiteFooter";

export default function NotFound() {
  return (
    <div className="flex min-h-dvh flex-col bg-slate-950 text-slate-50">
      <SiteNav />
      <main id="main" className="flex flex-1 items-center justify-center px-4 py-16">
        <div className="max-w-lg text-center">
          <p className="text-sm font-medium uppercase tracking-wide text-emerald-400">Error 404</p>
          <h1 className="mt-3 text-3xl font-bold tracking-tight sm:text-4xl">Page not found</h1>
          <p className="mt-4 text-slate-300">
            The page you are looking for does not exist or has moved. PViz is free to use with an account, within usage
            limits.
          </p>
          <div className="mt-8 flex flex-wrap justify-center gap-3">
            <Link href="/" className="inline-flex min-h-11 items-center rounded-lg bg-emerald-600 px-5 font-medium text-slate-950 hover:bg-emerald-500">
              Go to the home page
            </Link>
            {/* No prefetch: /dashboard is behind sign-in, so for an anonymous visitor the prefetch is
                redirected to the login page, and the router never finishes reading a redirected prefetch
                (the page then never reaches network idle). */}
            <Link href="/dashboard" prefetch={false} className="inline-flex min-h-11 items-center rounded-lg border border-slate-700 px-5 font-medium text-slate-100 hover:bg-slate-800">
              Open your dashboard
            </Link>
          </div>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
