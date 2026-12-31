// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/jobs/new/page.tsx: submitting a repository (POST /jobs/github with an Idempotency-Key).
// Checked on the wire (fetch is stubbed, the real API client runs): the body the API receives, the key kept for a
// retry of the same submission and renewed after a definitive answer, the private-repository token sent only in
// that body, and where the page goes for each dispatch outcome.
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { json, sentRequests } from "../helpers/api";
import type { Usage } from "@/lib/api/usage";

// One router object for every render, as in Next (pages list it as an effect dependency).
const nav = vi.hoisted(() => {
  const replace = vi.fn();
  const push = vi.fn();
  return { replace, push, router: { replace, push }, params: new URLSearchParams() };
});

vi.mock("next/navigation", () => ({
  useRouter: () => nav.router,
  useSearchParams: () => nav.params,
}));

import NewAnalysisPage from "@/app/(dashboard)/jobs/new/page";

const GITHUB_TOKEN = "github_pat_11AAAAsecretvalue";

function usage(over: Partial<Usage> = {}): Usage {
  return {
    analyses: {
      active: 1,
      concurrent_limit: 2,
      last_24h: { used: 3, limit: 5, resets_at: null },
      last_30d: { used: 10, limit: 40, resets_at: null },
    },
    slices: { active: 0, concurrent_limit: 2, last_24h: { used: 0, limit: 20, resets_at: null } },
    rejected_analyses_24h: 0,
    rejected_analyses_limit: 10,
    limits: { max_sloc: 200_000, max_files: 5_000, max_repo_bytes: 250 * 1024 * 1024 },
    language_limits: null,
    overridden: [],
    service: { submissions_enabled: true, slicing_enabled: true },
    ...over,
  };
}

function job(over: Record<string, unknown> = {}) {
  return {
    id: "job-1",
    status: "queued",
    repo_url: "https://github.com/octo/hello",
    branch: null,
    created_at: "2026-11-30T10:00:00Z",
    retry_count: 0,
    artifacts_available: false,
    slices: [],
    dispatch: "queued",
    ...over,
  };
}

let fetchMock: ReturnType<typeof vi.fn>;
/** Answers for POST /jobs/github, in order; GET /usage always answers with `currentUsage`. */
let submitAnswers: (() => Promise<Response>)[];
let currentUsage: () => Promise<Response>;

function route(url: string, init?: RequestInit): Promise<Response> {
  const path = new URL(url).pathname;
  if (path === "/usage") return currentUsage();
  if (path === "/jobs/github" && init?.method === "POST") {
    const next = submitAnswers.shift();
    if (!next) throw new Error("unexpected submission");
    return next();
  }
  throw new Error(`unexpected request ${init?.method ?? "GET"} ${url}`);
}

const submissions = () => sentRequests(fetchMock).filter((r) => r.url.endsWith("/jobs/github"));
const usageCalls = () => sentRequests(fetchMock).filter((r) => r.url.endsWith("/usage"));

async function typeRepo(repo: string, branch?: string) {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Repository"), repo);
  if (branch) await user.type(screen.getByLabelText(/branch, tag or commit/i), branch);
  return user;
}

const startButton = () => screen.getByRole("button", { name: /start analysis|submitting/i });

