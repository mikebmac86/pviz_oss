// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/dashboard/about/page.tsx — About inside the app shell; the same text as the public page
// (components/about/AboutContent.tsx).
import { AboutContent } from "@/components/about/AboutContent";

export const metadata = {
  title: "About PViz",
  description: "PViz: free structural analysis of GitHub, GitLab and Bitbucket repositories.",
};

export default function AboutPage() {
  return <AboutContent inApp />;
}
