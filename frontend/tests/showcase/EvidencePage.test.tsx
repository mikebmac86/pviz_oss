// SPDX-License-Identifier: AGPL-3.0-only
// app/showcase/[slug]/evidence/page.tsx and the EvidenceExplorer it renders: every task packet of an experiment
// showcase, filtered through URL search params, from the real experiment.json and evidence-manifest.json files.
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { EvidenceManifest } from "@/lib/showcase/experiment/loadEvidenceManifest";
import type { ExperimentShowcase } from "@/lib/showcase/experiment/types";
import type { ShowcaseIndex } from "@/lib/showcase/types";

const nav = vi.hoisted(() => ({
  notFound: vi.fn(() => {
    throw new Error("NEXT_NOT_FOUND");
  }),
  replace: vi.fn(),
  params: new URLSearchParams(),
  pathname: "/showcase/x/evidence",
}));

vi.mock("@/lib/showcase/loadIndex", async () => ({
  getShowcaseIndex: async () => (await import("./publicData")).readIndex(),
}));
vi.mock("@/lib/showcase/experiment/loadExperiment", async () => ({
  loadExperimentShowcase: async (slug: string) => (await import("./publicData")).readExperiment(slug),
}));
vi.mock("@/lib/showcase/experiment/loadEvidenceManifest", async () => ({
  loadEvidenceManifest: async (slug: string) => (await import("./publicData")).readManifest(slug),
}));
vi.mock("next/navigation", () => ({
  notFound: nav.notFound,
  usePathname: () => nav.pathname,
  useRouter: () => ({ push: vi.fn(), replace: nav.replace }),
  useSearchParams: () => nav.params,
}));
vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: ({ src, alt }: { src: string; alt: string }) => <img src={src} alt={alt} />,
}));

import EvidencePage, { generateStaticParams } from "@/app/showcase/[slug]/evidence/page";
import { mapEvidenceTasks } from "@/lib/showcase/experiment/mapEvidenceTasks";

const PUBLIC = resolve(process.cwd(), "public");
const readJson = <T,>(p: string): T => JSON.parse(readFileSync(resolve(PUBLIC, p), "utf8")) as T;
const INDEX = readJson<ShowcaseIndex>("showcases/index.json");
const experiments = INDEX.items.filter((i) => i.renderMode === "experiment");
const params = (slug: string) => ({ params: Promise.resolve({ slug }) });

function load(slug: string) {
  const exp = readJson<ExperimentShowcase>(`showcases/${slug}/experiment.json`);
  const manifest = readJson<EvidenceManifest>(`showcases/${slug}/evidence/evidence-manifest.json`);
  return { exp, manifest, tasks: mapEvidenceTasks(exp, manifest) };
}

async function show(slug: string, query = "") {
  nav.params = new URLSearchParams(query);
  nav.pathname = `/showcase/${slug}/evidence`;
  return render(await EvidencePage(params(slug)));
}

const taskList = () => screen.getByText(/^\d+ tasks?$/).closest("aside") as HTMLElement;
const detail = () => screen.getByRole("heading", { level: 2 }).closest("article") as HTMLElement;

beforeEach(() => {
  nav.notFound.mockClear();
  nav.replace.mockClear();
});

describe("which slugs have an evidence page", () => {
  it("pre-renders one for each experiment showcase only", async () => {
    expect(await generateStaticParams()).toEqual(experiments.map((i) => ({ slug: i.slug })));
  });

  it("calls notFound() for a standard showcase and for an unknown slug", async () => {
    const standard = INDEX.items.find((i) => i.renderMode !== "experiment")!;
    await expect(EvidencePage(params(standard.slug))).rejects.toThrow("NEXT_NOT_FOUND");
    await expect(EvidencePage(params("no-such-showcase"))).rejects.toThrow("NEXT_NOT_FOUND");
    expect(nav.notFound).toHaveBeenCalledTimes(2);
  });
});

