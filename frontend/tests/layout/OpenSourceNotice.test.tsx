// SPDX-License-Identifier: AGPL-3.0-only
// The "PViz is now open source" notice and the footer's source link: where they point, that the notice can be
// dismissed and stays dismissed, that a browser with storage blocked still gets a working page, and that one switch
// (lib/openSource.ts) turns both off.
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SiteFooter } from "@/components/layout/SiteFooter";
import { OpenSourceNotice } from "@/components/layout/OpenSourceNotice";
import { SiteNav } from "@/components/SiteNav";
import { OPEN_SOURCE_NOTICE_ENABLED, OPEN_SOURCE_NOTICE_KEY, OPEN_SOURCE_REPO_URL } from "@/lib/openSource";

vi.mock("next/navigation", () => ({ usePathname: () => "/" }));
vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: ({ src, alt }: { src: string; alt: string }) => <img src={src} alt={alt} />,
}));

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.restoreAllMocks());

describe("the repository the notice points at", () => {
  it("is the open-source repository, and the notice is on", () => {
    expect(OPEN_SOURCE_REPO_URL).toBe("https://github.com/mikebmac86/pviz_oss");
    expect(OPEN_SOURCE_NOTICE_ENABLED).toBe(true);
  });
});

describe("the notice", () => {
  it("says PViz is open source and links to the repository in a new tab", () => {
    render(<OpenSourceNotice />);
    expect(screen.getByText(/PViz is now open source/)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /code on GitHub/i });
    expect(link).toHaveAttribute("href", OPEN_SOURCE_REPO_URL);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
  });

  it("goes away when dismissed, remembers that, and stays away on the next page", () => {
    const { unmount } = render(<OpenSourceNotice />);
    fireEvent.click(screen.getByRole("button", { name: "Dismiss this notice" }));
    expect(screen.queryByTestId("open-source-notice")).not.toBeInTheDocument();
    expect(window.localStorage.getItem(OPEN_SOURCE_NOTICE_KEY)).toBe("1");
    unmount();
    render(<OpenSourceNotice />);
    expect(screen.queryByTestId("open-source-notice")).not.toBeInTheDocument();
  });

  it("is not shown to a reader who dismissed it earlier", () => {
    window.localStorage.setItem(OPEN_SOURCE_NOTICE_KEY, "1");
    render(<OpenSourceNotice />);
    expect(screen.queryByTestId("open-source-notice")).not.toBeInTheDocument();
  });

  it("is still shown, and can still be dismissed, when the browser blocks storage", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    render(<OpenSourceNotice />);
    expect(screen.getByTestId("open-source-notice")).toBeInTheDocument();
    expect(() => fireEvent.click(screen.getByRole("button", { name: "Dismiss this notice" }))).not.toThrow();
  });

  it("is part of the public nav, ahead of the site links and after the skip link", () => {
    render(<SiteNav />);
    expect(screen.getByTestId("open-source-notice")).toBeInTheDocument();
    expect(screen.getAllByRole("link")[0]).toHaveAccessibleName("Skip to content");
  });
});

describe("the footer's source link", () => {
  it.each(["public", "compact"] as const)("is in the %s footer and points at the repository", (variant) => {
    render(<SiteFooter variant={variant} />);
    const link = screen.getByRole("link", { name: "Source code" });
    expect(link).toHaveAttribute("href", OPEN_SOURCE_REPO_URL);
    expect(link.getAttribute("rel")).toContain("noopener");
  });
});

describe("the switch in lib/openSource.ts", () => {
  it("hides the notice and the footer link when it is off", async () => {
    vi.resetModules();
    vi.doMock("@/lib/openSource", () => ({
      OPEN_SOURCE_REPO_URL: "https://example.invalid/repo",
      OPEN_SOURCE_NOTICE_ENABLED: false,
      OPEN_SOURCE_NOTICE_KEY: "k",
    }));
    const { OpenSourceNotice: Off } = await import("@/components/layout/OpenSourceNotice");
    const { SiteFooter: OffFooter } = await import("@/components/layout/SiteFooter");
    render(
      <>
        <Off />
        <OffFooter variant="public" />
      </>,
    );
    expect(screen.queryByTestId("open-source-notice")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Source code" })).not.toBeInTheDocument();
    vi.doUnmock("@/lib/openSource");
    vi.resetModules();
  });
});
