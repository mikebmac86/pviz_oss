// SPDX-License-Identifier: AGPL-3.0-only
// app/about/page.tsx — public About page (components/about/AboutContent.tsx).
import { SiteNav } from "@/components/SiteNav";
import { AboutContent } from "@/components/about/AboutContent";
import { SiteFooter } from "@/components/layout/SiteFooter";

export const metadata = {
  title: "About",
  alternates: { canonical: "/about" },
  description: "Why PViz exists and what it does: free structural analysis of GitHub, GitLab and Bitbucket repositories.",
};

export default function AboutPage() {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-50">
      <SiteNav />
      <main id="main">
        <AboutContent />
      </main>
      <SiteFooter className="mt-16" />
    </div>
  );
}
