// SPDX-License-Identifier: AGPL-3.0-only
// lib/explorer/model.ts
// The explorer's view of a standard PViz bundle (bundle.json), read in the browser: nothing is uploaded.
// Files, structural dependencies, resolved calls and import cycles, and the diff of two bundles (the same
// sections as the slicer's `diff` command for files, dependencies, calls and cycles).

export type FileRow = {
  id: string;
  file: string;
  language: string;
  sloc: number | null;
  hash: string | null;
  cycleId: string | null;
  cycleSize: number;
};

export type CallEdge = { caller: string; callee: string; count: number };

export type Model = {
  repo: string;
  engine: string | null;
  files: Map<string, FileRow>;
  deps: Map<string, Set<string>>;
  importers: Map<string, Set<string>>;
  callsOut: Map<string, CallEdge[]>; // by caller file
  callsIn: Map<string, CallEdge[]>; // by callee file
  cycles: Map<string, string[]>; // cycle id -> member files
};

type Json = Record<string, unknown>;

const obj = (v: unknown): Json => (v && typeof v === "object" && !Array.isArray(v) ? (v as Json) : {});
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const str = (v: unknown): string => (typeof v === "string" ? v : v == null ? "" : String(v));

export class BundleFormatError extends Error {}

function fileOfSymbol(sym: string): string {
  const i = sym.indexOf("#");
  return i >= 0 ? sym.slice(0, i) : sym;
}

function push<K, V>(m: Map<K, V[]>, k: K, v: V) {
  const cur = m.get(k);
  if (cur) cur.push(v);
  else m.set(k, [v]);
}

function add<K, V>(m: Map<K, Set<V>>, k: K, v: V) {
  const cur = m.get(k);
  if (cur) cur.add(v);
  else m.set(k, new Set([v]));
}

export function parseBundle(data: unknown): Model {
  const b = obj(data);
  if (!b.nodes || !Array.isArray(b.edges)) {
    // a schema-encoded (compressed) bundle, a retired format, encodes rows; the explorer reads the standard one
    throw new BundleFormatError("Not a PViz bundle: choose bundle.json (the compressed bundle format is no longer supported).");
  }
  const nodesRaw = b.nodes;
  const entries: [string, Json][] = Array.isArray(nodesRaw)
    ? nodesRaw.map((n) => [str(obj(n).node_id), obj(n)])
    : Object.entries(obj(nodesRaw)).map(([k, v]) => [k, obj(v)]);
  const files = new Map<string, FileRow>();
  const byId = new Map<string, string>();
  for (const [id, n] of entries) {
    const file = str(n.file) || id;
    const facts = obj(n.facts);
    const size = Number(n.scc_size ?? 1);
    files.set(file, {
      id,
      file,
      // JS / TS nodes carry `lang` (js, ts, tsx, ..), the other languages `language`
      language: str(n.language) || str(n.lang),
      sloc: typeof n.sloc === "number" ? n.sloc : null,
      hash: facts.hash ? str(facts.hash) : null,
      cycleId: size > 1 && n.scc_id ? str(n.scc_id) : null,
      cycleSize: size > 1 ? size : 1,
    });
    byId.set(id, file);
  }
  const deps = new Map<string, Set<string>>();
  const importers = new Map<string, Set<string>>();
  for (const e of arr(b.edges)) {
    const ed = obj(e);
    if (ed.structural === false) continue;
    const s = byId.get(str(ed.src));
    const d = byId.get(str(ed.dst));
    if (!s || !d || s === d) continue;
    add(deps, s, d);
    add(importers, d, s);
  }
  const callsOut = new Map<string, CallEdge[]>();
  const callsIn = new Map<string, CallEdge[]>();
  const cg = obj(b.call_graph);
  for (const e of arr(cg.edges)) {
    const ed = obj(e);
    const caller = str(ed.caller_symbol);
    const callee = str(ed.callee_symbol);
    if (!caller || !callee) continue;
    const edge = { caller, callee, count: Number(ed.call_site_count ?? 1) };
    push(callsOut, fileOfSymbol(caller), edge);
    push(callsIn, fileOfSymbol(callee), edge);
  }
  const cycles = new Map<string, string[]>();
  for (const f of files.values()) if (f.cycleId) push(cycles, f.cycleId, f.file);
  for (const v of cycles.values()) v.sort();
  const meta = obj(b.meta);
  const engine = obj(b.pviz_engine);
  return {
    repo: str(meta.repo_name) || str(meta.repo) || str(b.job_id) || "bundle",
    engine: engine.version ? str(engine.version) : null,
    files,
    deps,
    importers,
    callsOut,
    callsIn,
    cycles,
  };
}

