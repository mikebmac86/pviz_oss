// SPDX-License-Identifier: AGPL-3.0-only
// components/demos/DemosDetail.tsx renders what the generated demo data says.
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Breakable, DemoDetail, knownRevision } from "@/components/demos/DemosDetail";
import { DemosShell } from "@/components/demos/DemosShell";
import { ARCHIVE, DEMOS } from "@/lib/demos";
import type { Demo } from "@/lib/demos";

const published = DEMOS.filter((d) => d.status === "published");

describe.each(DEMOS.map((d) => [d.id, d] as const))("demo %s", (_id, demo) => {
  it("shows its name, its headline numbers and every finding", () => {
    render(<DemoDetail demo={demo} />);
    expect(screen.getByRole("heading", { level: 2, name: demo.name })).toBeInTheDocument();
    const h = demo.headline;
    expect(screen.getAllByText(h.files.toLocaleString()).length).toBeGreaterThan(0);
    expect(screen.getAllByText(h.callBreakdown.resolved.toLocaleString()).length).toBeGreaterThan(0);
    expect(screen.getAllByText(h.callBreakdown.unresolved.toLocaleString()).length).toBeGreaterThan(0);
    for (const f of demo.findings) expect(screen.getAllByText(f.title).length).toBeGreaterThan(0);
  });
});

describe.each(published.map((d) => [d.id, d] as const))("published demo %s", (_id, demo) => {
  it("links every slice and every archive for download", () => {
    const { container } = render(<DemoDetail demo={demo} />);
    const hrefs = Array.from(container.querySelectorAll("a[download]")).map((a) => a.getAttribute("href"));
    const dl = demo.downloads!;
    for (const path of [dl.fullZip.path, dl.slicesZip.path, ...dl.slices.map((s) => s.path)]) {
      expect(hrefs, path).toContain(path);
    }
  });

  it("links the source at the analysed commit", () => {
    render(<DemoDetail demo={demo} />);
    if (!demo.githubUrl) return;
    const link = screen.getByRole("link", { name: new RegExp(demo.provenance.repository.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")) });
    expect(link).toHaveAttribute("href", `${demo.githubUrl}/tree/${demo.provenance.commit}`);
  });
});

describe("text rendering", () => {
  const base = DEMOS[0];

  it("renders `backtick` spans as code and keeps the rest as text", () => {
    const demo: Demo = { ...base, insight: "The hub is `utils.ts`, imported by `app.ts` and others." };
    const { container } = render(<DemoDetail demo={demo} />);
    const codes = Array.from(container.querySelectorAll("p code")).map((c) => c.textContent);
    expect(codes).toEqual(expect.arrayContaining(["utils.ts", "app.ts"]));
    expect(container.textContent).toContain("The hub is utils.ts, imported by app.ts and others.");
  });

  it("shows `n/a` for a measure the October demo did not have", () => {
    if (!DEMOS.some((d) => d.comparison)) return;
    const withCmp = DEMOS.find((d) => d.comparison)!;
    const cols = withCmp.comparison!.columns.length;
    const demo: Demo = {
      ...withCmp,
      comparison: { columns: withCmp.comparison!.columns, rows: [["Made-up metric", "a definition", ...Array(cols).fill(null)]] },
    };
    render(<DemoDetail demo={demo} />);
    const row = screen.getByText("Made-up metric").closest("tr")!;
    expect(within(row).getAllByText("n/a").length).toBe(cols);
  });
});

describe("a language read from its syntax only", () => {
  it("is labelled syntax mode, not by its fidelity", () => {
    const demo = DEMOS.find((d) => d.provenance.languages.some((l) => l.mode === "syntax"));
    expect(demo, "a demo of a syntax-mode language").toBeDefined();
    render(<DemoDetail demo={demo!} />);
    const lang = demo!.provenance.languages.find((l) => l.mode === "syntax")!.language;
    expect(screen.getByText((text) => text.includes(`${lang} (syntax mode)`))).toBeInTheDocument();
  });
});

describe("C / C++ bound by clang without a build", () => {
  it("is labelled by how its calls were bound", () => {
    const demo = DEMOS.find((d) => d.provenance.languages.some((l) => l.mode === "clang"));
    expect(demo, "a demo of a clang-bound language").toBeDefined();
    render(<DemoDetail demo={demo!} />);
    const lang = demo!.provenance.languages.find((l) => l.mode === "clang")!.language;
    expect(screen.getByText((text) => text.includes(`${lang} (clang, no build)`))).toBeInTheDocument();
  });

  it("is what the published C and C++ demos are", () => {
    for (const id of ["jq", "leveldb"]) {
      const demo = DEMOS.find((d) => d.id === id)!;
      expect(demo.provenance.languages.filter((l) => l.mode === "clang").map((l) => l.language)).toEqual([
        id === "jq" ? "c" : "cpp",
      ]);
    }
  });
});


describe("the analyzer revision", () => {
  const base = DEMOS[0];

  it("is left out when the run did not record one", () => {
    expect(knownRevision("unknown")).toBeNull();
    expect(knownRevision("")).toBeNull();
    expect(knownRevision(undefined)).toBeNull();
    expect(knownRevision("61de67b017fb")).toBe("61de67b017fb");
    const demo: Demo = { ...base, provenance: { ...base.provenance, analyzerRevision: "unknown" } };
    const { container } = render(<DemoDetail demo={demo} />);
    expect(container.textContent).not.toMatch(/revision unknown/i);
  });

  it("is shown when it is known", () => {
    const demo: Demo = { ...base, provenance: { ...base.provenance, analyzerRevision: "61de67b017fb" } };
    render(<DemoDetail demo={demo} />);
    expect(screen.getByText(/revision 61de67b017fb/)).toBeInTheDocument();
  });
});

describe("the archived-analysis banner", () => {
  it("names the analyzer revision as separate words", () => {
    const set = ARCHIVE.find((x) => x.demos.some((d) => knownRevision(d.provenance.analyzerRevision)))!;
    const demo = set.demos.find((d) => knownRevision(d.provenance.analyzerRevision))!;
    const { container } = render(<DemoDetail demo={demo} archivedIn={{ id: set.id, label: set.label }} />);
    expect(container.textContent).toContain(`with analyzer revision ${demo.provenance.analyzerRevision}.`);
  });
});

describe("long paths in the example cards", () => {
  it("can wrap after a separator, never in the middle of a name", () => {
    const { container } = render(<Breakable text="POST /add -> examples/celery/src/task_app/views.py#add" />);
    expect(container.querySelectorAll("wbr").length).toBeGreaterThan(5);
    expect(container.textContent).toBe("POST /add -> examples/celery/src/task_app/views.py#add");
  });

  it("do not use break-all", () => {
    const demo = DEMOS.find((d) => d.examples.length > 0)!;
    const { container } = render(<DemoDetail demo={demo} />);
    expect(container.querySelector(".break-all")).toBeNull();
  });
});

describe("the page header", () => {
  it("shows a count only when the page is about several analyses", () => {
    const { rerender } = render(<DemosShell demoCount={15}><p>x</p></DemosShell>);
    expect(screen.getByText("Repositories")).toBeInTheDocument();
    rerender(<DemosShell><p>x</p></DemosShell>);
    expect(screen.queryByText("Repositories")).toBeNull();
  });
});
