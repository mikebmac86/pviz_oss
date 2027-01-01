// SPDX-License-Identifier: AGPL-3.0-only
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PrototypeCard } from "@/components/sliceviewer/PrototypeCard";

const href = (name: RegExp) => screen.getByRole("link", { name }).getAttribute("href");

describe("the prototype card", () => {
  it("on the public page says it is a prototype, that loading your own slice is built and needs sign-in, and where to go", () => {
    render(<PrototypeCard variant="public" />);
    expect(screen.getByLabelText("About this prototype")).toHaveTextContent(/prototype/i);
    expect(screen.getByText("Prototype")).toBeInTheDocument();
    const text = screen.getByLabelText("About this prototype").textContent ?? "";
    expect(text).toMatch(/loading your own slice is built/i);
    expect(text).toMatch(/signed in/i);
    expect(text).toMatch(/watching for demand/i);
    expect(href(/open the signed-in viewer/i)).toBe("/slices/viewer");
    expect(href(/tell us/i)).toBe("/contact");
  });

  it("on the signed-in page says where a slice comes from, and that nothing is uploaded", () => {
    render(<PrototypeCard variant="signedIn" />);
    const text = screen.getByLabelText("About this prototype").textContent ?? "";
    expect(text).toMatch(/early prototype/i);
    expect(text).toMatch(/nothing is uploaded/i);
    expect(href(/slicer/i)).toBe("/slices");
  });

  it("takes extra classes from the page that places it", () => {
    render(<PrototypeCard variant="public" className="mt-6" />);
    expect(screen.getByLabelText("About this prototype")).toHaveClass("mt-6");
  });
});
