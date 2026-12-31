// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/jobs/new/page.tsx with more than one host: GitHub, GitLab.com and Bitbucket Cloud.
// Checked on the wire (fetch is stubbed, the real API client runs): GitHub keeps POST /jobs/github exactly as before,
// the other two go to POST /jobs/repo, a pasted address decides the host, the token is sent once in the body, and the
// words and links of the form follow the host. The server validates everything again; this is the form's half.
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { json, sentRequests } from "../helpers/api";
import { repoDisplayName } from "@/lib/api/jobs";
import { displayPath, providerLabel, providerOfAddress } from "@/lib/providers";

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

// Built in pieces so a secret scanner does not take a made-up token for a real one.
const GL_TOKEN = "glpat-" + "SecretGitlabToken12345";
const BB_TOKEN = "ATATT3xFfGF0" + "SecretBitbucketToken1234567890";

const usage = {
  analyses: {
    active: 0,
    concurrent_limit: 2,
    last_24h: { used: 0, limit: 5, resets_at: null },
    last_30d: { used: 0, limit: 40, resets_at: null },
  },
  slices: { active: 0, concurrent_limit: 2, last_24h: { used: 0, limit: 20, resets_at: null } },
  rejected_analyses_24h: 0,
  rejected_analyses_limit: 10,
  limits: { max_sloc: 200_000, max_files: 5_000, max_repo_bytes: 250 * 1024 * 1024 },
  language_limits: null,
  overridden: [],
  service: { submissions_enabled: true, slicing_enabled: true },
};

const created = (provider: string) =>
  json(201, {
    id: "job-1",
    status: "queued",
    repo_url: "https://example.invalid/x",
    provider,
    branch: null,
    created_at: "2026-12-16T10:00:00Z",
    retry_count: 0,
    artifacts_available: false,
    slices: [],
    dispatch: "queued",
  });

let fetchMock: ReturnType<typeof vi.fn>;

function route(url: string, init?: RequestInit): Promise<Response> {
  const path = new URL(url).pathname;
  if (path === "/usage") return Promise.resolve(json(200, usage));
  if (path === "/jobs/github" && init?.method === "POST") return Promise.resolve(created("github"));
  if (path === "/jobs/repo" && init?.method === "POST") {
    const body = JSON.parse(String(init.body));
    const host = /^https?:\/\/([^/]+)/.exec(body.repo)?.[1] ?? "";
    return Promise.resolve(created(host.includes("bitbucket") ? "bitbucket" : "gitlab"));
  }
  throw new Error(`unexpected request ${init?.method ?? "GET"} ${url}`);
}

const submissions = () => sentRequests(fetchMock).filter((r) => r.method === "POST");
const radio = (name: string) => screen.getByRole("radio", { name });
const start = () => screen.getByRole("button", { name: /start analysis|submitting/i });

beforeEach(() => {
  nav.push.mockReset();
  nav.params = new URLSearchParams();
  fetchMock = vi.fn(route);
  vi.stubGlobal("fetch", fetchMock);
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("choosing where the repository is hosted", () => {
  it("offers the three hosts, GitHub first and selected", async () => {
    render(<NewAnalysisPage />);
    expect(screen.getAllByRole("radio").map((r) => (r as HTMLInputElement).value)).toEqual(["github", "gitlab", "bitbucket"]);
    expect(radio("GitHub")).toBeChecked();
    expect(screen.getByLabelText("Repository")).toHaveAttribute("placeholder", expect.stringContaining("github.com"));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
  });

  it("changes the placeholder, the token's name, hint and link with the host", async () => {
    render(<NewAnalysisPage />);
    const user = userEvent.setup();
    await user.click(radio("GitLab"));
    expect(screen.getByLabelText("Repository")).toHaveAttribute("placeholder", expect.stringContaining("gitlab.com/group"));
    await user.click(screen.getByRole("checkbox", { name: /this is a private repository/i }));
    expect(screen.getByLabelText("GitLab access token")).toHaveAttribute("placeholder", "glpat-…");
    expect(screen.getByRole("link", { name: /access token/i })).toHaveAttribute("href", expect.stringContaining("gitlab.com"));
    expect(screen.getByText(/read_repository/)).toBeInTheDocument();
    await user.click(radio("Bitbucket"));
    expect(screen.getByLabelText("Bitbucket access token")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /api token/i })).toHaveAttribute("href", expect.stringContaining("atlassian.com"));
    expect(screen.getByText(/app passwords no longer work/i)).toBeInTheDocument();
  });

  it("follows a pasted address: its host wins over the choice made", async () => {
    render(<NewAnalysisPage />);
    const user = userEvent.setup();
    expect(radio("GitHub")).toBeChecked();
    await user.type(screen.getByLabelText("Repository"), "https://gitlab.com/group/proj");
    expect(radio("GitLab")).toBeChecked();
    await user.clear(screen.getByLabelText("Repository"));
    await user.type(screen.getByLabelText("Repository"), "https://bitbucket.org/ws/repo");
    expect(radio("Bitbucket")).toBeChecked();
    await user.click(radio("GitHub"));                      // a pasted address still decides
    expect(radio("Bitbucket")).toBeChecked();
    await user.clear(screen.getByLabelText("Repository"));
    await user.type(screen.getByLabelText("Repository"), "ws/repo");   // a bare name: the choice applies again
    expect(radio("GitHub")).toBeChecked();
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
  });
});

