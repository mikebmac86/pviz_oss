// SPDX-License-Identifier: AGPL-3.0-only
// What a failed analysis shows: whose side it is, the numbers against the limit, what to do, and a main button that can
// actually help (lib/jobFailure.ts, components/jobs/FailurePanel.tsx). The meaning comes from the API's `failure`.
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FailurePanel } from "@/components/jobs/FailurePanel";
import { type FailureCategory, type Job, type JobFailure, type NextStep, OUTCOME_TEXT } from "@/lib/api/jobs";
import { KICKER, failureView, measuredText } from "@/lib/jobFailure";

function failed(code: string, failure: JobFailure | null | undefined, over: Partial<Job> = {}): Job {
  return {
    id: "job-9",
    status: "failed",
    repo_url: "https://github.com/octo/hello",
    branch: null,
    created_at: "2026-12-15T10:00:00Z",
    retry_count: 0,
    artifacts_available: false,
    error_code: code,
    error_message: "server text",
    failure,
    slices: [],
    ...over,
  };
}

const f = (category: FailureCategory, next_step: NextStep, retryable: boolean, measured?: JobFailure["measured"]): JobFailure => ({
  category,
  retryable,
  next_step,
  measured: measured ?? null,
});

describe("the numbers", () => {
  it("says lines of code with the language mix and which limit applied", () => {
    const text = measuredText({ kind: "sloc", value: 592310, limit: 480000, unit: "lines", rule: "mixed",
      language_mix: { "typescript/javascript": 61, python: 24, go: 2, ruby: 13 } });
    expect(text).toBe("592,310 lines of code in scope (JavaScript / TypeScript 61 %, Python 24 %, Ruby 13 %). The limit for this language mix is 480,000.");
  });

  it("says plainly 'the limit is' when one limit applies to every language", () => {
    expect(measuredText({ kind: "sloc", value: 200000, limit: 150000, unit: "lines", rule: "universal" })).toBe(
      "200,000 lines of code in scope. The limit is 150,000.",
    );
  });

  it("says files, and the size of a checkout in megabytes", () => {
    expect(measuredText({ kind: "files", value: 8123, limit: 7000, unit: "files" })).toBe("8,123 analyzable files; the limit is 7,000.");
    expect(measuredText({ kind: "bytes", value: 412 * 1024 * 1024, limit: 250 * 1024 * 1024, unit: "bytes" })).toBe(
      "The checkout is 412 MB; the limit is 250 MB.",
    );
    expect(measuredText({ kind: "bytes", value: 3.5 * 1024 * 1024, limit: 1024 * 1024, unit: "bytes" })).toContain("3.5 MB");
  });
});

describe("failureView", () => {
  it("is nothing unless the API described the failure of a failed job", () => {
    expect(failureView(failed("CLONE_FAILED", null))).toBeNull(); // an older API
    expect(failureView(failed("CLONE_FAILED", undefined))).toBeNull();
    expect(failureView(failed("CLONE_FAILED", f("service", "try_again", true), { status: "completed" }))).toBeNull();
  });

  it("names whose side it is, in the API's words for the code", () => {
    const v = failureView(failed("REPO_TOO_MANY_SLOC", f("limits", "see_limits", false)))!;
    expect(v.kicker).toBe(KICKER.limits);
    expect(v.headline).toBe(OUTCOME_TEXT.REPO_TOO_MANY_SLOC);
    expect(failureView(failed("NEW_CODE", f("service", "send_feedback", false)))!.headline).toBe("server text"); // unknown code
  });

  it("a size failure shows the numbers and a bar capped at the limit", () => {
    const v = failureView(failed("REPO_TOO_MANY_FILES", f("limits", "see_limits", false, { kind: "files", value: 14000, limit: 7000, unit: "files" })))!;
    expect(v.numbers).toBe("14,000 analyzable files; the limit is 7,000.");
    expect(v.meter).toEqual({ value: 14000, limit: 7000, pct: 100 });
    const near = failureView(failed("REPO_TOO_MANY_FILES", f("limits", "see_limits", false, { kind: "files", value: 7001, limit: 7000, unit: "files" })))!;
    expect(near.meter!.pct).toBe(100);
  });

  it.each<[NextStep, boolean, string, string | null, string | null]>([
    // next_step, retryable, primary label, secondary label, primary href
    ["check_address", false, "Edit and resubmit", null, "/jobs/new?repo=https%3A%2F%2Fgithub.com%2Focto%2Fhello"],
    ["add_token", false, "Edit and resubmit", null, "/jobs/new?repo=https%3A%2F%2Fgithub.com%2Focto%2Fhello"],
    ["see_limits", false, "See your limits", null, "/usage"],
    ["reduce_scope", false, "Analyze a different repository", "See your limits", "/jobs/new"],
    ["try_again", true, "Analyze again", "Send feedback", "/jobs/new?repo=https%3A%2F%2Fgithub.com%2Focto%2Fhello"],
    ["try_later", true, "Analyze again", null, "/jobs/new?repo=https%3A%2F%2Fgithub.com%2Focto%2Fhello"],
    ["send_feedback", false, "Send feedback", null, "/dashboard/contact"],
    ["send_feedback", true, "Send feedback", "Analyze again", "/dashboard/contact"],
  ])("%s (retryable %s) offers %s", (step, retryable, primary, secondary, href) => {
    const v = failureView(failed("X", f("service", step, retryable)))!;
    expect(v.primary).toEqual({ href, label: primary });
    expect(v.secondary?.label ?? null).toBe(secondary);
  });

  it("never offers 'Analyze again' for a failure that trying again cannot fix", () => {
    for (const step of ["check_address", "add_token", "see_limits", "reduce_scope", "send_feedback"] as const) {
      const v = failureView(failed("X", f("repository", step, false)))!;
      expect([v.primary?.label, v.secondary?.label]).not.toContain("Analyze again");
    }
  });

  it("keeps the branch when it sends the user back to resubmit", () => {
    const v = failureView(failed("CLONE_FAILED", f("service", "try_again", true), { branch: "feature/x y" }))!;
    expect(v.primary!.href).toBe("/jobs/new?repo=https%3A%2F%2Fgithub.com%2Focto%2Fhello&branch=feature%2Fx%20y");
  });

  it("quotes the analysis id when it asks for feedback", () => {
    expect(failureView(failed("ANALYZER_ERROR", f("repository", "send_feedback", false)))!.guidance).toContain("job-9");
  });
});

describe("FailurePanel", () => {
  it("shows the kicker, the headline, the numbers, the guidance, the usage note and the buttons", () => {
    const job = failed("REPO_TOO_MANY_SLOC", f("limits", "see_limits", false, { kind: "sloc", value: 600000, limit: 480000, unit: "lines", rule: "mixed", language_mix: { python: 100 } }));
    render(<FailurePanel job={job} note="Not counted against your analysis allowance." />);
    expect(screen.getByText("Over a limit")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: OUTCOME_TEXT.REPO_TOO_MANY_SLOC })).toBeInTheDocument();
    expect(screen.getByText(/600,000 lines of code in scope \(Python 100 %\)/)).toBeInTheDocument();
    expect(screen.getByText(/Your limits show what size fits/)).toBeInTheDocument();
    expect(screen.getByText("Not counted against your analysis allowance.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See your limits" })).toHaveAttribute("href", "/usage");
    expect(screen.queryByRole("link", { name: /analyze again/i })).toBeNull();
  });

  it("renders nothing for a job the API did not describe", () => {
    const { container } = render(<FailurePanel job={failed("CLONE_FAILED", null)} />);
    expect(container).toBeEmptyDOMElement();
  });
});
