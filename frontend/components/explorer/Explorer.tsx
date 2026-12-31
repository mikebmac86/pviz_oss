// SPDX-License-Identifier: AGPL-3.0-only
"use client";
// components/explorer/Explorer.tsx
// Interactive explorer of a PViz bundle, with an optional baseline bundle for a run-to-run diff. The files are
// read in the browser; nothing is uploaded.

import { useEffect, useMemo, useRef, useState } from "react";
import { type Diff, type FileStatus, type Model, diffModels, filesByImporters, parseBundle } from "@/lib/explorer/model";

const MAX_LIST = 500;
const MAX_ROWS = 100;
const MAX_DIFF_ROWS = 30;
// A bundle is parsed in this tab's memory. Above this size the browser may run out of it: say so before trying.
export const MAX_BUNDLE_BYTES = 400 * 1024 * 1024;
// A small real analysis (pallets/click, reduced to what this page reads: dev/le01/website/make_explorer_sample.py).
export const SAMPLE_URL = "/samples/click-explorer-sample.json";
export const SAMPLE_NAME = "pallets/click (sample)";

const STATUS_STYLE: Record<FileStatus, string> = {
  added: "bg-emerald-500/20 text-emerald-300",
  removed: "bg-rose-500/20 text-rose-300",
  changed: "bg-amber-500/20 text-amber-200",
  unknown: "bg-slate-500/30 text-slate-200",
  same: "",
};
const STATUS_LABEL: Record<FileStatus, string> = {
  added: "added",
  removed: "removed",
  changed: "changed",
  unknown: "not comparable",
  same: "",
};

async function readJson(file: File): Promise<unknown> {
  if (file.size > MAX_BUNDLE_BYTES) {
    throw new Error(
      `${file.name} is ${Math.round(file.size / (1024 * 1024))} MB, more than this page can open (${MAX_BUNDLE_BYTES / (1024 * 1024)} MB). ` +
        "Use a focused slice of the bundle, or the pviz command line.",
    );
  }
  let text: string;
  try {
    text =
      typeof file.text === "function"
        ? await file.text()
        : await new Promise<string>((resolve, reject) => {
            const r = new FileReader();
            r.onerror = () => reject(r.error);
            r.onload = () => resolve(String(r.result));
            r.readAsText(file);
          });
  } catch {
    throw new Error(`Could not read ${file.name}.`);
  }
  try {
    return JSON.parse(text);
  } catch {
    throw new Error(`${file.name} is not valid JSON.`);
  }
}

function FilePicker({ label, onModel, onError }: { label: string; onModel: (m: Model, name: string) => void; onError: (e: string) => void }) {
  const id = `pick-${label.replace(/\W+/g, "-").toLowerCase()}`;
  const [busy, setBusy] = useState(false);
  // the latest choice wins: a slow read of an earlier file must not replace a later one
  const latest = useRef(0);
  return (
    <div>
      <label htmlFor={id} className="block text-sm font-medium text-slate-200">
        {label}
      </label>
      <input
        id={id}
        type="file"
        accept=".json,application/json"
        aria-describedby={busy ? `${id}-busy` : undefined}
        className="mt-1 block w-full text-sm text-slate-300 file:mr-3 file:rounded-md file:border-0 file:bg-slate-700 file:px-3 file:py-1.5 file:text-slate-100"
        onChange={async (e) => {
          const f = e.target.files?.[0];
          if (!f) return;
          const mine = ++latest.current;
          setBusy(true);
          try {
            const model = parseBundle(await readJson(f));
            if (mine === latest.current) onModel(model, f.name);
          } catch (err) {
            if (mine === latest.current) onError(err instanceof Error ? err.message : String(err));
          } finally {
            if (mine === latest.current) setBusy(false);
          }
        }}
      />
      {busy ? (
        <p id={`${id}-busy`} role="status" className="mt-1 text-xs text-slate-400">
          Reading the file…
        </p>
      ) : null}
    </div>
  );
}

function FileLink({ file, onSelect, status, current }: { file: string; onSelect: (f: string) => void; status?: FileStatus; current?: boolean }) {
  return (
    <button
      type="button"
      onClick={() => onSelect(file)}
      aria-current={current ? "true" : undefined}
      className="text-left font-mono text-xs text-sky-300 hover:underline"
    >
      {file}
      {status && status !== "same" ? <span className={`ml-2 rounded px-1.5 py-0.5 text-[10px] ${STATUS_STYLE[status]}`}>{STATUS_LABEL[status]}</span> : null}
    </button>
  );
}