describe("what the form sends", () => {
  it("sends GitHub exactly as before: /jobs/github with github_token", async () => {
    render(<NewAnalysisPage />);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Repository"), "octo/hello");
    await user.click(screen.getByRole("checkbox", { name: /this is a private repository/i }));
    await user.type(screen.getByLabelText("GitHub access token"), "github_pat_11AAAAsecretvalue");
    await user.click(start());
    await waitFor(() => expect(submissions()).toHaveLength(1));
    const [req] = submissions();
    expect(new URL(req.url).pathname).toBe("/jobs/github");
    expect(req.body).toEqual({ repo: "octo/hello", github_token: "github_pat_11AAAAsecretvalue" });
  });

  it("sends a bare GitLab name to /jobs/repo with its provider and token", async () => {
    render(<NewAnalysisPage />);
    const user = userEvent.setup();
    await user.click(radio("GitLab"));
    await user.type(screen.getByLabelText("Repository"), "group/sub/proj");
    await user.type(screen.getByLabelText(/branch, tag or commit/i), "dev");
    await user.click(screen.getByRole("checkbox", { name: /this is a private repository/i }));
    await user.type(screen.getByLabelText("GitLab access token"), GL_TOKEN);
    await user.click(start());
    await waitFor(() => expect(submissions()).toHaveLength(1));
    const [req] = submissions();
    expect(new URL(req.url).pathname).toBe("/jobs/repo");
    expect(req.body).toEqual({ repo: "group/sub/proj", provider: "gitlab", branch: "dev", access_token: GL_TOKEN });
    expect(req.headers.get("Idempotency-Key")).toBeTruthy();
    expect(req.url).not.toContain(GL_TOKEN);
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/jobs/job-1?submitted=queued"));
  });

  it("leaves the provider out when the address already names its host", async () => {
    render(<NewAnalysisPage />);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Repository"), "https://bitbucket.org/ws/repo");
    await user.click(start());
    await waitFor(() => expect(submissions()).toHaveLength(1));
    const [req] = submissions();
    expect(new URL(req.url).pathname).toBe("/jobs/repo");
    expect(req.body).toEqual({ repo: "https://bitbucket.org/ws/repo" });
  });

  it("sends a Bitbucket private repository's token only in the body, once", async () => {
    render(<NewAnalysisPage />);
    const user = userEvent.setup();
    await user.click(radio("Bitbucket"));
    await user.type(screen.getByLabelText("Repository"), "ws/repo");
    await user.click(screen.getByRole("checkbox", { name: /this is a private repository/i }));
    await user.type(screen.getByLabelText("Bitbucket access token"), BB_TOKEN);
    await user.click(start());
    await waitFor(() => expect(submissions()).toHaveLength(1));
    const [req] = submissions();
    expect(req.body).toEqual({ repo: "ws/repo", provider: "bitbucket", access_token: BB_TOKEN });
    for (const other of sentRequests(fetchMock).filter((r) => r.method !== "POST")) expect(other.url + (other.rawBody ?? "")).not.toContain(BB_TOKEN);
    expect(JSON.stringify([...req.headers.entries()])).not.toContain(BB_TOKEN);
  });

  it("a pasted GitHub address goes to /jobs/github even after another host was chosen", async () => {
    render(<NewAnalysisPage />);
    const user = userEvent.setup();
    await user.click(radio("GitLab"));
    await user.type(screen.getByLabelText("Repository"), "https://github.com/octo/hello");
    await user.click(start());
    await waitFor(() => expect(submissions()).toHaveLength(1));
    expect(new URL(submissions()[0].url).pathname).toBe("/jobs/github");
    expect(submissions()[0].body).toEqual({ repo: "https://github.com/octo/hello" });
  });
});

describe("addresses and labels", () => {
  it("recognises the three hosts and nothing else", () => {
    expect(providerOfAddress("https://github.com/a/b")).toBe("github");
    expect(providerOfAddress("  https://www.github.com/a/b")).toBe("github");
    expect(providerOfAddress("https://gitlab.com/a/b/c")).toBe("gitlab");
    expect(providerOfAddress("https://bitbucket.org/a/b")).toBe("bitbucket");
    for (const no of ["a/b", "group/sub/proj", "https://gitlab.example.org/a/b", "https://gitlab.com.evil.example/a/b",
      "https://user@gitlab.com/a/b", "git@gitlab.com:a/b.git", "ftp://gitlab.com/a/b", ""]) {
      expect(providerOfAddress(no)).toBeNull();
    }
  });

  it("shows the path without the host for every provider", () => {
    expect(displayPath("https://github.com/octo/hello.git")).toBe("octo/hello");
    expect(displayPath("https://gitlab.com/group/sub/proj")).toBe("group/sub/proj");
    expect(repoDisplayName("https://bitbucket.org/ws/repo")).toBe("ws/repo");
    expect(repoDisplayName("https://github.com/octo/hello")).toBe("octo/hello");
  });

  it("names the host, GitHub when unknown", () => {
    expect(providerLabel("gitlab")).toBe("GitLab");
    expect(providerLabel("bitbucket")).toBe("Bitbucket");
    expect(providerLabel(undefined)).toBe("GitHub");
    expect(providerLabel("other")).toBe("GitHub");
  });
});
