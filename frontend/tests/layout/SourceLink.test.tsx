// SPDX-License-Identifier: AGPL-3.0-only
// The "Source code" link sits in the public footer and in the signed-in app's footer (AGPL section 13).
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FooterLinks } from "@/components/layout/Sidebar";
import { SourceLink } from "@/components/layout/SourceLink";
import { OPEN_SOURCE_REPO_URL } from "@/lib/openSource";
import { FAQS } from "@/lib/faqContent";

describe("source link", () => {
  it("points at the repository and opens safely in a new tab", () => {
    render(<SourceLink className="x" />);
    const link = screen.getByRole("link", { name: "Source code" });
    expect(link).toHaveAttribute("href", OPEN_SOURCE_REPO_URL);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
  });

  it("is in the signed-in app's footer links", () => {
    render(<FooterLinks />);
    expect(screen.getByRole("link", { name: "Source code" })).toHaveAttribute("href", OPEN_SOURCE_REPO_URL);
  });

  it("has an FAQ entry that says the software is open source and links the repository", () => {
    const item = FAQS.find((f) => f.id === "open-source");
    expect(item).toBeDefined();
    const { container } = render(<>{item!.answer}</>);
    expect(container.textContent).toContain("AGPL-3.0");
    expect(container.querySelector(`a[href="${OPEN_SOURCE_REPO_URL}"]`)).not.toBeNull();
  });
});