// "unknown": the file is in both bundles but one of them records no content hash for it (bundles written before
// 2026-12-03 have a hash only for Python and Go files), so whether it changed cannot be said.
export type FileStatus = "added" | "removed" | "changed" | "same" | "unknown";

export type CycleChange = { before: string[]; after: string[]; joined: string[]; left: string[] };

export type Diff = {
  files: Map<string, FileStatus>;
  notComparable: number;
  depsAdded: [string, string][];
  depsRemoved: [string, string][];
  callsAdded: [string, string][];
  callsRemoved: [string, string][];
  cyclesNew: string[][];
  cyclesResolved: string[][];
  cyclesChanged: CycleChange[];
};

function pairs(m: Map<string, Set<string>>): Set<string> {
  const out = new Set<string>();
  for (const [s, ds] of m) for (const d of ds) out.add(`${s}\u0000${d}`);
  return out;
}

function callPairs(m: Model): Set<string> {
  const out = new Set<string>();
  for (const es of m.callsOut.values()) for (const e of es) out.add(`${e.caller}\u0000${e.callee}`);
  return out;
}

function minus(a: Set<string>, b: Set<string>): [string, string][] {
  return [...a]
    .filter((x) => !b.has(x))
    .sort()
    .map((x) => x.split("\u0000") as [string, string]);
}

// A cycle that gains or loses a file is the same cycle, changed: it is paired with the cycle of the other run that
// shares the most files with it. Only a cycle that shares no file with any cycle of the other run is new or resolved.
// (Compared by exact membership, one added file showed as one resolved and one new cycle.)
function diffCycles(base: Model, cur: Model): Pick<Diff, "cyclesNew" | "cyclesResolved" | "cyclesChanged"> {
  const key = (v: string[]) => v.join("\u0001");
  const olds = [...base.cycles.values()].sort((a, b) => key(a).localeCompare(key(b)));
  const news = [...cur.cycles.values()].sort((a, b) => key(a).localeCompare(key(b)));
  const oldOf = new Map<string, number>();
  olds.forEach((c, i) => c.forEach((f) => oldOf.set(f, i)));
  const paired = new Set<number>();
  const cyclesNew: string[][] = [];
  const cyclesChanged: CycleChange[] = [];
  for (const c of news) {
    const overlap = new Map<number, number>();
    for (const f of c) {
      const i = oldOf.get(f);
      if (i !== undefined && !paired.has(i)) overlap.set(i, (overlap.get(i) ?? 0) + 1);
    }
    let best = -1;
    for (const [i, n] of overlap) if (best < 0 || n > (overlap.get(best) ?? 0) || (n === overlap.get(best) && i < best)) best = i;
    if (best < 0) {
      cyclesNew.push(c);
      continue;
    }
    paired.add(best);
    const before = olds[best];
    if (key(before) !== key(c)) {
      const was = new Set(before);
      const is = new Set(c);
      cyclesChanged.push({ before, after: c, joined: c.filter((f) => !was.has(f)), left: before.filter((f) => !is.has(f)) });
    }
  }
  return { cyclesNew, cyclesChanged, cyclesResolved: olds.filter((_, i) => !paired.has(i)) };
}

export function diffModels(base: Model, cur: Model): Diff {
  const files = new Map<string, FileStatus>();
  let notComparable = 0;
  for (const [f, row] of cur.files) {
    const old = base.files.get(f);
    if (!old) files.set(f, "added");
    else if (!old.hash || !row.hash) {
      files.set(f, "unknown");
      notComparable += 1;
    } else files.set(f, old.hash !== row.hash ? "changed" : "same");
  }
  for (const f of base.files.keys()) if (!cur.files.has(f)) files.set(f, "removed");
  const oldDeps = pairs(base.deps);
  const newDeps = pairs(cur.deps);
  const oldCalls = callPairs(base);
  const newCalls = callPairs(cur);
  return {
    files,
    notComparable,
    depsAdded: minus(newDeps, oldDeps),
    depsRemoved: minus(oldDeps, newDeps),
    callsAdded: minus(newCalls, oldCalls),
    callsRemoved: minus(oldCalls, newCalls),
    ...diffCycles(base, cur),
  };
}

export function filesByImporters(m: Model): FileRow[] {
  return [...m.files.values()].sort(
    (a, b) => (m.importers.get(b.file)?.size ?? 0) - (m.importers.get(a.file)?.size ?? 0) || a.file.localeCompare(b.file),
  );
}
