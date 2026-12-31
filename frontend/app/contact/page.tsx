// SPDX-License-Identifier: AGPL-3.0-only
// app/contact/page.tsx — public feedback and contact page (components/feedback/FeedbackPage.tsx).
import { SiteNav } from "@/components/SiteNav";
import { FeedbackPage } from "@/components/feedback/FeedbackPage";
import { SiteFooter } from "@/components/layout/SiteFooter";

export const metadata = {
  title: "Feedback and contact",
  alternates: { canonical: "/contact" },
  description: "Send feedback, bug reports and suggestions about PVizGenerator, a free project.",
};

export default function PublicContactPage() {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-50">
      <SiteNav />
      <main id="main">
        <FeedbackPage variant="public" />
      </main>
      <SiteFooter className="mt-8" />
    </div>
  );
}
