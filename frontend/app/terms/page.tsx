// SPDX-License-Identifier: AGPL-3.0-only
// app/terms/page.tsx — public Terms of Service (provisional text: components/legal/TermsContent.tsx).
import { SiteNav } from "@/components/SiteNav";
import { TermsContent } from "@/components/legal/TermsContent";
import { SiteFooter } from "@/components/layout/SiteFooter";

export const metadata = {
  title: "Terms of Service",
  description: "Terms of Service for PViz",
  alternates: { canonical: "/terms" },
};

export default function PublicTermsPage() {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-50">
      <SiteNav />
      <TermsContent />
      <SiteFooter className="mt-16" />
    </div>
  );
}
