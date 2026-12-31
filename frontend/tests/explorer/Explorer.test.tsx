// SPDX-License-Identifier: AGPL-3.0-only
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Explorer, SAMPLE_NAME, SAMPLE_URL } from "@/components/explorer/Explorer";
import { BundleFormatError, diffModels, filesByImporters, parseBundle } from "@/lib/explorer/model";

function bundle(over: Partial<Record<string, unknown>> = {}) {
  return {
    meta: { repo_name: "demo" },
    pviz_engine: { version: "pviz_engine@abc" },
    nodes: {
      "app/a.py": { file: "app/a.py", language: "python", sloc: 4, scc_id: "c1", scc_size: 2, facts: { hash: "h1" } },
      "app/b.py": { file: "app/b.py", language: "python", sloc: 2, scc_id: "c1", scc_size: 2, facts: { hash: "h2" } },
      "app/c.py": { file: "app/c.py", language: "python", sloc: 3, scc_id: "c3", scc_size: 1, facts: { hash: "h3" } },
    },
    edges: [
      { src: "app/a.py", dst: "app/b.py", kind: "py:import" },
      { src: "app/b.py", dst: "app/a.py", kind: "py:import" },
      { src: "app/c.py", dst: "app/a.py", kind: "py:import" },
      { src: "app/c.py", dst: "app/b.py", kind: "name_link", structural: false },
    ],
    call_graph: { edges: [{ caller_symbol: "app/c.py#main", callee_symbol: "app/a.py#run", call_site_count: 2 }] },
    ...over,
  };
}

describe("explorer model", () => {
  it("reads files, structural dependencies, calls and cycles", () => {
    const m = parseBundle(bundle());
    expect(m.files.size).toBe(3);
    expect([...(m.deps.get("app/c.py") ?? [])]).toEqual(["app/a.py"]); // the name-level link is left out
    expect([...(m.importers.get("app/a.py") ?? [])].sort()).toEqual(["app/b.py", "app/c.py"]);
    expect(m.callsIn.get("app/a.py")?.[0]).toEqual({ caller: "app/c.py#main", callee: "app/a.py#run", count: 2 });
    expect(m.cycles.get("c1")).toEqual(["app/a.py", "app/b.py"]);
    expect(filesByImporters(m)[0].file).toBe("app/a.py");
    expect(m.engine).toBe("pviz_engine@abc");
  });

  it("refuses the compressed bundle", () => {
    expect(() => parseBundle({ _format: {}, nodes: { schema: [] } })).toThrow(BundleFormatError);
  });

  it("diffs two runs", () => {
    const base = parseBundle(bundle());
    const cur = parseBundle(
      bundle({
        nodes: {
          "app/a.py": { file: "app/a.py", language: "python", scc_size: 1, facts: { hash: "h1" } },
          "app/b.py": { file: "app/b.py", language: "python", scc_size: 1, facts: { hash: "h2x" } },
          "app/d.py": { file: "app/d.py", language: "python", scc_size: 1, facts: { hash: "h4" } },
        },
        edges: [{ src: "app/a.py", dst: "app/b.py", kind: "py:import" }],
        call_graph: { edges: [] },
      }),
    );
    const d = diffModels(base, cur);
    expect(d.files.get("app/a.py")).toBe("same");
    expect(d.files.get("app/b.py")).toBe("changed");
    expect(d.files.get("app/d.py")).toBe("added");
    expect(d.files.get("app/c.py")).toBe("removed");
    expect(d.depsRemoved).toContainEqual(["app/b.py", "app/a.py"]);
    expect(d.callsRemoved).toEqual([["app/c.py#main", "app/a.py#run"]]);
    expect(d.cyclesResolved).toEqual([["app/a.py", "app/b.py"]]);
    expect(d.cyclesNew).toEqual([]);
  });
});

describe("Explorer", () => {
  it("opens a bundle chosen in the browser and shows a file's detail", async () => {
    render(<Explorer />);
    const file = new File([JSON.stringify(bundle())], "bundle.json", { type: "application/json" });
    fireEvent.change(screen.getByLabelText("Bundle (bundle.json)"), { target: { files: [file] } });
    await waitFor(() => expect(screen.getByText(/bundle.json: 3 files/)).toBeInTheDocument(), { timeout: 5000 });
    fireEvent.click(screen.getAllByRole("button", { name: /app\/a\.py/ })[0]);
    expect(screen.getByRole("heading", { name: "app/a.py" })).toBeInTheDocument();
    expect(screen.getByText(/in an import cycle of 2 files/)).toBeInTheDocument();
  });

  it("explains a file that is not a readable bundle", async () => {
    render(<Explorer />);
    const file = new File([JSON.stringify({ nodes: { schema: [] } })], "bundle.compressed.json");
    fireEvent.change(screen.getByLabelText("Bundle (bundle.json)"), { target: { files: [file] } });
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/compressed bundle/), { timeout: 5000 });
  });
});