function Section({ title, count, shown, children }: { title: string; count?: number; shown?: number; children: React.ReactNode }) {
  return (
    <section className="mt-5">
      <h3 className="text-sm font-semibold text-slate-100">
        {title}
        {count !== undefined ? <span className="ml-2 font-normal text-slate-400">{count}</span> : null}
        {count !== undefined && shown !== undefined && count > shown ? (
          <span className="ml-2 font-normal text-slate-500">(first {shown} shown)</span>
        ) : null}
      </h3>
      <div className="mt-2 space-y-1">{children}</div>
    </section>
  );
}

function Pairs({ title, rows, arrow }: { title: string; rows: [string, string][]; arrow: string }) {
  if (rows.length === 0) return null;
  return (
    <Section title={title} count={rows.length} shown={MAX_DIFF_ROWS}>
      {rows.slice(0, MAX_DIFF_ROWS).map(([s, d]) => (
        <div key={`${s}>${d}`} className="break-all font-mono text-xs text-slate-300">
          {s} {arrow} {d}
        </div>
      ))}
    </Section>
  );
}

function Cycles({ title, rows, onSelect }: { title: string; rows: string[][]; onSelect: (f: string) => void }) {
  if (rows.length === 0) return null;
  return (
    <Section title={title} count={rows.length} shown={20}>
      {rows.slice(0, 20).map((c) => (
        <div key={c.join("|")} className="flex flex-wrap gap-x-3">
          {c.slice(0, MAX_DIFF_ROWS).map((f) => (
            <FileLink key={f} file={f} onSelect={onSelect} />
          ))}
          {c.length > MAX_DIFF_ROWS ? <span className="text-xs text-slate-500">and {c.length - MAX_DIFF_ROWS} more</span> : null}
        </div>
      ))}
    </Section>
  );
}

function DiffSummary({ diff, base, cur, onSelect }: { diff: Diff; base: Model; cur: Model; onSelect: (f: string) => void }) {
  const counts = { added: 0, removed: 0, changed: 0, unknown: 0, same: 0 };
  for (const s of diff.files.values()) counts[s] += 1;
  return (
    <section className="rounded-xl border border-slate-700/60 bg-slate-900 p-4 text-sm text-slate-200" aria-label="Diff summary">
      <h2 className="font-medium">Changes against the baseline</h2>
      <ul className="mt-2 grid grid-cols-2 gap-x-6 gap-y-1 text-slate-300 md:grid-cols-4">
        <li>Files added: {counts.added}</li>
        <li>Files removed: {counts.removed}</li>
        <li>Files changed: {counts.changed}</li>
        <li>Dependencies: +{diff.depsAdded.length} / -{diff.depsRemoved.length}</li>
        <li>Calls: +{diff.callsAdded.length} / -{diff.callsRemoved.length}</li>
        <li>New cycles: {diff.cyclesNew.length}</li>
        <li>Changed cycles: {diff.cyclesChanged.length}</li>
        <li>Resolved cycles: {diff.cyclesResolved.length}</li>
      </ul>
      {diff.notComparable > 0 ? (
        <p className="mt-3 text-xs text-amber-200">
          {diff.notComparable} files are in both bundles but one of the bundles records no content hash for them, so whether
          they changed cannot be shown. Bundles written before 3 December 2026 record a hash for Python and Go files only.
        </p>
      ) : null}
      {base.engine !== cur.engine ? (
        <p className="mt-3 text-xs text-amber-200">
          The two bundles were written by different analyzer versions ({base.engine ?? "unknown"} and {cur.engine ?? "unknown"}):
          some differences may come from the analyzer, not from the code.
        </p>
      ) : null}
      <Cycles title="New import cycles" rows={diff.cyclesNew} onSelect={onSelect} />
      {diff.cyclesChanged.length > 0 ? (
        <Section title="Import cycles that changed" count={diff.cyclesChanged.length} shown={20}>
          {diff.cyclesChanged.slice(0, 20).map((c) => (
            <div key={c.after.join("|")} className="text-xs text-slate-300">
              {c.before.length} → {c.after.length} files
              {c.joined.length ? (
                <span className="ml-2">
                  joined:{" "}
                  {c.joined.slice(0, 10).map((f) => (
                    <span key={f} className="mr-2">
                      <FileLink file={f} onSelect={onSelect} />
                    </span>
                  ))}
                </span>
              ) : null}
              {c.left.length ? <span className="ml-2 break-all font-mono text-slate-400">left: {c.left.slice(0, 10).join(", ")}</span> : null}
            </div>
          ))}
        </Section>
      ) : null}
      <Cycles title="Resolved import cycles" rows={diff.cyclesResolved} onSelect={() => undefined} />
      <Pairs title="Dependencies added" rows={diff.depsAdded} arrow="→" />
      <Pairs title="Dependencies removed" rows={diff.depsRemoved} arrow="→" />
      <Pairs title="Calls added" rows={diff.callsAdded} arrow="→" />
      <Pairs title="Calls removed" rows={diff.callsRemoved} arrow="→" />
    </section>
  );
}