beforeEach(() => {
  nav.push.mockReset();
  nav.params = new URLSearchParams();
  submitAnswers = [];
  currentUsage = async () => json(200, usage());
  fetchMock = vi.fn(route);
  vi.stubGlobal("fetch", fetchMock);
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("the form", () => {
  it("is prefilled from ?repo and ?branch (the job page's 'Analyze again' link)", async () => {
    nav.params = new URLSearchParams({ repo: "https://github.com/octo/hello", branch: "v1.2" });
    render(<NewAnalysisPage />);
    expect(screen.getByLabelText("Repository")).toHaveValue("https://github.com/octo/hello");
    expect(screen.getByLabelText(/branch, tag or commit/i)).toHaveValue("v1.2");
    await waitFor(() => expect(usageCalls()).toHaveLength(1));
  });

  it("cannot be submitted without a repository", async () => {
    render(<NewAnalysisPage />);
    expect(startButton()).toBeDisabled();
    const user = await typeRepo("   ");
    expect(startButton()).toBeDisabled();
    await user.type(screen.getByLabelText("Repository"), "{Enter}");
    expect(submissions()).toHaveLength(0);
  });

  it("asks for a token only for a private repository, and needs one before it can be submitted", async () => {
    render(<NewAnalysisPage />);
    expect(screen.queryByLabelText("GitHub access token")).not.toBeInTheDocument();
    const user = await typeRepo("octo/secret");
    await user.click(screen.getByRole("checkbox", { name: /this is a private repository/i }));
    const tokenField = screen.getByLabelText("GitHub access token");
    expect(tokenField).toHaveAttribute("type", "password");
    expect(tokenField).toHaveAttribute("autocomplete", "off");
    expect(startButton()).toBeDisabled();
    await user.type(tokenField, GITHUB_TOKEN);
    expect(startButton()).toBeEnabled();
  });

  it("forgets the token when the private box is unticked", async () => {
    render(<NewAnalysisPage />);
    const user = await typeRepo("octo/secret");
    const box = screen.getByRole("checkbox", { name: /this is a private repository/i });
    await user.click(box);
    await user.type(screen.getByLabelText("GitHub access token"), GITHUB_TOKEN);
    await user.click(box);
    await user.click(box);
    expect(screen.getByLabelText("GitHub access token")).toHaveValue("");
  });
});

describe("the limits panel", () => {
  it("shows placeholders while loading, then the user's limits", async () => {
    let answer!: (r: Response) => void;
    currentUsage = () => new Promise((resolve) => (answer = resolve));
    render(<NewAnalysisPage />);
    expect(screen.getAllByText("Loading")).toHaveLength(6);

    answer(json(200, usage()));
    // The labels are there from the start (no layout shift); wait for the values.
    await waitFor(() => expect(screen.queryByText("Loading")).not.toBeInTheDocument());
    const term = screen.getByText("Analyses you can start now");
    // min(5 - 3 per day, 40 - 10 per month, 2 - 1 at a time) = 1
    expect(term.nextElementSibling).toHaveTextContent("1");
    expect(screen.getByText("Analyses in the last 24 hours").nextElementSibling).toHaveTextContent("3 of 5");
    expect(screen.getByText("Largest repository: lines of code").nextElementSibling).toHaveTextContent((200_000).toLocaleString());
    expect(screen.getByText("Largest repository: source files").nextElementSibling).toHaveTextContent((5_000).toLocaleString());
    expect(screen.getByText("Largest repository: checkout size").nextElementSibling).toHaveTextContent("250 MB");
    expect(screen.getByText("Analyses at the same time").nextElementSibling).toHaveTextContent("2");
    expect(screen.queryByText("Loading")).not.toBeInTheDocument();
  });

  it("says when the limits could not be loaded, and still allows a submission", async () => {
    currentUsage = async () => json(503, { detail: "down", error: "rate_limit_unavailable" });
    render(<NewAnalysisPage />);
    expect(await screen.findByText(/your limits could not be loaded/i)).toBeInTheDocument();
    await typeRepo("octo/hello");
    expect(startButton()).toBeEnabled();
  });

  it("explains that new analyses are paused and blocks the submission", async () => {
    currentUsage = async () => json(200, usage({ service: { submissions_enabled: false, slicing_enabled: true } }));
    nav.params = new URLSearchParams({ repo: "octo/hello" });
    render(<NewAnalysisPage />);
    expect(await screen.findByText(/new analyses are paused at the moment/i)).toBeInTheDocument();
    expect(startButton()).toBeDisabled();
  });
});

describe("submitting", () => {
  it("sends the repository and branch with an idempotency key, and opens the queued job", async () => {
    submitAnswers.push(async () => json(201, job()));
    render(<NewAnalysisPage />);
    const user = await typeRepo("  octo/hello  ", " main ");
    await user.click(startButton());

    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/jobs/job-1?submitted=queued"));
    const [req] = submissions();
    expect(req.method).toBe("POST");
    expect(req.body).toEqual({ repo: "octo/hello", branch: "main" });
    expect(req.headers.get("Idempotency-Key")).toBeTruthy();
    expect(req.headers.get("Content-Type")).toBe("application/json");
  });

  it("leaves the branch out when none is given (the API uses the default branch)", async () => {
    submitAnswers.push(async () => json(201, job()));
    render(<NewAnalysisPage />);
    const user = await typeRepo("octo/hello");
    await user.click(startButton());
    await waitFor(() => expect(nav.push).toHaveBeenCalled());
    expect(submissions()[0].body).toEqual({ repo: "octo/hello" });
  });

  it.each([
    ["a deferred dispatch", 201, { dispatch: "deferred" }, {}, "deferred"],
    ["a 200 replay", 200, { dispatch: "queued" }, {}, "replayed"],
    ["a replay header", 201, { dispatch: "queued" }, { "Idempotent-Replayed": "true" }, "replayed"],
  ] as const)("tells the job page about %s", async (_, status, over, headers, outcome) => {
    submitAnswers.push(async () => json(status, job(over), headers));
    render(<NewAnalysisPage />);
    const user = await typeRepo("octo/hello");
    await user.click(startButton());
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith(`/jobs/job-1?submitted=${outcome}`));
  });

  it("sends one request for a double click and keeps the button disabled while it navigates", async () => {
    let answer!: (r: Response) => void;
    submitAnswers.push(() => new Promise((resolve) => (answer = resolve)));
    render(<NewAnalysisPage />);
    const user = await typeRepo("octo/hello");
    await user.dblClick(startButton());
    expect(startButton()).toBeDisabled();
    expect(startButton()).toHaveTextContent("Submitting");
    answer(json(201, job()));
    await waitFor(() => expect(nav.push).toHaveBeenCalledTimes(1));
    expect(submissions()).toHaveLength(1);
    expect(startButton()).toBeDisabled();
  });
});

describe("a private repository's token", () => {
  it("is sent only in the request body: not in the URL, the key, the next address, storage, the page or the console", async () => {
    submitAnswers.push(async () => json(201, job({ repo_url: "https://github.com/octo/secret" })));
    const logs = (["log", "info", "warn", "error", "debug"] as const).map((m) => vi.spyOn(console, m));
    render(<NewAnalysisPage />);
    const user = await typeRepo("octo/secret");
    await user.click(screen.getByRole("checkbox", { name: /this is a private repository/i }));
    await user.type(screen.getByLabelText("GitHub access token"), `  ${GITHUB_TOKEN} `);
    await user.click(startButton());
    await waitFor(() => expect(nav.push).toHaveBeenCalled());

    const [req] = submissions();
    expect(req.body).toEqual({ repo: "octo/secret", github_token: GITHUB_TOKEN });
    for (const r of sentRequests(fetchMock)) expect(r.url).not.toContain(GITHUB_TOKEN);
    expect(req.headers.get("Idempotency-Key")).not.toContain(GITHUB_TOKEN);
    expect(nav.push.mock.calls[0][0]).not.toContain(GITHUB_TOKEN);
    expect(JSON.stringify({ ...window.localStorage, ...window.sessionStorage })).not.toContain(GITHUB_TOKEN);
    for (const spy of logs) expect(JSON.stringify(spy.mock.calls)).not.toContain(GITHUB_TOKEN);
    // Cleared from the form after a successful submission.
    expect(screen.getByLabelText("GitHub access token")).toHaveValue("");
    expect(document.body.innerHTML).not.toContain(GITHUB_TOKEN);
  });

  it("is kept for a retry after a network failure, and still sent only in the body", async () => {
    submitAnswers.push(
      async () => {
        throw new TypeError("Failed to fetch");
      },
      async () => json(201, job()),
    );
    render(<NewAnalysisPage />);
    const user = await typeRepo("octo/secret");
    await user.click(screen.getByRole("checkbox", { name: /this is a private repository/i }));
    await user.type(screen.getByLabelText("GitHub access token"), GITHUB_TOKEN);
    await user.click(startButton());
    await user.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(nav.push).toHaveBeenCalled());
    const [first, second] = submissions();
    expect(second.body).toEqual(first.body);
    expect(second.headers.get("Idempotency-Key")).toBe(first.headers.get("Idempotency-Key"));
    expect(second.url).not.toContain(GITHUB_TOKEN);
  });
});

