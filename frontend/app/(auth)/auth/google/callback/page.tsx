// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/auth/google/callback/page.tsx — Google sign-in return URL.
import { Suspense } from "react";
import { OAuthCallback } from "@/components/auth/OAuthCallback";

export default function GoogleCallbackPage() {
  return (
    <Suspense fallback={null}>
      <OAuthCallback provider="google" label="Google" />
    </Suspense>
  );
}