export function Explorer() {
  const [model, setModel] = useState<Model | null>(null);
  const [base, setBase] = useState<Model | null>(null);
  const [names, setNames] = useState<{ cur?: string; base?: string }>({});
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [changedOnly, setChangedOnly] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);

  const diff = useMemo(() => (model && base ? diffModels(base, model) : null), [model, base]);
  const ordered = useMemo(() => (model ? filesByImporters(model) : []), [model]);
  const q = query.trim().toLowerCase();
  const shown = useMemo(
    () => ordered.filter((f) => (!q || f.file.toLowerCase().includes(q)) && (!changedOnly || (diff && diff.files.get(f.file) !== "same"))),
    [ordered, q, changedOnly, diff],
  );
  // files of the baseline that are gone: listed with the changed files, under the same filter and the same limit
  const removed = useMemo(
    () =>
      diff && changedOnly
        ? [...diff.files]
            .filter(([f, s]) => s === "removed" && (!q || f.toLowerCase().includes(q)))
            .map(([f]) => f)
            .sort()
        : [],
    [diff, changedOnly, q],
  );
  const listed = shown.slice(0, MAX_LIST);
  const removedListed = removed.slice(0, Math.max(0, MAX_LIST - listed.length));
  const total = shown.length + removed.length;

  const [sampleBusy, setSampleBusy] = useState(false);
  async function loadSample() {
    setSampleBusy(true);
    try {
      const res = await fetch(SAMPLE_URL);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setModel(parseBundle(await res.json()));
      setNames((x) => ({ ...x, cur: SAMPLE_NAME }));
      setSelected(null);
      setError(null);
    } catch {
      setError("The sample could not be loaded. Try again, or open a bundle.json of your own.");
    } finally {
      setSampleBusy(false);
    }
  }

  const sel = selected && model ? model.files.get(selected) ?? null : null;
  const status = (f: string) => diff?.files.get(f);

  return (
    <div className="space-y-6">
      <div className="grid gap-4 rounded-xl border border-slate-700/60 bg-slate-800/40 p-5 md:grid-cols-2">
        <FilePicker
          label="Bundle (bundle.json)"
          onError={setError}
          onModel={(m, n) => {
            setModel(m);
            setNames((x) => ({ ...x, cur: n }));
            setSelected(null);
            setError(null);
          }}
        />
        <FilePicker
          label="Baseline bundle (optional, for a diff)"
          onError={setError}
          onModel={(m, n) => {
            setBase(m);
            setNames((x) => ({ ...x, base: n }));
            setError(null);
          }}
        />
        <p className="text-xs text-slate-400 md:col-span-2">
          The files are read in this browser tab; nothing is uploaded. Use the readable bundle (bundle.json) of a job,
          a demo download or <code className="font-mono">pviz analyze</code>.
        </p>
        <div className="flex flex-wrap items-center gap-3 md:col-span-2">
          <button
            type="button"
            onClick={() => void loadSample()}
            disabled={sampleBusy}
            className="rounded-md border border-emerald-500/60 px-3 py-1.5 text-sm font-medium text-emerald-300 hover:bg-emerald-500/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400 disabled:opacity-60"
          >
            {sampleBusy ? "Loading the sample…" : "Try a sample"}
          </button>
          <span className="text-xs text-slate-400">
            A small real analysis, pallets/click: 90 files and two import cycles. Nothing to download.
          </span>
        </div>
      </div>

      {error ? (
        <p role="alert" className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-sm text-rose-200">
          {error}
        </p>
      ) : null}

      {model ? (
        <>
          <p className="text-sm text-slate-300">
            {names.cur}: {model.files.size} files
            {model.engine ? <span className="text-slate-400"> · {model.engine}</span> : null}
            {base ? <span className="text-slate-400"> · baseline {names.base}: {base.files.size} files</span> : null}
          </p>
          {diff && base ? <DiffSummary diff={diff} base={base} cur={model} onSelect={setSelected} /> : null}
          <div className="grid gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
            <div className="rounded-xl border border-slate-700/60 bg-slate-900/60 p-4">
              <label htmlFor="explorer-filter" className="sr-only">
                Filter files
              </label>
              <input
                id="explorer-filter"
                type="search"
                placeholder="Filter files"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                className="w-full rounded-md border border-slate-600 bg-slate-950 px-3 py-1.5 text-sm text-slate-100"
              />
              {diff ? (
                <label className="mt-2 flex items-center gap-2 text-xs text-slate-300">
                  <input type="checkbox" checked={changedOnly} onChange={(e) => setChangedOnly(e.target.checked)} />
                  Changed files only
                </label>
              ) : null}
              <p className="mt-2 text-xs text-slate-400">
                {total} files, most depended on first{total > MAX_LIST ? ` (first ${MAX_LIST} shown)` : ""}
              </p>
              <ul className="mt-2 max-h-[32rem] space-y-1 overflow-auto" aria-label="Files">
                {listed.map((f) => (
                  <li key={f.file} className={selected === f.file ? "rounded bg-slate-700/40" : ""}>
                    <FileLink file={f.file} onSelect={setSelected} status={status(f.file)} current={selected === f.file} />
                    <span className="ml-2 text-[10px] text-slate-500">{model.importers.get(f.file)?.size ?? 0} dependents</span>
                  </li>
                ))}
                {removedListed.map((f) => (
                  <li key={`removed:${f}`} className="font-mono text-xs text-rose-300">
                    {f} <span className={`ml-2 rounded px-1.5 py-0.5 text-[10px] ${STATUS_STYLE.removed}`}>removed</span>
                  </li>
                ))}
              </ul>
            </div>
            <section className="rounded-xl border border-slate-700/60 bg-slate-900/60 p-4" aria-label="File detail">
              {sel ? (
                <FileDetail model={model} file={sel.file} onSelect={setSelected} status={status} />
              ) : (
                <p className="text-sm text-slate-400">Select a file to see what it depends on, what depends on it, its calls and its cycle.</p>
              )}
            </section>
          </div>
        </>
      ) : null}
    </div>
  );
}

