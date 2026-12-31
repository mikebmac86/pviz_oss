// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/dashboard/privacy/page.tsx — Privacy Policy inside the signed-in app (same text as /privacy).
import { PrivacyContent } from "@/components/legal/PrivacyContent";

export const metadata = { title: "Privacy Policy", description: "Privacy Policy for PViz" };

export default function PrivacyPage() {
  return <PrivacyContent />;
}
