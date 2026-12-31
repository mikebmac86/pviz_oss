// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/signup/verify-pending/page.tsx
import { Suspense } from "react";
import { VerifyPendingPageInner } from "./VerifyPendingPageInner";

export const metadata = { title: "Check your email", robots: { index: false } };

export default function VerifyPendingPage() {
  return (
    <Suspense
      fallback={
        <div className="text-center text-sm text-slate-400 mt-10">
          Loading…
        </div>
      }
    >
      <VerifyPendingPageInner />
    </Suspense>
  );
}
