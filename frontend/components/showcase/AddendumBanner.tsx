// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/AddendumBanner.tsx
//
// Links a historical showcase and the addenda that re-examine it, in both directions.

import Link from "next/link";
import type { ShowcaseIndex, ShowcaseItem } from "@/lib/showcase/types";

function addendaOf(index: ShowcaseIndex, slug: string): ShowcaseItem[] {
  return (index.items ?? []).filter(
    (x) => x.kind === "addendum" && (x.addendumOf === slug || (x.alsoAddendumOf ?? []).includes(slug)),
  );
}

export function AddendumBanner({ item, index }: { item: ShowcaseItem; index: ShowcaseIndex }) {
  if (item.kind === "addendum") {
    const originals = [item.addendumOf, ...(item.alsoAddendumOf ?? [])]
      .map((s) => (index.items ?? []).find((x) => x.slug === s))
      .filter((x): x is ShowcaseItem => Boolean(x));
    return (
      <div className="mb-6 rounded-2xl border border-amber-500/30 bg-amber-500/10 p-5 text-sm text-amber-100">
        <p className="font-medium">
          Addendum
          {item.preview ? " · reference analyzer preview, not yet enabled in the hosted product" : ""}
          {!item.preview && item.refreshedAt ? ` · refreshed ${item.refreshedAt} with the current analyzer` : ""}
        </p>
        <p className="mt-1 text-amber-100/80">
          This page re-examines{" "}
          {originals.map((o, i) => (
            <span key={o.slug}>
              {i > 0 ? " and " : ""}
              <Link href={`/showcase/${o.slug}`} className="underline hover:text-amber-50">
                {o.title}
              </Link>
            </span>
          ))}
          . The original page and its evidence are unchanged.
        </p>
      </div>
    );
  }

  const addenda = addendaOf(index, item.slug);
  if (!addenda.length) return null;
  return (
    <div className="mb-6 rounded-2xl border border-sky-500/30 bg-sky-500/10 p-5 text-sm text-sky-100">
      <p className="font-medium">Historical showcase</p>
      <p className="mt-1 text-sky-100/80">
        Published with the analyzer of its time; the results below are preserved as published. A later re-examination
        is available:{" "}
        {addenda.map((a, i) => (
          <span key={a.slug}>
            {i > 0 ? ", " : ""}
            <Link href={`/showcase/${a.slug}`} className="underline hover:text-sky-50">
              {a.title}
            </Link>
          </span>
        ))}
        .
      </p>
    </div>
  );
}
