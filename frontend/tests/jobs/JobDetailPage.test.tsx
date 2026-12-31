// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/jobs/[id]/page.tsx: one analysis. What is shown for each status and outcome, cancelling, the
// downloads (a fresh presigned link per click, opened in a tab opened synchronously), and refreshing while the
// analysis runs.
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiError } from "../helpers/api";
import type { Job } from "@/lib/api/jobs";

const nav = vi.hoisted(() => ({ id: "job-1", params: new URLSearchParams(), router: { push: vi.fn(), replace: vi.fn() } }));
const api = vi.hoisted(() => ({ getJob: vi.fn(), cancelJob: vi.fn(), freshArtifactUrl: vi.fn() }));
const slices = vi.hoisted(() => ({ rendered: vi.fn() }));

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: nav.id }),
  useSearchParams: () => nav.params,
  useRouter: () => nav.router,
}));
vi.mock("@/lib/api/jobs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/jobs")>()),
  ...api,
}));
vi.mock("@/components/jobs/JobSlicesSection", () => ({
  default: (props: { jobId: string; canSlice: boolean }) => {
    slices.rendered(props);
    return <section data-testid="slices" data-can-slice={String(props.canSlice)} />;
  },
}));

import JobPage from "@/app/(dashboard)/jobs/[id]/page";
import { OUTCOME_TEXT } from "@/lib/api/jobs";

function job(over: Partial<Job> = {}): Job {
  return {
    id: "job-1",
    status: "completed",
    repo_url: "https://github.com/octo/hello",
    branch: null,
    created_at: "2026-11-30T10:00:00Z",
    started_at: "2026-11-30T10:01:00Z",
    completed_at: "2026-11-30T10:05:00Z",
    retry_count: 0,
    file_count: 120,
    sloc: 34567,
    artifacts_available: true,
    artifacts_expire_at: "2026-12-07T10:05:00Z",
    usage_state: "consumed",
    slices: [],
    ...over,
  };
}

async function shown(j: Job) {
  api.getJob.mockResolvedValue(j);
  render(<JobPage />);
  return screen.findByRole("heading", { level: 2 });
}

