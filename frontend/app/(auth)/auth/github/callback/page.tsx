// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/auth/github/callback/page.tsx — GitHub sign-in return URL.
import { Suspense } from "react";
import { OAuthCallback } from "@/components/auth/OAuthCallback";

export default function GitHubCallbackPage() {
  return (
    <Suspense fallback={null}>
      <OAuthCallback provider="github" label="GitHub" />
    </Suspense>
  );
}
