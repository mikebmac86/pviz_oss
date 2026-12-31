// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/ShowcaseBlockRenderer.tsx and components/showcase/blocks/*: each block kind rendered from
// data, with and without its optional fields.
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ShowcaseBlockRenderer } from "@/components/showcase/ShowcaseBlockRenderer";
import type { ChartBlock, ShowcaseBlock } from "@/lib/showcase/types";

const one = (block: ShowcaseBlock) => render(<ShowcaseBlockRenderer blocks={[block]} />);

describe("narrative", () => {
  it("renders paragraphs with bold and inline code, as elements and not HTML", () => {
    const { container } = one({
      type: "narrative",
      title: "Story",
      caption: "Why it matters",
      markdown: "First with **bold** and `utils.py`.\n\nSecond <b>not html</b>.",
    });
    expect(screen.getByRole("heading", { level: 2, name: "Story" })).toBeInTheDocument();
    expect(screen.getByText("Why it matters")).toBeInTheDocument();
    const ps = container.querySelectorAll("section p.whitespace-pre-line");
    expect(ps).toHaveLength(2);
    expect(within(ps[0] as HTMLElement).getByText("bold").tagName).toBe("STRONG");
    expect(within(ps[0] as HTMLElement).getByText("utils.py").tagName).toBe("CODE");
    expect(ps[1].textContent).toBe("Second <b>not html</b>.");
    expect(container.querySelector("b")).toBeNull();
  });

  it("renders without a title, caption or text", () => {
    const { container } = one({ type: "narrative", markdown: "" });
    expect(container.querySelector("h2")).toBeNull();
    expect(container.querySelector("section")!.textContent).toBe("");
  });
});

describe("table", () => {
  it("renders columns and rows, with a dash for an empty cell", () => {
    one({ type: "table", title: "Metrics", columns: ["Version", "Files", "Ok"], rows: [["v1", 10, true], ["v2", null, false]] });
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("columnheader").map((c) => c.textContent)).toEqual(["Version", "Files", "Ok"]);
    const rows = within(table).getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell").map((c) => c.textContent));
    expect(rows).toEqual([["v1", "10", "true"], ["v2", "—", "false"]]);
    expect(table.closest('[role="region"]')).toHaveAttribute("tabIndex", "0");
  });

  it("renders an empty table without a title", () => {
    const { container } = one({ type: "table", columns: [], rows: [] });
    expect(container.querySelector("h2")).toBeNull();
    expect(screen.getAllByRole("row")).toHaveLength(1);
  });
});

describe("timeline", () => {
  it("renders every event in order with its version, severity and detail", () => {
    one({
      type: "timeline",
      title: "Events",
      events: [
        { label: "Split", version: "v0.1", severity: "major", detail: "The router split." },
        { label: "Quiet", severity: null },
      ],
    });
    const items = screen.getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual(["Splitv0.1majorThe router split.", "Quiet"]);
  });
});

describe("hotspots", () => {
  it("renders each path with its numbers, and a dash for a missing one", () => {
    one({ type: "hotspots", title: "Hot", items: [{ path: "a/b.py", loc: 120, fanIn: 3, fanOut: 0, note: "hub" }, { path: "c.py" }] });
    const rows = screen.getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell").map((c) => c.textContent));
    expect(rows).toEqual([["a/b.py", "120", "3", "0", "hub"], ["c.py", "—", "—", "—", ""]]);
    expect(screen.getAllByRole("columnheader").map((c) => c.textContent)).toEqual(["Path", "LOC", "Fan-in", "Fan-out", "Notes"]);
  });
});

describe("callout", () => {
  it.each([
    ["info", "ℹ"],
    ["warning", "⚠"],
    ["success", "✓"],
  ] as const)("renders a %s callout with its icon, title and text", (tone, icon) => {
    const { container } = one({ type: "callout", tone, title: "Note", text: "Read this." });
    expect(screen.getByRole("heading", { level: 2, name: "Note" })).toBeInTheDocument();
    expect(screen.getByText("Read this.")).toBeInTheDocument();
    expect(container.querySelector("[aria-hidden]")!.textContent).toBe(icon);
  });

  it("defaults to info and renders without a title", () => {
    const { container } = one({ type: "callout", text: "Only text." });
    expect(container.querySelector("[aria-hidden]")!.textContent).toBe("ℹ");
    expect(container.querySelector("h2")).toBeNull();
  });
});

describe("divider", () => {
  it("renders a separator with or without a label", () => {
    render(<ShowcaseBlockRenderer blocks={[{ type: "divider", label: "Part two" }, { type: "divider" }]} />);
    const seps = screen.getAllByRole("separator");
    expect(seps).toHaveLength(2);
    expect(seps[0]).toHaveTextContent("Part two");
    expect(seps[1].textContent).toBe("");
  });
});

