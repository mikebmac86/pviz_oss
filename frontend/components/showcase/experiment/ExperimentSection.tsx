// SPDX-License-Identifier: AGPL-3.0-only
import type { ReactNode } from "react";

type Props = {
  eyebrow?: string;
  title: string;
  children: ReactNode;
  id?: string;
};

export function ExperimentSection({ eyebrow, title, children, id }: Props) {
  return (
    <section id={id} className="border-t border-slate-700/60 py-12 first:border-t-0 first:pt-0">
      {eyebrow ? (
        <p className="text-xs font-semibold uppercase tracking-[0.18em] text-emerald-300">
          {eyebrow}
        </p>
      ) : null}
      <h2 className="mt-2 text-2xl font-bold tracking-tight text-slate-50 sm:text-3xl">
        {title}
      </h2>
      <div className="mt-6">{children}</div>
    </section>
  );
}
