// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/dashboard/contact/page.tsx — feedback and contact inside the app shell
// (components/feedback/FeedbackPage.tsx; the sidebar links here as "Feedback").
import { FeedbackPage } from "@/components/feedback/FeedbackPage";

export const metadata = {
  title: "Feedback and contact",
  description: "Send feedback, bug reports and suggestions about PVizGenerator, a free project.",
};

export default function ContactPage() {
  return <FeedbackPage variant="app" />;
}
