// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/ShowcaseHero.tsx, ShowcaseDownloads.tsx and experiment/Downloads.tsx: what a showcase
// shows above its blocks and what it offers for download, with and without the optional fields.
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: ({ src, alt }: { src: string; alt: string }) => <img src={src} alt={alt} />,
}));

import { ExperimentDownloads } from "@/components/showcase/experiment/Downloads";
import { ShowcaseDownloads } from "@/components/showcase/ShowcaseDownloads";
import { ShowcaseHero } from "@/components/showcase/ShowcaseHero";
import type { ExperimentShowcase } from "@/lib/showcase/experiment/types";
import type { ShowcaseItem, ShowcaseMetrics } from "@/lib/showcase/types";

const base: ShowcaseItem = { slug: "2026-02-x", title: "FastAPI over time" };
const metrics: ShowcaseMetrics = {
  meta: { schemaVersion: "showcase-metrics@v1", generatedAt: "2026-02-23", pvizSchema: "pviz-llm-bundle@v1.1", bundle: { nodeCount: 1079, edgeCount: 1203 } },
};

function kpiValue(label: string): string | null {
  return screen.getByText(label).nextElementSibling!.textContent;
}

describe("the hero", () => {
  it("shows the tags, title, subtitle, summary and the item's own KPIs", () => {
    render(
      <ShowcaseHero
        item={{
          ...base,
          month: "2026-02",
          repo: { owner: "fastapi", name: "fastapi" },
          languages: ["Python"],
          themes: ["a", "b", "c", "d", "e"],
          subtitle: "Seven years",
          summary: ["one", "two", "three", "four", "five", "six"],
          hero: { kpis: [{ label: "Versions", value: "9" }] },
          assets: { heroImage: "/hero.png" },
        }}
        metrics={metrics}
      />,
    );
    for (const tag of ["February 2026", "fastapi/fastapi", "Python", "a", "d"]) expect(screen.getByText(tag)).toBeInTheDocument();
    expect(screen.queryByText("e")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "FastAPI over time" })).toBeInTheDocument();
    expect(screen.getByText("Seven years")).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(5);
    expect(kpiValue("Versions")).toBe("9");
    expect(screen.queryByText("Nodes")).not.toBeInTheDocument();
    expect(screen.getByRole("img", { name: "FastAPI over time hero" })).toHaveAttribute("src", "/hero.png");
  });

  it("falls back to the bundle's numbers from metrics.json when the item has no KPIs", () => {
    render(<ShowcaseHero item={base} metrics={metrics} />);
    expect(kpiValue("Nodes")).toBe("1079");
    expect(kpiValue("Edges")).toBe("1203");
    expect(kpiValue("PViz schema")).toBe("pviz-llm-bundle@v1.1");
    expect(kpiValue("Generated")).toBe("2026-02-23");
  });

  it("renders only the title when nothing else is known", () => {
    const { container } = render(<ShowcaseHero item={base} metrics={null} />);
    expect(container.textContent).toBe("FastAPI over time");
    expect(container.querySelector("img")).toBeNull();
  });
});

describe("the downloads", () => {
  it("offers the report, evidence files, snapshots labelled by type and the metrics payload", () => {
    const { container } = render(
      <ShowcaseDownloads
        item={{
          ...base,
          publishedAt: "2026-02-23",
          assets: {
            reportPdf: "/s/report.pdf",
            evidenceFiles: [{ label: "Evidence (zip)", description: "Everything", file: "/s/evidence.zip" }],
            snapshotFiles: [
              { version: "v0.1", file: "/s/snapshots/v0.1.json" },
              { version: "tests", file: "/s/snapshots/tests.txt" },
              { version: "appendix", file: "/s/snapshots/appendix.PDF" },
            ],
            metricsJson: "/s/metrics.json",
          },
        }}
        metrics={metrics}
      />,
    );
    const report = screen.getByRole("link", { name: /open report \(pdf\)/i });
    expect(report).toHaveAttribute("href", "/s/report.pdf");
    expect(report).toHaveAttribute("target", "_blank");
    expect(report).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByRole("link", { name: /Evidence \(zip\)/ })).toHaveAttribute("download", "evidence.zip");
    expect(screen.getByRole("link", { name: /v0\.1/ })).toHaveTextContent("PViz snapshot (.json)");
    expect(screen.getByRole("link", { name: /tests/ })).toHaveTextContent("Test log (.txt)");
    expect(screen.getByRole("link", { name: /appendix/ })).toHaveTextContent("Report (.pdf)");
    expect(screen.getByRole("link", { name: /UI metrics/ })).toHaveAttribute("download", "ui-metrics.json");
    expect(container).toHaveTextContent("Published 2026-02-23");
    expect(container).toHaveTextContent("Metrics schema showcase-metrics@v1");
  });

  it("says no downloads are published when the item has none", () => {
    const { container } = render(<ShowcaseDownloads item={base} metrics={null} />);
    expect(screen.getByText("Public downloads have not been published for this showcase.")).toBeInTheDocument();
    expect(container.querySelector("a")).toBeNull();
    expect(container).not.toHaveTextContent("Published");
  });

  it("renders an evidence file without a description", () => {
    render(<ShowcaseDownloads item={{ ...base, assets: { evidenceFiles: [{ label: "Bare", file: "/b.json" }] } }} metrics={null} />);
    expect(screen.getByRole("link", { name: "Bare" })).toHaveAttribute("href", "/b.json");
  });
});

describe("the experiment downloads", () => {
  const exp = (downloads: ExperimentShowcase["downloads"]) => ({ downloads }) as ExperimentShowcase;
  const downloads = [
    { label: "Summary", href: "/a.pdf", description: "The write-up", format: "PDF", category: "analysis" as const },
    { label: "Uncategorised", href: "/u.md", description: "No category" },
    { label: "Method", href: "/m.md", description: "How", category: "methodology" as const },
    { label: "Bundle", href: "/b.json", description: "Input", category: "bundles" as const },
  ];

  it("groups the downloads by category, analysis first, with a count each", () => {
    render(<ExperimentDownloads experiment={exp(downloads)} />);
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["Analysis2", "Methodology1", "Bundles1"]);
    expect(screen.getByRole("link", { name: /Summary/ })).toHaveAttribute("href", "/a.pdf");
    expect(screen.getByRole("link", { name: /Summary/ })).toHaveTextContent("PDF");
    expect(screen.getByRole("link", { name: /Uncategorised/ })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Method/ })).not.toBeInTheDocument();
  });

  it("shows another category when its tab is chosen", async () => {
    render(<ExperimentDownloads experiment={exp(downloads)} />);
    await userEvent.setup().click(screen.getByRole("button", { name: /Bundles/ }));
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(within(links[0]).getByText("Bundle")).toBeInTheDocument();
  });

  it("starts on the first category that has downloads", () => {
    render(<ExperimentDownloads experiment={exp(downloads.slice(2))} />);
    expect(screen.getByRole("link", { name: /Method/ })).toBeInTheDocument();
  });

  it("renders nothing without downloads", () => {
    const { container } = render(<ExperimentDownloads experiment={exp(undefined)} />);
    expect(container).toBeEmptyDOMElement();
  });
});
