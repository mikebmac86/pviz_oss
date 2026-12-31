// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/AddendumBanner.tsx: links a historical showcase and the addenda that re-examine it.
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AddendumBanner } from "@/components/showcase/AddendumBanner";
import type { ShowcaseIndex, ShowcaseItem } from "@/lib/showcase/types";

const original: ShowcaseItem = { slug: "2026-02-orig", title: "The original" };
const second: ShowcaseItem = { slug: "2026-03-second", title: "The second" };
const addendum: ShowcaseItem = {
  slug: "2026-10-add",
  title: "The addendum",
  kind: "addendum",
  addendumOf: original.slug,
  alsoAddendumOf: [second.slug],
  refreshedAt: "2026-11-03",
};
const other: ShowcaseItem = { slug: "2026-04-other", title: "Untouched" };
const index: ShowcaseIndex = { items: [original, second, addendum, other] };

describe("on an addendum", () => {
  it("names itself an addendum with its refresh date and links every showcase it re-examines", () => {
    render(<AddendumBanner item={addendum} index={index} />);
    expect(screen.getByText("Addendum · refreshed 2026-11-03 with the current analyzer")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "The original" })).toHaveAttribute("href", "/showcase/2026-02-orig");
    expect(screen.getByRole("link", { name: "The second" })).toHaveAttribute("href", "/showcase/2026-03-second");
    expect(screen.getByText(/The original page and its evidence are unchanged/)).toBeInTheDocument();
  });

  it("marks a preview addendum instead of giving a refresh date", () => {
    render(<AddendumBanner item={{ ...addendum, preview: true }} index={index} />);
    expect(screen.getByText(/reference analyzer preview, not yet enabled in the hosted product/)).toBeInTheDocument();
    expect(screen.queryByText(/refreshed/)).not.toBeInTheDocument();
  });

  it("skips an original the index does not contain", () => {
    render(<AddendumBanner item={{ ...addendum, alsoAddendumOf: ["gone"] }} index={index} />);
    expect(screen.getAllByRole("link")).toHaveLength(1);
  });
});

describe("on an original", () => {
  it("says it is historical and links its addendum", () => {
    render(<AddendumBanner item={original} index={index} />);
    expect(screen.getByText("Historical showcase")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "The addendum" })).toHaveAttribute("href", "/showcase/2026-10-add");
  });

  it("also links from a showcase named in alsoAddendumOf", () => {
    render(<AddendumBanner item={second} index={index} />);
    expect(screen.getByRole("link", { name: "The addendum" })).toBeInTheDocument();
  });

  it("is not shown when no addendum re-examines the showcase", () => {
    const { container } = render(<AddendumBanner item={other} index={index} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("is not shown for an index without items", () => {
    const { container } = render(<AddendumBanner item={other} index={{} as ShowcaseIndex} />);
    expect(container).toBeEmptyDOMElement();
  });
});