describe("refusals and failures", () => {
  it("offers a retry after a network failure that resends the same submission with the same key", async () => {
    submitAnswers.push(
      async () => {
        throw new TypeError("Failed to fetch");
      },
      async () => json(201, job()),
    );
    render(<NewAnalysisPage />);
    const user = await typeRepo("octo/hello");
    await user.click(startButton());

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveAttribute("data-error-code", "network_error");
    expect(alert).toHaveTextContent("Could not reach the server");
    expect(screen.getByText(/trying again resends the same submission/i)).toBeInTheDocument();
    expect(nav.push).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/jobs/job-1?submitted=queued"));
    const [first, second] = submissions();
    expect(second.headers.get("Idempotency-Key")).toBe(first.headers.get("Idempotency-Key"));
  });

  it("keeps the key for a retry after a 5xx answer too", async () => {
    submitAnswers.push(
      async () => json(503, { detail: "Service unavailable", error: "capacity_exhausted" }),
      async () => json(201, job()),
    );
    render(<NewAnalysisPage />);
    const user = await typeRepo("octo/hello");
    await user.click(startButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("The service is at capacity");
    await user.click(startButton());
    await waitFor(() => expect(nav.push).toHaveBeenCalled());
    const [first, second] = submissions();
    expect(second.headers.get("Idempotency-Key")).toBe(first.headers.get("Idempotency-Key"));
  });

  it("explains a refused repository, and treats the next submission as a new one (new key)", async () => {
    submitAnswers.push(
      async () => json(422, { detail: "Only github.com repositories are supported.", error: "invalid_repository" }),
      async () => json(201, job()),
    );
    render(<NewAnalysisPage />);
    const user = await typeRepo("gitlab.com/octo/hello");
    await user.click(startButton());

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("That repository address is not supported");
    expect(alert).toHaveTextContent("Only github.com repositories are supported.");
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
    expect(screen.queryByText(/trying again resends the same submission/i)).not.toBeInTheDocument();
    expect(startButton()).toBeEnabled();

    await user.click(startButton());
    await waitFor(() => expect(nav.push).toHaveBeenCalled());
    const [first, second] = submissions();
    expect(second.headers.get("Idempotency-Key")).not.toBe(first.headers.get("Idempotency-Key"));
  });

  it("uses a new key when the input changes after a retryable failure", async () => {
    submitAnswers.push(
      async () => {
        throw new TypeError("Failed to fetch");
      },
      async () => json(201, job()),
    );
    render(<NewAnalysisPage />);
    const user = await typeRepo("octo/hello");
    await user.click(startButton());
    await screen.findByRole("alert");
    await user.type(screen.getByLabelText(/branch, tag or commit/i), "dev");
    await user.click(startButton());
    await waitFor(() => expect(nav.push).toHaveBeenCalled());
    const [first, second] = submissions();
    expect(second.body).toEqual({ repo: "octo/hello", branch: "dev" });
    expect(second.headers.get("Idempotency-Key")).not.toBe(first.headers.get("Idempotency-Key"));
  });

  it.each([
    ["quota_exhausted", 429, "Usage limit reached"],
    ["concurrency_limit", 429, "You already have an analysis in progress"],
  ])("explains %s, says when to try again, and refreshes the limits", async (code, status, title) => {
    const resetsAt = "2026-12-01T18:30:00Z";
    submitAnswers.push(async () => json(status, { detail: "Limit reached.", error: code, resets_at: resetsAt }));
    render(<NewAnalysisPage />);
    await waitFor(() => expect(usageCalls()).toHaveLength(1));
    const user = await typeRepo("octo/hello");
    await user.click(startButton());

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(title);
    expect(alert).toHaveTextContent(/you can submit again after/i);
    await waitFor(() => expect(usageCalls()).toHaveLength(2));
    expect(nav.push).not.toHaveBeenCalled();
  });

  it("links to the usage page when the allowance is used up", async () => {
    submitAnswers.push(async () => json(429, { detail: "Daily limit reached.", error: "quota_exhausted" }));
    render(<NewAnalysisPage />);
    const user = await typeRepo("octo/hello");
    await user.click(startButton());
    expect(await screen.findByRole("link", { name: "See your usage and limits" })).toHaveAttribute("href", "/usage");
  });
});