describe("dispatch", () => {
  it("renders blocks in order and flags an unknown kind instead of failing", () => {
    const blocks = [
      { type: "callout", text: "first" },
      { type: "mystery" },
      { type: "narrative", markdown: "last" },
    ] as unknown as ShowcaseBlock[];
    const { container } = render(<ShowcaseBlockRenderer blocks={blocks} />);
    expect(screen.getByText("mystery").tagName).toBe("CODE");
    expect(screen.getByText(/Unsupported block type/)).toBeInTheDocument();
    const text = container.textContent!;
    expect(text.indexOf("first")).toBeLessThan(text.indexOf("mystery"));
    expect(text.indexOf("mystery")).toBeLessThan(text.indexOf("last"));
  });

  it("renders nothing for no blocks", () => {
    const { container } = render(<ShowcaseBlockRenderer blocks={[]} />);
    expect(container.textContent).toBe("");
  });
});

describe("chart", () => {
  const chart: ChartBlock = {
    type: "chart",
    title: "SCC evolution",
    caption: "All iterations",
    series: [
      { key: "c", label: "Conceptual SCC" },
      { key: "r", label: "Runtime SCC" },
    ],
    data: [
      { iter: 1, c: 30, r: 12 },
      { iter: 10, c: 25, r: 4 },
      { iter: 20, c: 10, r: 2 },
    ],
  };

  it("draws one line per series with a legend toggle each", () => {
    const { container } = one(chart);
    expect(screen.getByRole("heading", { level: 2, name: "SCC evolution" })).toBeInTheDocument();
    expect(container.querySelectorAll("path[stroke-width='2.5']")).toHaveLength(2);
    for (const name of ["Conceptual SCC", "Runtime SCC"]) expect(screen.getByRole("button", { name })).toHaveAttribute("aria-pressed", "true");
    for (const tick of ["1", "10", "20"]) expect(within(container.querySelector("svg") as unknown as HTMLElement).getAllByText(tick).length).toBeGreaterThan(0);
  });

  it("hides a series when its toggle is pressed, but never the last one", async () => {
    const { container } = one(chart);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Runtime SCC" }));
    expect(screen.getByRole("button", { name: "Runtime SCC" })).toHaveAttribute("aria-pressed", "false");
    expect(container.querySelectorAll("path[stroke-width='2.5']")).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Conceptual SCC" }));
    expect(screen.getByRole("button", { name: "Conceptual SCC" })).toHaveAttribute("aria-pressed", "true");
    await user.click(screen.getByRole("button", { name: "Runtime SCC" }));
    expect(container.querySelectorAll("path[stroke-width='2.5']")).toHaveLength(2);
  });

  it("shows the values of the iteration under the pointer", () => {
    const { container } = one(chart);
    const targets = container.querySelectorAll("rect[fill='transparent']");
    expect(targets).toHaveLength(3);
    fireEvent.mouseEnter(targets[1]);
    expect(screen.getByText("Iteration 10")).toBeInTheDocument();
    const tip = screen.getByText("Iteration 10").parentElement!;
    expect(tip).toHaveTextContent("Conceptual SCC:25");
    expect(tip).toHaveTextContent("Runtime SCC:4");
    fireEvent.mouseLeave(container.querySelector("svg")!);
    expect(screen.queryByText("Iteration 10")).not.toBeInTheDocument();
  });

  // Fixed defect: the legend and tooltip took their text from a table of Scrapy keys (SERIES_LABELS) and fell back
  // to the raw key, ignoring the `label` each series carries in metrics.json.
  it("labels a series with the label its data gives, in the legend and the tooltip", () => {
    const { container } = one({ ...chart, series: [{ key: "files", label: "Files changed" }, { key: "c", label: "Cycles" }], data: [{ iter: 1, files: 3, c: 2 }, { iter: 2, files: 5, c: 1 }] });
    expect(screen.getByRole("button", { name: "Files changed" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cycles" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Conceptual SCC" })).not.toBeInTheDocument();
    fireEvent.mouseEnter(container.querySelectorAll("rect[fill='transparent']")[1]);
    expect(screen.getByText("Iteration 2").parentElement!).toHaveTextContent("Files changed:5");
  });

  it("falls back to the Scrapy name of a key, then the key, when a series has no label", () => {
    one({ ...chart, series: [{ key: "r", label: "" }, { key: "files", label: "" }], data: [{ iter: 1, r: 3, files: 1 }] });
    expect(screen.getByRole("button", { name: "Runtime SCC" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "files" })).toBeInTheDocument();
  });
});