function FileDetail({ model, file, onSelect, status }: { model: Model; file: string; onSelect: (f: string) => void; status: (f: string) => FileStatus | undefined }) {
  const row = model.files.get(file)!;
  const deps = [...(model.deps.get(file) ?? [])].sort();
  const imps = [...(model.importers.get(file) ?? [])].sort();
  const out = [...(model.callsOut.get(file) ?? [])].sort((a, b) => a.caller.localeCompare(b.caller) || a.callee.localeCompare(b.callee));
  const inc = [...(model.callsIn.get(file) ?? [])].sort((a, b) => a.callee.localeCompare(b.callee) || a.caller.localeCompare(b.caller));
  const cycle = row.cycleId ? model.cycles.get(row.cycleId) ?? [] : [];
  const short = (s: string) => s.slice(s.indexOf("#") + 1);
  // a keyboard or screen-reader user who picks a file is taken to its detail
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, [file]);
  return (
    <div>
      <h2 ref={heading} tabIndex={-1} className="break-all font-mono text-sm text-white outline-none">
        {file}
      </h2>
      <p className="mt-1 text-xs text-slate-400">
        {row.language || "unknown language"}
        {row.sloc !== null ? ` · ${row.sloc} source lines` : ""}
        {cycle.length ? ` · in an import cycle of ${cycle.length} files` : ""}
      </p>
      <Section title="Depends on" count={deps.length} shown={MAX_ROWS}>
        {deps.slice(0, MAX_ROWS).map((d) => (
          <div key={d}>
            <FileLink file={d} onSelect={onSelect} status={status(d)} />
          </div>
        ))}
      </Section>
      <Section title="Depended on by" count={imps.length} shown={MAX_ROWS}>
        {imps.slice(0, MAX_ROWS).map((d) => (
          <div key={d}>
            <FileLink file={d} onSelect={onSelect} status={status(d)} />
          </div>
        ))}
      </Section>
      {cycle.length ? (
        <Section title="Import cycle" count={cycle.length} shown={MAX_ROWS}>
          {cycle.slice(0, MAX_ROWS).map((d) => (
            <div key={d}>
              <FileLink file={d} onSelect={onSelect} status={status(d)} />
            </div>
          ))}
        </Section>
      ) : null}
      <Section title="Calls out (resolved)" count={out.length} shown={MAX_ROWS}>
        {out.slice(0, MAX_ROWS).map((e) => (
          <div key={`${e.caller}>${e.callee}`} className="font-mono text-xs text-slate-300">
            {short(e.caller)} → <FileLink file={e.callee.split("#")[0]} onSelect={onSelect} />#{short(e.callee)}
          </div>
        ))}
      </Section>
      <Section title="Called from (resolved)" count={inc.length} shown={MAX_ROWS}>
        {inc.slice(0, MAX_ROWS).map((e) => (
          <div key={`${e.caller}>${e.callee}`} className="font-mono text-xs text-slate-300">
            {short(e.callee)} ← <FileLink file={e.caller.split("#")[0]} onSelect={onSelect} />#{short(e.caller)}
          </div>
        ))}
      </Section>
    </div>
  );
}