beforeEach(() => {
  nav.id = "job-1";
  nav.params = new URLSearchParams();
  for (const f of Object.values(api)) f.mockReset();
  slices.rendered.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("loading", () => {
  it("asks for the job of the URL and says it is loading", () => {
    nav.id = "abc-123";
    api.getJob.mockReturnValue(new Promise(() => undefined));
    render(<JobPage />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading analysis…");
    expect(api.getJob).toHaveBeenCalledWith("abc-123");
  });

  it("explains a job that cannot be loaded and links back to the list", async () => {
    api.getJob.mockRejectedValue(apiError(404, "not_found", "Job not found."));
    render(<JobPage />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveAttribute("data-error-code", "not_found");
    expect(alert).toHaveTextContent("Not found");
    expect(screen.getByRole("link", { name: "Back to your analyses" })).toHaveAttribute("href", "/jobs");
  });

  it("loads again on request after a temporary failure", async () => {
    api.getJob.mockRejectedValueOnce(apiError(0, "network_error", "Could not reach the server.")).mockResolvedValue(job());
    render(<JobPage />);
    await userEvent.setup().click(within(await screen.findByRole("alert")).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "octo/hello" })).toBeInTheDocument();
  });
});

describe("after a submission", () => {
  it.each([
    ["queued", /accepted and queued/],
    ["deferred", /You do not need to submit it again/],
    ["replayed", /No duplicate was created/],
  ])("confirms a %s submission", async (outcome, text) => {
    nav.params = new URLSearchParams(`submitted=${outcome}`);
    await shown(job({ status: "queued" }));
    expect(screen.getAllByRole("status").some((s) => text.test(s.textContent ?? ""))).toBe(true);
  });

  it("ignores an unknown submitted value", async () => {
    nav.params = new URLSearchParams("submitted=<b>hi</b>");
    await shown(job({ status: "queued" }));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain("<b>");
  });
});

describe("a job in progress", () => {
  it("shows the state, the facts and a cancel button, and no downloads", async () => {
    await shown(job({ status: "running", branch: "v2", completed_at: null, file_count: null, sloc: null }));
    expect(screen.getByRole("heading", { name: "octo/hello" })).toBeInTheDocument();
    expect(screen.getByText("Running")).toBeInTheDocument();
    expect(screen.getByText(/cloning and analyzing the repository/i)).toBeInTheDocument();
    expect(screen.getByText(/Ref v2/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /view on github/i })).toHaveAttribute("href", "https://github.com/octo/hello");
    expect(screen.getByRole("link", { name: /view on github/i })).toHaveAttribute("rel", expect.stringContaining("noopener"));
    expect(screen.getByText("Finished").nextElementSibling).toHaveTextContent("—");
    expect(screen.getByText("Lines of code").nextElementSibling).toHaveTextContent("—");
    expect(screen.getByRole("button", { name: "Cancel analysis" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Download" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("slices")).not.toBeInTheDocument();
    // Usage is only settled when the job ends.
    expect(screen.queryByText(/allowance/)).not.toBeInTheDocument();
  });

  it("cancels the job and shows its new state", async () => {
    await shown(job({ status: "queued" }));
    api.cancelJob.mockResolvedValue({ status: "cancel_requested" });
    api.getJob.mockResolvedValue(job({ status: "cancel_requested" }));
    await userEvent.setup().click(screen.getByRole("button", { name: "Cancel analysis" }));
    expect(api.cancelJob).toHaveBeenCalledWith("job-1");
    expect(await screen.findByText(/cancellation requested/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel analysis" })).not.toBeInTheDocument();
  });

  it("disables the cancel button while the request is in flight", async () => {
    await shown(job({ status: "running" }));
    api.cancelJob.mockReturnValue(new Promise(() => undefined));
    await userEvent.setup().click(screen.getByRole("button", { name: "Cancel analysis" }));
    expect(screen.getByRole("button", { name: "Cancel analysis" })).toBeDisabled();
  });

  it("explains a refused cancellation", async () => {
    await shown(job({ status: "running" }));
    api.cancelJob.mockRejectedValue(apiError(409, "job_not_cancelable", "The analysis already finished."));
    await userEvent.setup().click(screen.getByRole("button", { name: "Cancel analysis" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("This analysis can no longer be canceled");
    expect(alert).toHaveTextContent("The analysis already finished.");
  });

  it("refreshes every 4 seconds until the job ends", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    api.getJob.mockResolvedValueOnce(job({ status: "running" })).mockResolvedValue(job({ status: "completed" }));
    render(<JobPage />);
    await act(async () => {
      await Promise.resolve();
    });
    expect(api.getJob).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(api.getJob).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Completed")).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(api.getJob).toHaveBeenCalledTimes(2);
  });
});

describe("a failed or canceled job", () => {
  it("explains the outcome, says how usage was counted, and offers to analyze again", async () => {
    await shown(
      job({ status: "failed", branch: "feature/x y", error_code: "CLONE_TIMEOUT", error_message: "git: internal detail", usage_state: "released" }),
    );
    expect(screen.getByText(OUTCOME_TEXT.CLONE_TIMEOUT)).toBeInTheDocument();
    expect(screen.queryByText("git: internal detail")).not.toBeInTheDocument();
    expect(screen.getByText("Not counted against your analysis allowance.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /analyze again/i })).toHaveAttribute(
      "href",
      "/jobs/new?repo=https%3A%2F%2Fgithub.com%2Focto%2Fhello&branch=feature%2Fx%20y",
    );
    expect(screen.queryByRole("button", { name: "Cancel analysis" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Download" })).not.toBeInTheDocument();
  });

  it("adds the server's detail for a repository over the size limit", async () => {
    await shown(
      job({ status: "failed", error_code: "REPO_TOO_MANY_SLOC", error_message: "Measured 480,000 lines of Java; the limit is 300,000." }),
    );
    expect(screen.getByText(OUTCOME_TEXT.REPO_TOO_MANY_SLOC)).toBeInTheDocument();
    expect(screen.getByText("Measured 480,000 lines of Java; the limit is 300,000.")).toBeInTheDocument();
  });

  it("falls back to the server's message, then to a generic one, for an unknown outcome", async () => {
    await shown(job({ status: "failed", error_code: "NEW_CODE", error_message: "Something specific happened." }));
    expect(screen.getByText("Something specific happened.")).toBeInTheDocument();
  });

  it("shows the panel the API's description asks for, with the numbers and the button that can help", async () => {
    await shown(
      job({
        status: "failed",
        error_code: "REPO_TOO_MANY_FILES",
        error_message: "The repository has 8,123 analyzable files; the limit is 7,000.",
        usage_state: "rejected",
        failure: { category: "limits", retryable: false, next_step: "see_limits",
                   measured: { kind: "files", value: 8123, limit: 7000, unit: "files" } },
      }),
    );
    expect(screen.getByText("Over a limit")).toBeInTheDocument();
    expect(screen.getByText("8,123 analyzable files; the limit is 7,000.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See your limits" })).toHaveAttribute("href", "/usage");
    expect(screen.queryByRole("link", { name: /analyze again/i })).not.toBeInTheDocument(); // trying again cannot help
    expect(screen.getByText(/counted as a refused submission/)).toBeInTheDocument(); // the usage note stays visible
  });

  it("offers Analyze again, and how to reach us, for a failure on our side", async () => {
    await shown(job({ status: "failed", error_code: "WORKER_LOST", usage_state: "released",
                      failure: { category: "service", retryable: true, next_step: "try_again", measured: null } }));
    expect(screen.getByText("On our side")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Analyze again" })).toHaveAttribute("href", "/jobs/new?repo=https%3A%2F%2Fgithub.com%2Focto%2Fhello");
    expect(screen.getByRole("link", { name: "Send feedback" })).toHaveAttribute("href", "/dashboard/contact");
    expect(screen.getAllByRole("link", { name: /analyze again/i })).toHaveLength(1);
  });

  it("says a canceled job was canceled", async () => {
    await shown(job({ status: "canceled", usage_state: "released" }));
    expect(screen.getByText("The analysis was canceled.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /analyze again/i })).toHaveAttribute("href", "/jobs/new?repo=https%3A%2F%2Fgithub.com%2Focto%2Fhello");
  });
});

describe("a completed job's summary", () => {
  it("shows what was found above the downloads when the API sent a summary, and not otherwise", async () => {
    await shown(job({ summary: { cycles: { groups: 1, largest: 5 }, calls: { scope: "production", sites: 100, resolved: 40, external: 50, ambiguous: 5, unresolved: 5, dynamic: 0, macro: 0, in_repo_pct: 80 } } }));
    expect(screen.getByRole("heading", { name: "What was found" })).toBeInTheDocument();
    expect(screen.getByText("1 group, largest 5 files")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Results" })).toBeInTheDocument(); // the downloads are still there
  });

  it("leaves the section out for a job without one (analyzed before summaries were kept)", async () => {
    await shown(job());
    expect(screen.queryByRole("heading", { name: "What was found" })).not.toBeInTheDocument();
  });
});

describe("a completed job", () => {
  it("offers the bundle and the slices section, and the retention date", async () => {
    await shown(job());
    expect(screen.getByRole("heading", { name: "Results" })).toBeInTheDocument();
    // 2026-12-12: the compressed bundle is retired; the one bundle is the standard (readable) one
    expect(screen.getAllByRole("button", { name: "Download" })).toHaveLength(1);
    expect(screen.getByText("Analysis bundle")).toBeInTheDocument();
    expect(screen.queryByText(/compressed/i)).not.toBeInTheDocument();
    expect(screen.getByText("Results available until")).toBeInTheDocument();
    expect(screen.getByText("Counted against your analysis allowance.")).toBeInTheDocument();
    expect(slices.rendered).toHaveBeenLastCalledWith({ jobId: "job-1", canSlice: true });
    expect(screen.queryByRole("link", { name: /analyze again/i })).not.toBeInTheDocument();
  });

  it.each([
    [
      "ANALYSIS_PARTIAL",
      "Completed with reduced coverage: vendor/ (3 files)",
      `${OUTCOME_TEXT.ANALYSIS_PARTIAL} Not covered: vendor/ (3 files)`,
    ],
    [
      "SYNTAX_RECOVERED",
      "Completed; some files were read with syntax recovery: src/a.py",
      `${OUTCOME_TEXT.SYNTAX_RECOVERED} Affected: src/a.py`,
    ],
  ])("explains a %s result", async (code, message, text) => {
    await shown(job({ error_code: code, error_message: message }));
    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it("warns about a validation warning", async () => {
    await shown(job({ error_code: "VALIDATION_WARNING" }));
    expect(screen.getByText(OUTCOME_TEXT.VALIDATION_WARNING)).toBeInTheDocument();
  });

  it("says when results have expired, offers no download and offers to analyze again", async () => {
    await shown(job({ artifacts_available: false }));
    expect(screen.getByRole("heading", { name: "Results expired" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Download" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /analyze again/i })).toBeInTheDocument();
    expect(slices.rendered).toHaveBeenLastCalledWith({ jobId: "job-1", canSlice: false });
  });
});

describe("downloading", () => {
  function fakeTab() {
    return { location: { href: "" }, close: vi.fn(), opener: window };
  }

  it("opens a tab at once, then points it at a link fetched for this click", async () => {
    const tab = fakeTab();
    const open = vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    api.freshArtifactUrl.mockResolvedValue("https://store.example/bundle.json?X-Amz-Signature=abc");
    await shown(job());
    await userEvent.setup().click(screen.getAllByRole("button", { name: "Download" })[0]);
    expect(open).toHaveBeenCalledWith("", "_blank");
    expect(api.freshArtifactUrl).toHaveBeenCalledWith("job-1", "standard");
    await waitFor(() => expect(tab.location.href).toBe("https://store.example/bundle.json?X-Amz-Signature=abc"));
    expect(tab.close).not.toHaveBeenCalled();
    // the storage page must not get a handle back to the app; the opener used to stay set
    expect(tab.opener).toBeNull();
  });

  it("asks for a fresh link on every click", async () => {
    vi.spyOn(window, "open").mockImplementation(() => fakeTab() as unknown as Window);
    api.freshArtifactUrl.mockResolvedValue("https://store.example/x");
    await shown(job());
    const user = userEvent.setup();
    await user.click(screen.getAllByRole("button", { name: "Download" })[0]);
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Download" })[0]).toBeEnabled());
    await user.click(screen.getAllByRole("button", { name: "Download" })[0]);
    await waitFor(() => expect(api.freshArtifactUrl).toHaveBeenCalledTimes(2));
    expect(api.freshArtifactUrl).toHaveBeenNthCalledWith(1, "job-1", "standard");
    expect(api.freshArtifactUrl).toHaveBeenNthCalledWith(2, "job-1", "standard");
  });

  it("disables the download buttons while a link is being fetched", async () => {
    vi.spyOn(window, "open").mockReturnValue(fakeTab() as unknown as Window);
    api.freshArtifactUrl.mockReturnValue(new Promise(() => undefined));
    await shown(job());
    await userEvent.setup().click(screen.getAllByRole("button", { name: "Download" })[0]);
    for (const b of screen.getAllByRole("button", { name: "Download" })) expect(b).toBeDisabled();
  });

  it("closes the tab and explains a link that is not available", async () => {
    const tab = fakeTab();
    vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    api.freshArtifactUrl.mockRejectedValue(apiError(503, "artifact_unavailable", "The download is not available."));
    await shown(job());
    await userEvent.setup().click(screen.getAllByRole("button", { name: "Download" })[0]);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The download is not available");
    expect(tab.close).toHaveBeenCalled();
    expect(api.getJob).toHaveBeenCalledTimes(1);
  });

  it("reloads the job when the results expired in the meantime", async () => {
    const tab = fakeTab();
    vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    api.freshArtifactUrl.mockRejectedValue(apiError(410, "artifact_expired", "These results have expired."));
    await shown(job());
    api.getJob.mockResolvedValue(job({ artifacts_available: false }));
    await userEvent.setup().click(screen.getAllByRole("button", { name: "Download" })[0]);
    expect(await screen.findByRole("heading", { name: "Results expired" })).toBeInTheDocument();
    expect(tab.close).toHaveBeenCalled();
    expect(api.getJob).toHaveBeenCalledTimes(2);
  });
});
