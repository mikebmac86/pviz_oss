// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/jobs/page.tsx: the user's analyses (GET /jobs?skip&limit → {total, items}), 20 per page,
// refreshed while any of them is still queued or running.
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiError } from "../helpers/api";
import type { Job } from "@/lib/api/jobs";

const api = vi.hoisted(() => ({ listJobs: vi.fn() }));
vi.mock("@/lib/api/jobs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/jobs")>()),
  listJobs: api.listJobs,
}));

import JobsPage from "@/app/(dashboard)/jobs/page";
import { OUTCOME_TEXT } from "@/lib/api/jobs";

function job(id: string, over: Partial<Job> = {}): Job {
  return {
    id,
    status: "completed",
    repo_url: `https://github.com/octo/${id}`,
    branch: null,
    created_at: "2026-11-30T10:00:00Z",
    retry_count: 0,
    artifacts_available: true,
    slices: [],
    ...over,
  };
}

beforeEach(() => {
  api.listJobs.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("loading", () => {
  it("says it is loading and asks for the first page of 20", () => {
    api.listJobs.mockReturnValue(new Promise(() => undefined));
    render(<JobsPage />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading analyses…");
    expect(api.listJobs).toHaveBeenCalledWith(0, 20);
  });

  it("invites a first analysis when there are none", async () => {
    api.listJobs.mockResolvedValue({ total: 0, items: [] });
    render(<JobsPage />);
    expect(await screen.findByText("No analyses yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /new analysis/i })).toHaveAttribute("href", "/jobs/new");
    expect(screen.queryByRole("navigation", { name: "Pagination" })).not.toBeInTheDocument();
    // the empty state says it once: no second "appear here" line above it
    expect(screen.queryByText("Your analyses appear here.")).not.toBeInTheDocument();
  });
});

describe("the list", () => {
  it("shows each analysis with its name, status, ref and size, linking to its page", async () => {
    api.listJobs.mockResolvedValue({
      total: 2,
      items: [
        job("alpha", { repo_url: "https://github.com/octo/alpha.git", branch: "main", sloc: 12345 }),
        job("beta", { status: "running" }),
      ],
    });
    render(<JobsPage />);
    const list = await screen.findByRole("list", { name: "Analyses" });
    const rows = within(list).getAllByRole("link");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveAttribute("href", "/jobs/alpha");
    expect(rows[0]).toHaveTextContent("octo/alpha");
    expect(rows[0]).not.toHaveTextContent("github.com");
    expect(rows[0]).toHaveTextContent("main");
    expect(rows[0]).toHaveTextContent(`${(12345).toLocaleString()} lines`);
    expect(rows[0]).toHaveTextContent("Completed");
    expect(rows[1]).toHaveAttribute("href", "/jobs/beta");
    expect(rows[1]).toHaveTextContent("Running");
    expect(screen.getByText("2 analyses, newest first.")).toBeInTheDocument();
  });

  it("explains failed, expired and partial results in the row", async () => {
    api.listJobs.mockResolvedValue({
      total: 5,
      items: [
        job("timeout", { status: "failed", error_code: "ANALYSIS_TIMEOUT", error_message: "internal: worker 7 killed" }),
        job("unknown", { status: "failed", error_code: "SOMETHING_NEW" }),
        job("expired", { artifacts_available: false }),
        job("partial", { error_code: "ANALYSIS_PARTIAL" }),
        job("fine", { error_code: "VALIDATION_WARNING" }),
      ],
    });
    render(<JobsPage />);
    const rows = within(await screen.findByRole("list", { name: "Analyses" })).getAllByRole("link");
    expect(rows[0]).toHaveTextContent(OUTCOME_TEXT.ANALYSIS_TIMEOUT);
    expect(rows[0]).not.toHaveTextContent("worker 7"); // the server's internal message is not shown in the list
    expect(rows[1]).toHaveTextContent("The analysis failed.");
    expect(rows[2]).toHaveTextContent("Results expired.");
    expect(rows[3]).toHaveTextContent(OUTCOME_TEXT.ANALYSIS_PARTIAL);
    expect(rows[4]).not.toHaveTextContent(OUTCOME_TEXT.VALIDATION_WARNING);
  });

  it("says '1 analysis' for one", async () => {
    api.listJobs.mockResolvedValue({ total: 1, items: [job("one")] });
    render(<JobsPage />);
    expect(await screen.findByText("1 analysis, newest first.")).toBeInTheDocument();
  });
});

describe("pages", () => {
  it("moves between pages of 20", async () => {
    api.listJobs.mockImplementation(async (skip: number) => ({ total: 45, items: [job(`at-${skip}`)] }));
    render(<JobsPage />);
    const pager = await screen.findByRole("navigation", { name: "Pagination" });
    expect(pager).toHaveTextContent("Page 1 of 3");
    expect(within(pager).getByRole("button", { name: "Previous" })).toBeDisabled();

    const user = userEvent.setup();
    await user.click(within(pager).getByRole("button", { name: "Next" }));
    await waitFor(() => expect(api.listJobs).toHaveBeenLastCalledWith(20, 20));
    expect(await screen.findByRole("link", { name: /octo\/at-20/ })).toBeInTheDocument();
    expect(pager).toHaveTextContent("Page 2 of 3");

    await user.click(within(pager).getByRole("button", { name: "Next" }));
    await waitFor(() => expect(api.listJobs).toHaveBeenLastCalledWith(40, 20));
    expect(within(pager).getByRole("button", { name: "Next" })).toBeDisabled();

    await user.click(within(pager).getByRole("button", { name: "Previous" }));
    await waitFor(() => expect(api.listJobs).toHaveBeenLastCalledWith(20, 20));
  });
});

describe("errors", () => {
  it("explains a failed load and loads again on request", async () => {
    api.listJobs
      .mockRejectedValueOnce(apiError(503, "http_503", "The service is temporarily unavailable. Please try again shortly."))
      .mockResolvedValue({ total: 1, items: [job("back")] });
    render(<JobsPage />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong");
    expect(screen.queryByText("Loading analyses…")).not.toBeInTheDocument();

    await userEvent.setup().click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("link", { name: /octo\/back/ })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("refreshing", () => {
  it("reloads every 8 seconds while an analysis is still in progress", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    api.listJobs
      .mockResolvedValueOnce({ total: 1, items: [job("live", { status: "running" })] })
      .mockResolvedValue({ total: 1, items: [job("live", { status: "completed" })] });
    render(<JobsPage />);
    await act(async () => {
      await Promise.resolve();
    });
    expect(api.listJobs).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(8000);
    });
    expect(api.listJobs).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("link", { name: /octo\/live/ })).toHaveTextContent("Completed");

    // Everything is finished now: no further requests.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(api.listJobs).toHaveBeenCalledTimes(2);
  });

  it("does not poll when every analysis has finished", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    api.listJobs.mockResolvedValue({ total: 2, items: [job("a"), job("b", { status: "failed" })] });
    render(<JobsPage />);
    await act(async () => {
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(api.listJobs).toHaveBeenCalledTimes(1);
  });
});