// --- review of 2026-12-03 ---------------------------------------------------------------------------------------

describe("explorer model, real bundle shapes", () => {
  it("reads the language of JS / TS nodes, which carry `lang`", () => {
    const m = parseBundle(bundle({ nodes: { "web/a.ts": { file: "web/a.ts", lang: "ts", facts: {} }, "x.py": { file: "x.py", language: "python" } } }));
    expect(m.files.get("web/a.ts")?.language).toBe("ts");
    expect(m.files.get("x.py")?.language).toBe("python");
  });

  it("does not call a file unchanged when a bundle has no hash for it", () => {
    const noHash = { "lib/a.swift": { file: "lib/a.swift", language: "swift", facts: { size_bytes: 10 } } };
    const d = diffModels(parseBundle(bundle({ nodes: noHash, edges: [] })), parseBundle(bundle({ nodes: noHash, edges: [] })));
    expect(d.files.get("lib/a.swift")).toBe("unknown");
    expect(d.notComparable).toBe(1);
    const hashed = (h: string) => ({ "lib/a.swift": { file: "lib/a.swift", language: "swift", facts: { hash: h } } });
    expect(diffModels(parseBundle(bundle({ nodes: hashed("1"), edges: [] })), parseBundle(bundle({ nodes: hashed("2"), edges: [] }))).files.get("lib/a.swift")).toBe("changed");
    expect(diffModels(parseBundle(bundle({ nodes: hashed("1"), edges: [] })), parseBundle(bundle({ nodes: hashed("1"), edges: [] }))).notComparable).toBe(0);
  });

  it("reports a cycle that gains a file as changed, not as one resolved and one new cycle", () => {
    const node = (f: string, scc: string, size: number) => ({ file: f, language: "python", scc_id: scc, scc_size: size, facts: { hash: f } });
    const base = parseBundle(bundle({ nodes: { a: node("a", "c1", 2), b: node("b", "c1", 2), x: node("x", "c2", 2), y: node("y", "c2", 2) }, edges: [] }));
    const cur = parseBundle(
      bundle({ nodes: { a: node("a", "k", 3), b: node("b", "k", 3), c: node("c", "k", 3), p: node("p", "n", 2), q: node("q", "n", 2) }, edges: [] }),
    );
    const d = diffModels(base, cur);
    expect(d.cyclesChanged).toEqual([{ before: ["a", "b"], after: ["a", "b", "c"], joined: ["c"], left: [] }]);
    expect(d.cyclesNew).toEqual([["p", "q"]]);
    expect(d.cyclesResolved).toEqual([["x", "y"]]);
  });

  it.each([
    ["null", null],
    ["a string", "bundle"],
    ["an array", []],
    ["nodes without edges", { nodes: {} }],
    ["edges that are not a list", { nodes: {}, edges: {} }],
  ])("refuses %s", (_name, data) => {
    expect(() => parseBundle(data)).toThrow(BundleFormatError);
  });

  it.each([
    ["nodes that are not objects", { nodes: { a: 1, b: null, c: "x" }, edges: [] }],
    ["edges and calls of the wrong shape", { nodes: { a: {} }, edges: [1, null, { src: 5 }], call_graph: { edges: [null, {}, { caller_symbol: 1 }] } }],
    ["sections of the wrong type", { nodes: [], edges: [], call_graph: "x", meta: 3, pviz_engine: [] }],
  ])("opens a bundle with %s without throwing", (_name, data) => {
    const m = parseBundle(data);
    expect(m.files.size).toBeGreaterThanOrEqual(0);
    expect(diffModels(m, m).depsAdded).toEqual([]);
  });
});