describe.each(experiments.map((i) => [i.slug] as const))("evidence for %s", (slug) => {
  const { exp, manifest, tasks } = load(slug);

  it("maps every task of the manifest to a task of the experiment", () => {
    expect(tasks).toHaveLength(manifest.tasks.length);
    expect(tasks.map((t) => t.id).sort()).toEqual(exp.tasks.map((t) => t.id).sort());
  });

  it("links only files that exist under public/", () => {
    for (const t of tasks) {
      const files = [...Object.values(t.artifacts), ...Object.values(t.conditions).flatMap((c) => [c.transcript, c.metadata])];
      for (const f of files) expect(existsSync(resolve(PUBLIC, f.replace(/^\//, ""))), `${t.id}: ${f}`).toBe(true);
    }
  }, 60_000);

  it("lists every task and opens the first one", async () => {
    await show(slug);
    expect(within(taskList()).getByText(`${tasks.length} tasks`)).toBeInTheDocument();
    expect(within(taskList()).getAllByRole("button")).toHaveLength(tasks.length);
    expect(within(detail()).getByRole("heading", { level: 2 }).textContent).toBe(tasks[0].label);
    expect(within(detail()).getByText(tasks[0].promptSummary)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back to results overview/i })).toHaveAttribute("href", `/showcase/${slug}`);
  });

  it("shows the selected task's scores for each condition and links its packet and records", async () => {
    const t = tasks[tasks.length - 1];
    await show(slug, `task=${t.id}`);
    const d = detail();
    expect(within(d).getByRole("heading", { level: 2 }).textContent).toBe(t.label);
    const totalRow = within(d).getByText("Total").closest("tr")!;
    const cells = Array.from(totalRow.querySelectorAll("td")).slice(1).map((c) => c.textContent);
    expect(cells).toEqual((["raw", "pviz", "solo"] as const).map((id) => String(t.scores[id]?.total ?? "—")));
    const hrefs = within(d).getAllByRole("link").map((a) => a.getAttribute("href"));
    for (const h of Object.values(t.artifacts)) expect(hrefs).toContain(h);
    for (const c of Object.values(t.conditions)) expect(hrefs).toEqual(expect.arrayContaining([c.transcript, c.metadata]));
  });

  it("filters by language from the URL", async () => {
    const lang = exp.scope.languages[0];
    await show(slug, `lang=${lang}`);
    const expected = tasks.filter((t) => t.language === lang);
    expect(within(taskList()).getAllByRole("button")).toHaveLength(expected.length);
    expect(within(taskList()).getByText(`${expected.length} task${expected.length === 1 ? "" : "s"}`)).toBeInTheDocument();
  });

  it("says so when no task matches", async () => {
    await show(slug, "q=zzzz-no-such-task");
    expect(screen.getByText("0 tasks")).toBeInTheDocument();
    expect(screen.getByText("No tasks match the selected filters.")).toBeInTheDocument();
  });

  it("keeps the filters and the selection in the URL", async () => {
    await show(slug);
    const lang = exp.scope.languages[1];
    fireEvent.change(screen.getByLabelText(/^Language/), { target: { value: lang } });
    expect(nav.replace).toHaveBeenLastCalledWith(`/showcase/${slug}/evidence?lang=${lang}`, { scroll: false });
    fireEvent.change(screen.getByLabelText(/^Task family/), { target: { value: "mixed" } });
    expect(nav.replace).toHaveBeenLastCalledWith(`/showcase/${slug}/evidence?family=mixed`, { scroll: false });
    await userEvent.setup().click(within(taskList()).getAllByRole("button")[2]);
    expect(nav.replace).toHaveBeenLastCalledWith(`/showcase/${slug}/evidence?task=${tasks[2].id}`, { scroll: false });
  });
});

describe("raw-condition records", () => {
  // Fixed defect: mapEvidenceTasks read the raw condition only from `reusedRaw`; the June showcase's manifest has it
  // under `conditions.raw`, so its explorer and featured task linked no Raw transcript or metadata at all.
  it("links the Raw transcript of every June task, which its manifest has under conditions.raw", () => {
    const { manifest, tasks } = load("2026-06-repository-context-strategies");
    expect(tasks).toHaveLength(manifest.tasks.length);
    for (const [i, m] of manifest.tasks.entries()) {
      expect(m.conditions.raw, m.id).toBeDefined();
      expect(tasks[i].conditions.raw).toEqual(m.conditions.raw);
    }
  });

  it("links the reused Raw baseline of a July task", () => {
    const { manifest, tasks } = load("2026-07-repository-context-strategies-after-revision");
    expect(tasks[0].conditions.raw).toEqual(manifest.tasks[0].reusedRaw);
  });
});

describe("mapping a manifest", () => {
  const { exp, manifest } = load("2026-07-repository-context-strategies-after-revision");

  it("drops a manifest task the experiment does not know", () => {
    const extra = { ...manifest.tasks[0], id: "not-in-experiment" };
    expect(mapEvidenceTasks(exp, { ...manifest, tasks: [extra] })).toEqual([]);
  });

  it("leaves out the optional prompt, anomalies and methodology links when the manifest has none", () => {
    const bare = { ...manifest.tasks[0], artifacts: { groundTruth: "/g.md", assessment: "/a.md", scores: "/s.md" }, taskMethodology: undefined, reusedRaw: undefined };
    const [t] = mapEvidenceTasks(exp, { ...manifest, tasks: [bare] });
    expect(Object.keys(t.artifacts)).toEqual(["Ground truth", "Assessment", "Scores"]);
    expect(t.conditions.raw).toBeUndefined();
  });
});
