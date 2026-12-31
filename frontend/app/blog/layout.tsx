// SPDX-License-Identifier: AGPL-3.0-only
// app/blog/layout.tsx
// REVISED — matches slate design system used across rest of site

import type { Metadata } from "next";
import { SiteNav } from "@/components/SiteNav";
import "./blog-styles.css";
import { SiteFooter } from "@/components/layout/SiteFooter";

export const metadata: Metadata = {
  title: {
    default: "Blog",
    template: "%s | PViz Blog",
  },
  description:
    "Essays on dependency graphs, coupling, circular dependencies, and understanding large codebases.",
};

export default function BlogLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-50">

      {/* Nav — matches site-wide pattern */}
      <SiteNav />

      {/* Main content */}
      <main id="main" tabIndex={-1} className="mx-auto max-w-4xl px-6 py-12 outline-none sm:py-16">
        <article className="blog-content">
          {children}
        </article>
      </main>

      <SiteFooter className="mt-16" />
    </div>
  );
}