describe("Explorer, comparing two runs", () => {
  const open = async (label: string, data: unknown, name: string) => {
    fireEvent.change(screen.getByLabelText(label), { target: { files: [new File([JSON.stringify(data)], name)] } });
    await waitFor(() => expect(screen.getByText((text) => text.startsWith(`${name}: `) && text.includes(" files"))).toBeInTheDocument(), {
      timeout: 8000,
    });
  };

  it("shows what changed, what cannot be compared and a difference of analyzer versions", async () => {
    render(<Explorer />);
    const baseline = bundle({
      pviz_engine: { version: "pviz_engine@old" },
      nodes: {
        "app/a.py": { file: "app/a.py", language: "python", scc_id: "c1", scc_size: 2, facts: { hash: "h1" } },
        "app/b.py": { file: "app/b.py", language: "python", scc_id: "c1", scc_size: 2, facts: { hash: "h2" } },
        "app/gone.py": { file: "app/gone.py", language: "python", facts: { hash: "h9" } },
        "ui/v.swift": { file: "ui/v.swift", language: "swift", facts: {} },
      },
    });
    const current = bundle({
      nodes: {
        "app/a.py": { file: "app/a.py", language: "python", scc_id: "c1", scc_size: 2, facts: { hash: "h1" } },
        "app/b.py": { file: "app/b.py", language: "python", scc_id: "c1", scc_size: 2, facts: { hash: "h2-new" } },
        "ui/v.swift": { file: "ui/v.swift", language: "swift", facts: { hash: "s1" } },
      },
    });
    await open("Bundle (bundle.json)", current, "bundle.json");
    fireEvent.change(screen.getByLabelText("Baseline bundle (optional, for a diff)"), { target: { files: [new File([JSON.stringify(baseline)], "old.json")] } });
    const summary = await screen.findByRole("region", { name: "Diff summary" }, { timeout: 8000 });
    expect(summary).toHaveTextContent("Files changed: 1");
    expect(summary).toHaveTextContent("Files removed: 1");
    expect(summary).toHaveTextContent(/1 files are in both bundles but one of the bundles records no content hash/);
    expect(summary).toHaveTextContent(/different analyzer versions \(pviz_engine@old and pviz_engine@abc\)/);
    // changed-only: the changed, not-comparable and removed files, under the filter
    fireEvent.click(screen.getByLabelText("Changed files only"));
    const list = screen.getByRole("list", { name: "Files" });
    expect(list).toHaveTextContent("app/b.py");
    expect(list).toHaveTextContent("not comparable");
    expect(list).toHaveTextContent("app/gone.py");
    expect(list).not.toHaveTextContent("app/a.py");
    fireEvent.change(screen.getByLabelText("Filter files"), { target: { value: "swift" } });
    expect(list).not.toHaveTextContent("app/gone.py");
    expect(list).toHaveTextContent("ui/v.swift");
  }, 20000);

  it("marks the selected file and moves focus to its detail", async () => {
    render(<Explorer />);
    await open("Bundle (bundle.json)", bundle(), "bundle.json");
    const link = screen.getAllByRole("button", { name: /app\/a\.py/ })[0];
    fireEvent.click(link);
    const heading = screen.getByRole("heading", { name: "app/a.py" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(screen.getAllByRole("button", { name: /app\/a\.py/ })[0]).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("region", { name: "File detail" })).toHaveTextContent("Depended on by");
  }, 20000);

  it("refuses a file larger than it can open, before reading it", async () => {
    render(<Explorer />);
    const big = new File(["{}"], "huge.json");
    Object.defineProperty(big, "size", { value: 500 * 1024 * 1024 });
    fireEvent.change(screen.getByLabelText("Bundle (bundle.json)"), { target: { files: [big] } });
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/huge\.json is 500 MB, more than this page can open/), { timeout: 8000 });
  }, 20000);
});


describe("the sample bundle", () => {
  const sampleText = readFileSync(resolve(__dirname, "../../public", SAMPLE_URL.replace(/^\//, "")), "utf8");
  afterEach(() => vi.unstubAllGlobals());

  it("is a real, small analysis the explorer can read", () => {
    const m = parseBundle(JSON.parse(sampleText));
    expect(m.repo).toBe("pallets/click");
    expect(m.files.size).toBe(90);
    expect(m.cycles.size).toBe(2);
    expect([...m.callsOut.values()].flat().length).toBeGreaterThan(1000);
    expect(sampleText.length).toBeLessThan(600 * 1024); // it is committed to git: keep it small
  });

  it("opens from the Try a sample button without any file", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(sampleText, { status: 200 })));
    render(<Explorer />);
    fireEvent.click(screen.getByRole("button", { name: "Try a sample" }));
    await waitFor(() => expect(screen.getByText((t) => t.includes(`${SAMPLE_NAME}: 90 files`))).toBeInTheDocument());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says so when the sample cannot be loaded", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("nope", { status: 500 })));
    render(<Explorer />);
    fireEvent.click(screen.getByRole("button", { name: "Try a sample" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The sample could not be loaded");
    expect(screen.getByRole("button", { name: "Try a sample" })).toBeEnabled();
  });
});
