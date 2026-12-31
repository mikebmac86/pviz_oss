// SPDX-License-Identifier: AGPL-3.0-only
// app/privacy/page.tsx — public Privacy Policy (provisional text: components/legal/PrivacyContent.tsx).
import { SiteNav } from "@/components/SiteNav";
import { PrivacyContent } from "@/components/legal/PrivacyContent";
import { SiteFooter } from "@/components/layout/SiteFooter";

export const metadata = {
  title: "Privacy Policy",
  description: "Privacy Policy for PViz",
  alternates: { canonical: "/privacy" },
};

export default function PublicPrivacyPage() {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-50">
      <SiteNav />
      <PrivacyContent />
      <SiteFooter className="mt-16" />
    </div>
  );
}
