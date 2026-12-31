// SPDX-License-Identifier: AGPL-3.0-only
// components/legal/LegalDoc.tsx — layout for the terms and privacy texts.
import type { ReactNode } from "react";

export function LegalDoc({ title, intro, children }: { title: string; intro: ReactNode; children: ReactNode }) {
  return (
    <article className="mx-auto max-w-3xl px-4 py-10 sm:px-6 sm:py-14">
      <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">{title}</h1>
      <div className="mt-4 text-slate-300">{intro}</div>
      <div className="mt-10 space-y-10 text-slate-300 [&_h2]:mb-3 [&_h2]:text-xl [&_h2]:font-semibold [&_h2]:text-slate-50 [&_li]:mt-1.5 [&_p]:leading-relaxed [&_ul]:list-disc [&_ul]:space-y-1 [&_ul]:pl-6">
        {children}
      </div>
    </article>
  );
}
