// SPDX-License-Identifier: AGPL-3.0-only
// lib/demoData.generated.ts is regenerated from the analyzer outputs every time the demos are re-run. These
// checks catch a regeneration that went wrong: a download the page links to that is not in public/, a size that
// is not the file's size, numbers that do not add up, a template placeholder left in the text.
import { existsSync, statSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { DEMOS, DEMO_LANGUAGE_COUNT, LANGUAGE_GROUPS, formatBytes, getDemo } from "@/lib/demos";
import type { Demo } from "@/lib/demos";

const PUBLIC = resolve(process.cwd(), "public");

function texts(d: Demo): string[] {
  return [
    d.name,
    d.description,
    d.insight,
    ...d.findings.flatMap((f) => [f.title, f.text]),
    ...d.limitations,
    ...d.examples.flatMap((e) => [e.title, ...e.items]),
    ...(d.downloads?.slices ?? []).flatMap((s) => [s.title, s.description]),
  ];
}

describe("the demo set", () => {
  it("has unique ids, each reachable by getDemo", () => {
    const ids = DEMOS.map((d) => d.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const id of ids) expect(getDemo(id)?.id).toBe(id);
    expect(getDemo("no-such-demo")).toBeUndefined();
  });

  it("groups every demo under its language exactly once", () => {
    const grouped = Object.values(LANGUAGE_GROUPS).flat();
    expect(grouped.sort()).toEqual(DEMOS.map((d) => d.id).sort());
    expect(DEMO_LANGUAGE_COUNT).toBe(new Set(DEMOS.map((d) => d.language).filter((l) => l !== "Polyglot")).size);
  });

  it("was analyzed on one date", () => {
    expect(new Set(DEMOS.map((d) => d.provenance.analyzedOn)).size).toBe(1);
  });
});

describe.each(DEMOS.map((d) => [d.id, d] as const))("demo %s", (_id, demo) => {
  it("has no template placeholder or empty text left from generation", () => {
    for (const t of texts(demo)) {
      expect(t, t).not.toMatch(/\{\{|\}\}|undefined|NaN|\[object Object\]/);
      expect(t.trim(), "an empty text").not.toBe("");
    }
    expect(demo.findings.length).toBeGreaterThan(0);
  });

  it("has call numbers that add up", () => {
    const h = demo.headline;
    const b = h.callBreakdown;
    expect(b.resolved + b.external + b.ambiguous + b.unresolved + (b.dynamic ?? 0) + (b.macro ?? 0)).toBe(h.callSites);
    expect(h.resolvedCalls).toBe(b.resolved);
    const couldReach = b.resolved + b.ambiguous + b.unresolved;
    if (couldReach > 0) expect(Math.abs(h.inRepoPct - (100 * b.resolved) / couldReach)).toBeLessThan(1);
    const mayReach = couldReach + (b.dynamic ?? 0) + (b.macro ?? 0);   // coverage counts macro invocations against it
    if (h.coveragePct !== undefined && mayReach > 0)
      expect(Math.abs(h.coveragePct - (100 * b.resolved) / mayReach)).toBeLessThan(1);
    if (h.callSites > 0) expect(Math.abs(h.resolvedPct - (100 * b.resolved) / h.callSites)).toBeLessThan(1);
    if (h.scopes && h.callScope === "production") {
      const p = h.scopes.production!;
      expect([p.sites, p.resolved, p.macro]).toEqual([h.callSites, b.resolved, b.macro ?? 0]);
      for (const sc of Object.values(h.scopes))
        expect(sc!.resolved + sc!.external + sc!.ambiguous + sc!.unresolved + sc!.dynamic + sc!.macro).toBe(sc!.sites);
      const combined = h.scopes.combined!;
      const parts = ["production", "test", "vendored"] as const;
      expect(parts.reduce((n, k) => n + (h.scopes?.[k]?.sites ?? 0), 0)).toBe(combined.sites);
    }
    expect(h.cycleGroups === 0 ? h.largestCycle === 0 || h.largestCycle === 1 : h.largestCycle >= 2).toBe(true);
  });

  it("has one value per column in every comparison row", () => {
    if (!demo.comparison) return;
    for (const row of demo.comparison.rows) {
      expect(row.length, String(row[0])).toBe(2 + demo.comparison.columns.length);
      expect(typeof row[0]).toBe("string");
    }
  });

  it("names a pinned commit", () => {
    expect(demo.provenance.commit).toMatch(/^[0-9a-f]{40}$/);
  });

  it("links only to downloads that are in public/, with their real size", () => {
    if (demo.status === "metrics-only") {
      expect(demo.downloads).toBeNull();
      return;
    }
    const dl = demo.downloads!;
    const files = [dl.fullZip, dl.slicesZip, ...dl.slices];
    expect(dl.slices.length).toBeGreaterThan(0);
    for (const f of files) {
      expect(f.path.startsWith(`/demos/`), f.path).toBe(true);
      const onDisk = resolve(PUBLIC, `.${f.path}`);
      expect(existsSync(onDisk), `${f.path} is linked but not in public/`).toBe(true);
      expect(statSync(onDisk).size, `${f.path}: size on the page`).toBe(f.bytes);
    }
    expect(new Set(dl.slices.map((s) => s.id)).size).toBe(dl.slices.length);
  });
});

describe("formatBytes", () => {
  it("rounds to the unit a reader expects", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2 KB");
    expect(formatBytes(1536)).toBe("2 KB");
    expect(formatBytes(5 * 1024 * 1024 + 300 * 1024)).toBe("5.3 MB");
  });
});
