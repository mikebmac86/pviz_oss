// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/dashboard/terms/page.tsx — Terms of Service inside the signed-in app (same text as /terms).
import { TermsContent } from "@/components/legal/TermsContent";

export const metadata = { title: "Terms of Service", description: "Terms of Service for PViz" };

export default function TermsPage() {
  return <TermsContent />;
}
