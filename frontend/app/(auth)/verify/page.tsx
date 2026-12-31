// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/verify-email/page.tsx
import { Suspense } from "react";
import { VerifyEmailPageInner } from "./VerifyEmailPageInner";

export const metadata = { title: "Verify your email", robots: { index: false } };

export default function VerifyEmailPage() {
  return (
    <Suspense
      fallback={
        <div className="text-center text-sm text-slate-400 mt-10">
          Loading…
        </div>
      }
    >
      <VerifyEmailPageInner />
    </Suspense>
  );
}
