// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/reset_password/page.tsx
import { Suspense } from "react";
import { ResetPasswordPageInner } from "./ResetPasswordPageInner";

export const metadata = { title: "Choose a new password", robots: { index: false } };

export default function ResetPasswordPage() {
  return (
    <Suspense
      fallback={
        <div className="max-w-md mx-auto mt-10 text-center text-sm text-slate-400">
          Loading reset form…
        </div>
      }
    >
      <ResetPasswordPageInner />
    </Suspense>
  );
}