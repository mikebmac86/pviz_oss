// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/usage/page.tsx: the user's allowance and limits (GET /usage) as meters, the repository size
// limits (per language when enabled), paused services and adjusted limits.
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiError } from "../helpers/api";
import type { Usage } from "@/lib/api/usage";

const api = vi.hoisted(() => ({ getUsage: vi.fn() }));
vi.mock("@/lib/api/usage", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/usage")>()),
  getUsage: api.getUsage,
}));

import UsagePage from "@/app/(dashboard)/usage/page";

function usage(over: Partial<Usage> = {}): Usage {
  return {
    analyses: {
      active: 1,
      concurrent_limit: 2,
      last_24h: { used: 5, limit: 5, resets_at: "2026-12-01T18:30:00Z" },
      last_30d: { used: 12, limit: 40, resets_at: null },
    },
    slices: { active: 0, concurrent_limit: 3, last_24h: { used: 4, limit: 20, resets_at: null } },
    rejected_analyses_24h: 2,
    rejected_analyses_limit: 10,
    limits: { max_sloc: 200_000, max_files: 5_000, max_repo_bytes: 250 * 1024 * 1024 },
    language_limits: null,
    overridden: [],
    service: { submissions_enabled: true, slicing_enabled: true },
    ...over,
  };
}

function section(title: string): HTMLElement {
  return screen.getByRole("heading", { name: title }).closest("section") as HTMLElement;
}

function meter(scope: HTMLElement, label: string) {
  const bar = within(scope).getByRole("progressbar", { name: label });
  return {
    used: bar.getAttribute("aria-valuenow"),
    limit: bar.getAttribute("aria-valuemax"),
    card: bar.parentElement as HTMLElement,
  };
}

async function shown(u: Usage) {
  api.getUsage.mockResolvedValue(u);
  render(<UsagePage />);
  await screen.findByRole("heading", { name: "Analyses" });
}

beforeEach(() => {
  api.getUsage.mockReset();
});

describe("loading", () => {
  it("says it is loading", () => {
    api.getUsage.mockReturnValue(new Promise(() => undefined));
    render(<UsagePage />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading usage…");
    expect(api.getUsage).toHaveBeenCalledTimes(1);
  });

  it("explains a failed load and loads again on request", async () => {
    api.getUsage.mockRejectedValueOnce(apiError(0, "network_error", "Could not reach the server.")).mockResolvedValue(usage());
    render(<UsagePage />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not reach the server");
    expect(screen.queryByText("Loading usage…")).not.toBeInTheDocument();

    await userEvent.setup().click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Analyses" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("analyses and slices", () => {
  it("shows each window as a meter with its limit and when it frees up", async () => {
    await shown(usage());
    const analyses = section("Analyses");
    expect(meter(analyses, "Running or queued now")).toMatchObject({ used: "1", limit: "2" });
    const day = meter(analyses, "Last 24 hours");
    expect(day).toMatchObject({ used: "5", limit: "5" });
    expect(day.card).toHaveTextContent("5 of 5");
    expect(day.card).toHaveTextContent(/oldest counted use frees up at/i);
    const month = meter(analyses, "Last 30 days");
    expect(month).toMatchObject({ used: "12", limit: "40" });
    expect(month.card).not.toHaveTextContent(/frees up/i);

    const slices = section("Slices");
    expect(meter(slices, "Running or queued now")).toMatchObject({ used: "0", limit: "3" });
    expect(meter(slices, "Last 24 hours")).toMatchObject({ used: "4", limit: "20" });
  });

  it("leaves out the 30-day meter when the account has no 30-day window", async () => {
    await shown(usage({ analyses: { ...usage().analyses, last_30d: null } }));
    expect(within(section("Analyses")).queryByRole("progressbar", { name: "Last 30 days" })).not.toBeInTheDocument();
  });

  it("shows a window without a limit as unlimited", async () => {
    await shown(usage({ analyses: { ...usage().analyses, last_24h: { used: 7, limit: null, resets_at: null } } }));
    const day = meter(section("Analyses"), "Last 24 hours");
    expect(day.limit).toBeNull();
    expect(day.card).toHaveTextContent("7 of —");
  });
});

describe("repository limits", () => {
  it("shows the size limits and the refused submissions", async () => {
    await shown(usage());
    const limits = section("Repository limits");
    expect(within(limits).getByText("Lines of code").nextElementSibling).toHaveTextContent((200_000).toLocaleString());
    expect(within(limits).getByText("Source files").nextElementSibling).toHaveTextContent((5_000).toLocaleString());
    expect(within(limits).getByText("Checkout size").nextElementSibling).toHaveTextContent("250 MB");
    expect(meter(limits, "Refused submissions in the last 24 hours")).toMatchObject({ used: "2", limit: "10" });
    expect(within(limits).queryByText(/vary by programming language/i)).not.toBeInTheDocument();
  });

  it("lists the per-language limits when they apply", async () => {
    await shown(
      usage({
        language_limits: {
          enabled: true,
          by_language: { python: 300_000, java: 150_000, cobol: 1 },
          fallback_max_sloc: 100_000,
          predominant_share_pct: 60,
          material_share_pct: 20,
        },
      }),
    );
    const limits = section("Repository limits");
    expect(within(limits).getByText("Lines of code").nextElementSibling).toHaveTextContent(
      `${(1).toLocaleString()}–${(300_000).toLocaleString()} by language`,
    );
    expect(within(limits).getByText(/vary by programming language/i)).toHaveTextContent(/at least 60 %/);
    expect(within(limits).getByText("Python").nextElementSibling).toHaveTextContent(`${(300_000).toLocaleString()} lines`);
    expect(within(limits).getByText("Java").nextElementSibling).toHaveTextContent(`${(150_000).toLocaleString()} lines`);
    // Only languages the analyzer knows are listed.
    expect(within(limits).queryByText(/cobol/i)).not.toBeInTheDocument();
  });
});

describe("service state and adjustments", () => {
  it("says nothing about pauses while both services run", async () => {
    await shown(usage());
    expect(screen.queryByText(/temporarily paused/i)).not.toBeInTheDocument();
  });

  it.each([
    [false, true, ["New analyses are temporarily paused."], ["Slicing is temporarily paused."]],
    [true, false, ["Slicing is temporarily paused."], ["New analyses are temporarily paused."]],
    [false, false, ["New analyses are temporarily paused.", "Slicing is temporarily paused."], []],
  ] as [boolean, boolean, string[], string[]][])("says which service is paused (analyses on: %s, slicing on: %s)", async (submissions, slicing, shownTexts, hidden) => {
    await shown(usage({ service: { submissions_enabled: submissions, slicing_enabled: slicing } }));
    const notice = screen.getByRole("status");
    for (const t of shownTexts) expect(notice).toHaveTextContent(t);
    for (const t of hidden) expect(notice).not.toHaveTextContent(t);
  });

  it("mentions limits adjusted for this account", async () => {
    await shown(usage({ overridden: ["max_sloc", "analyses_per_day"] }));
    expect(screen.getByText(/some of your limits were adjusted for your account/i)).toHaveTextContent("(max_sloc, analyses_per_day)");
  });
});
