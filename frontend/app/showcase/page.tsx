// SPDX-License-Identifier: AGPL-3.0-only
// app/showcase/page.tsx
//
// Entry point for /showcase.
// Redirects to the current featured showcase slug, or to /showcase/archive
// if no featured slug is defined. This URL is not indexable — it's a
// convenience redirect. Nav links should point to /showcase/archive for
// the stable landing.

import { redirect } from "next/navigation";
import { getShowcaseIndex } from "@/lib/showcase/loadIndex";

export const dynamic = "force-static";

export default async function ShowcaseEntryPage() {
  const index = await getShowcaseIndex();
  const slug = index.featuredSlug ?? index.items?.[0]?.slug;
  if (!slug) redirect("/showcase/archive");
  redirect(`/showcase/${slug}`);
}
