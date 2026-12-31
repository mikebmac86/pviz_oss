// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/signup/page.tsx
import { Suspense } from "react";
import { SignupPageInner } from "./SignupPageInner";

export const metadata = { title: "Sign up", alternates: { canonical: "/signup" } };

export default function SignupPage() {
  return (
    <Suspense
      fallback={
        <div className="text-center text-sm text-slate-400">
          Loading signup…
        </div>
      }
    >
      <SignupPageInner />
    </Suspense>
  );
}
