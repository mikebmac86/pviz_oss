// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/login/page.tsx
import { Suspense } from "react";
import { LoginPageInner } from "./LoginPageInner";

export const metadata = { title: "Log in", alternates: { canonical: "/login" } };

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <div className="text-center text-sm text-slate-400">
          Loading login…
        </div>
      }
    >
      <LoginPageInner />
    </Suspense>
  );
}
