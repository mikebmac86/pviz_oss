// SPDX-License-Identifier: AGPL-3.0-only
// What was found, on a completed job's page: size, import cycles and where the calls went, from the job's `summary`.
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ResultSummary } from "@/components/jobs/ResultSummary";
import type { Job, JobSummary } from "@/lib/api/jobs";
import { cyclesText, resolutionSlide } from "@/lib/jobSummary";

const CALLS: NonNullable<JobSummary["calls"]> = {
  scope: "production", sites: 1427, resolved: 350, external: 668, ambiguous: 225, unresolved: 150, dynamic: 34, macro: 0, in_repo_pct: 48,
};

function done(summary: JobSummary | null | undefined, over: Partial<Job> = {}): Job {
  return {
    id: "job-1", status: "completed", repo_url: "https://github.com/octo/hello", branch: null, created_at: "2026-12-15T10:00:00Z",
    retry_count: 0, artifacts_available: true, file_count: 83, sloc: 10496, summary, slices: [], ...over,
  };
}

describe("cyclesText", () => {
  it("says none, one group, or several with the size of the largest", () => {
    expect(cyclesText(null)).toBeNull();
    expect(cyclesText({ groups: 0, largest: 0 })).toBe("None");
    expect(cyclesText({ groups: 1, largest: 7 })).toBe("1 group, largest 7 files");
    expect(cyclesText({ groups: 2, largest: 1200 })).toBe("2 groups, largest 1,200 files");
  });
});

describe("resolutionSlide", () => {
  it("is the demo pages' call-resolution drawing, with the percentage of the calls that could reach the repository", () => {
    const s = resolutionSlide(done({ calls: CALLS }))!;
    expect(s.kind).toBe("resolution");
    expect(s.data.inRepoPct).toBe(48);
    expect(s.data.total).toBe(1427);
    expect(s.data.parts.map((p) => [p.id, p.count])).toEqual([["resolved", 350], ["external", 668], ["ambiguous", 225], ["unresolved", 150], ["dynamic", 34]]);
    expect(s.caption).toContain("Of 1,427 call sites in production code, 725 could reach the repository's own code");
  });

  it("says all code when the summary is not production-only, and is nothing without a percentage", () => {
    expect(resolutionSlide(done({ calls: { ...CALLS, scope: "combined" } }))!.caption).toContain("in all code");
    expect(resolutionSlide(done({ calls: { ...CALLS, in_repo_pct: null } }))).toBeNull();
    expect(resolutionSlide(done({ cycles: { groups: 0, largest: 0 } }))).toBeNull();
    expect(resolutionSlide(done(null))).toBeNull();
  });
});

describe("ResultSummary", () => {
  it("shows the cycles and the drawing, and leaves size to the page header", () => {
    render(<ResultSummary job={done({ cycles: { groups: 2, largest: 20 }, calls: CALLS })} />);
    expect(screen.getByRole("heading", { name: "What was found" })).toBeInTheDocument();
    expect(screen.queryByText("10,496")).not.toBeInTheDocument();
    expect(screen.getByText("2 groups, largest 20 files")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /48% of calls into the repository's own code were resolved/ })).toBeInTheDocument();
  });

  it("says when no call could be traced into the repository", () => {
    render(<ResultSummary job={done({ cycles: { groups: 0, largest: 0 }, calls: { ...CALLS, in_repo_pct: null } })} />);
    expect(screen.getByText("None")).toBeInTheDocument();
    expect(screen.getByText(/No call in this analysis could be traced/)).toBeInTheDocument();
  });

  it("is nothing for a job without a summary, or one that did not complete", () => {
    expect(render(<ResultSummary job={done(undefined)} />).container).toBeEmptyDOMElement();
    expect(render(<ResultSummary job={done({ calls: CALLS }, { status: "failed" })} />).container).toBeEmptyDOMElement();
    expect(render(<ResultSummary job={done({})} />).container).toBeEmptyDOMElement();
  });
});
