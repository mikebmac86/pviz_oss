// SPDX-License-Identifier: AGPL-3.0-only
// app/showcase/[slug]/error.tsx (the error boundary's message and retry) and loading.tsx (the skeleton).
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import ShowcaseErrorPage from "@/app/showcase/[slug]/error";
import ShowcaseLoading from "@/app/showcase/[slug]/loading";

describe("the showcase error page", () => {
  it("shows the error's message", () => {
    render(<ShowcaseErrorPage error={new Error("metrics.json is missing")} reset={vi.fn()} />);
    expect(screen.getByRole("heading", { level: 1, name: "Something went wrong" })).toBeInTheDocument();
    expect(screen.getByText("metrics.json is missing")).toBeInTheDocument();
  });

  it("falls back to a generic message when the error has none", () => {
    render(<ShowcaseErrorPage error={new Error("")} reset={vi.fn()} />);
    expect(screen.getByText("Unable to load this showcase.")).toBeInTheDocument();
  });

  it("retries with reset() and links back to the archive", async () => {
    const reset = vi.fn();
    render(<ShowcaseErrorPage error={Object.assign(new Error("boom"), { digest: "d1" })} reset={reset} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Try again" }));
    expect(reset).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("link", { name: "Back to archive" })).toHaveAttribute("href", "/showcase/archive");
  });
});

describe("the showcase loading skeleton", () => {
  it("shows placeholders and no text", () => {
    const { container } = render(<ShowcaseLoading />);
    expect(container.querySelector("main")).not.toBeNull();
    expect(container.querySelectorAll(".animate-pulse").length).toBeGreaterThan(10);
    expect(container.textContent).toBe("");
  });
});
