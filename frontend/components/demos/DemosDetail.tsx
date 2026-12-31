// SPDX-License-Identifier: AGPL-3.0-only
import Link from "next/link";
import { Fragment, type ReactNode } from "react";
import { Download, FolderGit2, ArrowRight, FileArchive, Layers } from "lucide-react";
import type { CallScope, Demo, FindingKind } from "@/lib/demos";
import { formatBytes } from "@/lib/demos";
import { DemoGlance } from "@/components/demos/DemoGlance";
import { ScrollX } from "@/components/ui/ScrollX";

const KIND_STYLE: Record<FindingKind, { label: string; className: string }> = {
  finding: { label: "Finding", className: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30" },
  verified: { label: "Cross-checked", className: "bg-sky-500/15 text-sky-300 border-sky-500/30" },
  changed: { label: "Changed since October", className: "bg-amber-500/15 text-amber-200 border-amber-500/30" },
  limitation: { label: "Limitation", className: "bg-slate-500/20 text-slate-300 border-slate-500/30" },
};

/** A path or symbol that wraps after its separators (/ # : . _ - >) and not in the middle of a name. */
export function Breakable({ text }: { text: string }) {
  const parts = text.split(/(?<=[/#:._>-])/);
  return (
    <>
      {parts.map((part, i) => (
        <Fragment key={i}>
          {part}
          {i < parts.length - 1 ? <wbr /> : null}
        </Fragment>
      ))}
    </>
  );
}

/** The analyzer revision, or null when the run did not record one (older runs stored "unknown"). */
export function knownRevision(rev: string | null | undefined): string | null {
  const r = (rev ?? "").trim();
  return r === "" || r.toLowerCase() === "unknown" ? null : r;
}

// Inline `code` spans in generated text.
function RichText({ text }: { text: string }) {
  return (
    <>
      {text.split(/(`[^`]+`)/g).map((part, i) =>
        part.startsWith("`") && part.endsWith("`") ? (
          <code key={i} className="rounded bg-slate-900/70 px-1 py-0.5 font-mono text-[0.85em] text-slate-200 [overflow-wrap:anywhere]">
            {part.slice(1, -1)}
          </code>
        ) : (
          <span key={i}>{part}</span>
        ),
      )}
    </>
  );
}

function cell(v: string | number | null) {
  if (v === null || v === undefined) return <span className="text-slate-400">n/a</span>;
  return typeof v === "number" ? v.toLocaleString() : v;
}

export function DemoDetail({ demo, archivedIn }: { demo: Demo; archivedIn?: { id: string; label: string } }) {
  const p = demo.provenance;
  const h = demo.headline;
  const dl = demo.downloads;

  return (
    <>
      {archivedIn ? (
        <div role="note" className="mb-6 rounded-xl border border-amber-500/30 bg-amber-500/10 p-4 text-sm text-amber-100">
          <span className="font-semibold">Archived analysis.</span> This is the {archivedIn.label} set, analyzed on {p.analyzedOn} with analyzer{" "}
          {knownRevision(p.analyzerRevision) ? `revision ${knownRevision(p.analyzerRevision)}` : "revision not recorded"}. Its numbers are not updated, and only its overview and a few slices are kept; the full
          bundle and every slice are published for the current set.
        </div>
      ) : null}

      {/* Header */}
      <div className="mb-8">
        <div className="mb-3 flex flex-wrap items-center gap-3">
          <h2 className="text-3xl font-bold tracking-tight text-white">{demo.name}</h2>
          <span className={`rounded-full bg-gradient-to-r px-3 py-1 text-sm font-medium text-on-color ${demo.color}`}>
            {demo.language}
          </span>
        </div>
        <p className="mb-4 text-lg text-slate-400">{demo.description}</p>
        <p className="max-w-4xl text-lg leading-relaxed text-slate-200">
          <RichText text={demo.insight} />
        </p>
      </div>

      {/* Provenance */}
      <div className="mb-8 grid gap-4 rounded-xl border border-slate-700/60 bg-slate-800/60 p-6 text-sm md:grid-cols-2 lg:grid-cols-4">
        <Fact label="Source">
          {demo.githubUrl ? (
            <a href={`${demo.githubUrl}/tree/${p.commit}`} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-emerald-400 hover:text-emerald-300">
              <FolderGit2 className="h-3.5 w-3.5" />
              {p.repository}
            </a>
          ) : (
            p.repository
          )}
          <div className="font-mono text-xs text-slate-400">
            {p.commit.slice(0, 12)} ({p.commitDate})
          </div>
          <div className="text-xs text-slate-400">{p.selection}</div>
        </Fact>
        <Fact label="Analyzer">
          {p.engine}
          <div className="font-mono text-xs text-slate-400">
            {knownRevision(p.analyzerRevision) ? `revision ${knownRevision(p.analyzerRevision)} · ` : ""}
            {p.schema}
          </div>
        </Fact>
        <Fact label="Analysis">
          Run {p.analyzedOn}, status {p.analysisHealth ?? "n/a"}
          <div className="text-xs text-slate-400">
            {p.seconds.toLocaleString()} s, {p.peakMb.toLocaleString()} MB peak memory
            {p.memoryLimitMb ? ` (limit ${p.memoryLimitMb.toLocaleString()} MB)` : ""}
          </div>
        </Fact>
        <Fact label="Languages and parsing">
          {p.languages
            .map(
              (l) =>
                `${l.language} (${
                  l.mode === "syntax" ? "syntax mode" : l.mode === "clang" ? "clang, no build" : (l.fidelity ?? "n/a")
                })`
            )
            .join(", ")}
          <div className="text-xs text-slate-400">
            {Object.entries(p.parseStatus)
              .map(([k, v]) => `${v.toLocaleString()} ${k}`)
              .join(", ")}
          </div>
        </Fact>
      </div>

      {/* Headline numbers */}
      <div className="mb-8 grid grid-cols-2 gap-4 md:grid-cols-4">
        <Big value={h.files.toLocaleString()} label="Files analyzed" />
        <Big value={h.sloc.toLocaleString()} label="Source lines" />
        <Big
          value={h.cycleGroups ? `${h.cycleGroups} / ${h.largestCycle}` : "none"}
          label="Cycle groups / largest (files)"
        />
        <Big
          value={`${h.resolvedCalls.toLocaleString()}`}
          label={
            h.callScope === "production"
              ? `Calls resolved in repo, production code (${h.inRepoPct}% of the calls the code settles; coverage ${h.coveragePct}%)`
              : h.callBreakdown.dynamic && h.coveragePct !== undefined
                ? `Calls resolved in repo (${h.inRepoPct}% of the calls the code settles; ${h.coveragePct}% counting calls decided at run time)`
                : `Calls resolved in repo (${h.inRepoPct}% of the calls that could reach repo code)`
          }
        />
      </div>

      {/* Pictures of the analysis: the current set only (an archived set keeps its overview and a few slices) */}
      {archivedIn ? null : <DemoGlance demoId={demo.id} />}

      {/* Call resolution by scope (2026-12-12 and later sets) */}
      {h.scopes && h.callScope === "production" ? <CallScopes demo={demo} /> : null}

      {/* Full call-resolution picture (sets generated before the scope split) */}
      {h.scopes && h.callScope === "production" ? null : (
      <section aria-label="Call resolution" className="mb-8 rounded-xl border border-slate-700/60 bg-slate-800/60 p-5">
        <h3 className="mb-3 text-base font-semibold text-white">
          Call resolution <span className="font-normal text-slate-400">({h.callSites.toLocaleString()} call sites)</span>
        </h3>
        <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <dt className="text-slate-400">Resolved in the repository</dt>
            <dd className="text-lg font-semibold text-white">{h.callBreakdown.resolved.toLocaleString()}</dd>
          </div>
          <div>
            <dt className="text-slate-400">To libraries or the standard library</dt>
            <dd className="text-lg font-semibold text-white">{h.callBreakdown.external.toLocaleString()}</dd>
          </div>
          <div>
            <dt className="text-slate-400">Ambiguous (several possible targets)</dt>
            <dd className="text-lg font-semibold text-white">{h.callBreakdown.ambiguous.toLocaleString()}</dd>
          </div>
          <div>
            <dt className="text-slate-400">Unresolved (could be repo code)</dt>
            <dd className="text-lg font-semibold text-white">{h.callBreakdown.unresolved.toLocaleString()}</dd>
          </div>
          {h.callBreakdown.dynamic ? (
            <div>
              <dt className="text-slate-400">Decided at run time (callbacks, computed names)</dt>
              <dd className="text-lg font-semibold text-white">{h.callBreakdown.dynamic.toLocaleString()}</dd>
            </div>
          ) : null}
        </dl>
        <p className="mt-3 text-xs text-slate-400">
          The rate above is resolved ÷ (resolved + ambiguous + unresolved). Calls to libraries and the standard library cannot
          reach this repository, so they are shown separately and left out of it, as are calls decided at run time (a callback
          or a function stored in data), which no static analysis can name. Test code is included in these counts.
        </p>
      </section>
      )}

      {/* Findings */}
      <section className="mb-8 rounded-xl border border-slate-700/60 bg-slate-800/60 p-6">
        <h3 className="mb-4 text-xl font-semibold text-white">What the analysis shows</h3>
        <div className="space-y-5">
          {demo.findings.map((f, i) => (
            <div key={i}>
              <div className="mb-1 flex flex-wrap items-center gap-2">
                <span className={`rounded-full border px-2 py-0.5 text-xs font-medium ${KIND_STYLE[f.kind].className}`}>
                  {KIND_STYLE[f.kind].label}
                </span>
                <span className="font-semibold text-slate-100">
                  <RichText text={f.title} />
                </span>
              </div>
              <p className="leading-relaxed text-slate-300">
                <RichText text={f.text} />
              </p>
            </div>
          ))}
        </div>
      </section>

      {/* Examples */}
      {demo.examples.length > 0 && (
        <section className="mb-8 grid gap-4 lg:grid-cols-3">
          {demo.examples.map((ex) => (
            <div key={ex.title} className="rounded-xl border border-slate-700/60 bg-slate-800/60 p-5">
              <h4 className="mb-2 font-semibold text-slate-100">{ex.title}</h4>
              <ul className="space-y-1 font-mono text-xs text-slate-300">
                {ex.items.map((it) => (
                  <li key={it} className="[overflow-wrap:anywhere]">
                    <Breakable text={it} />
                  </li>
                ))}
              </ul>
              {ex.total > ex.items.length && (
                <p className="mt-2 text-xs text-slate-400">
                  {ex.items.length} of {ex.total.toLocaleString()} shown
                </p>
              )}
            </div>
          ))}
        </section>
      )}

      {/* Comparison with the October demo */}
      {demo.comparison && (
        <section aria-label="Comparison with the October 2026 demo" className="mb-8 rounded-xl border border-slate-700/60 bg-slate-800/60 p-6">
          <h3 className="mb-1 text-xl font-semibold text-white">Compared with the October 2026 demo</h3>
          <p className="mb-4 text-sm text-slate-400">
            The same commit, analyzed again with the current analyzer. Both columns use the same definitions; differences
            come from analyzer changes, explained in the findings above where they matter. The October demo recorded only
            the resolved-call count, so the other call-resolution rows show the current analyzer only.
          </p>
          <ScrollX label="Comparison table">
          <table className="w-full min-w-[560px] text-left text-sm">
            <thead>
              <tr className="border-b border-slate-700 text-slate-400">
                <th className="py-2 pr-4 font-medium">Measure</th>
                {demo.comparison.columns.map((c) => (
                  <th key={c} className="py-2 pr-4 font-medium">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {demo.comparison.rows.map((row) => (
                <tr key={String(row[0])} className="border-b border-slate-800 align-top">
                  <td className="py-2 pr-4">
                    <div className="text-slate-200">{row[0]}</div>
                    <div className="text-xs text-slate-400">{row[1]}</div>
                  </td>
                  {row.slice(2).map((v, i) => (
                    <td key={i} className="py-2 pr-4 text-slate-300">
                      {cell(v)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          </ScrollX>
        </section>
      )}

      {/* Limitations */}
      <section className="mb-8 rounded-xl border border-slate-700/60 bg-slate-800/60 p-6">
        <h3 className="mb-3 text-xl font-semibold text-white">Limitations</h3>
        <ul className="list-disc space-y-2 pl-5 text-slate-300">
          {demo.limitations.map((l) => (
            <li key={l}>
              <RichText text={l} />
            </li>
          ))}
          <li>
            Static analysis records relationships visible in the source. It does not see dynamic loading, reflection,
            or behaviour at runtime; verify important conclusions in the code.
          </li>
        </ul>
      </section>

      {/* Downloads */}
      {dl ? (
        <section className="mb-8 rounded-xl border border-slate-700/60 bg-gradient-to-br from-slate-800/50 to-slate-900/50 p-8">
          <h3 className="mb-2 flex items-center gap-2 text-2xl font-semibold text-white">
            <Download className="h-6 w-6" />
            Download the analysis
          </h3>
          <p className="mb-6 text-sm text-slate-400">
            A full bundle of a large repository exceeds many models&apos; context windows; the focused slices below answer one
            question each in a fraction of the size.
          </p>

          <div className="grid gap-4">
            <DownloadCard
              title="Complete output (zip)"
              detail={`${formatBytes(dl.fullZip.bytes)} zip · bundle ${formatBytes(dl.fullZip.readableBytes ?? 0)} unpacked`}
              note="The analysis bundle (bundle.json), the call-diagnostics and framework side files it references, and the checks made against the source. The bundle is complete: every call row and framework registration is inside it."
              href={dl.fullZip.path}
              icon="zip"
            />
          </div>

          <h4 className="mb-3 mt-8 flex items-center gap-2 text-lg font-semibold text-white">
            <Layers className="h-5 w-5" />
            Focused slices
          </h4>
          <div className="grid gap-3 md:grid-cols-2">
            {dl.slices.map((s) => (
              <a
                key={s.id}
                href={s.path}
                download
                className="rounded-lg border border-slate-700/60 bg-slate-900/50 p-4 transition hover:border-emerald-500/40"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-slate-100">{s.title}</span>
                  <span className="text-xs text-slate-400">
                    {formatBytes(s.bytes)}
                  </span>
                </div>
                <p className="mt-1 text-sm text-slate-400">{s.description}</p>
                <p className="mt-1 font-mono text-xs text-slate-400">{s.id}</p>
              </a>
            ))}
          </div>
          <a href={dl.slicesZip.path} download className="mt-4 inline-flex items-center gap-2 text-sm text-emerald-400 hover:text-emerald-300">
            <FileArchive className="h-4 w-4" />
            All slices, with the commands used ({formatBytes(dl.slicesZip.bytes)})
          </a>

          <div className="mt-6 flex flex-col gap-4 border-t border-slate-700/40 pt-6 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <p className="text-sm font-medium text-slate-200">Ready to run this on your own codebase?</p>
              <p className="mt-0.5 text-xs text-slate-400">Hosted analyses use the same analyzer as this demo, within your usage limits.</p>
            </div>
            <Link
              href="/signup"
              className="group inline-flex shrink-0 items-center justify-center gap-2 rounded-lg bg-emerald-600 px-5 py-2.5 text-sm font-semibold text-slate-950 transition-colors hover:bg-emerald-500"
            >
              Analyze your repo
              <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
            </Link>
          </div>
        </section>
      ) : demo.archive ? (
        <section className="mb-8 rounded-xl border border-slate-700/60 bg-slate-800/60 p-6">
          <h3 className="mb-2 flex items-center gap-2 text-xl font-semibold text-white">
            <Layers className="h-5 w-5" />
            Slices kept in the archive
          </h3>
          <p className="mb-4 text-sm text-slate-400">
            {demo.archive.slices.length > 0
              ? "The full bundle, the complete output and the other slices were published for this set while it was current and are not kept."
              : "No slice of this analysis is kept. The full bundle and the slices were published for this set while it was current and are not kept."}
          </p>
          <div className={`grid gap-3 ${demo.archive.slices.length === 3 ? "md:grid-cols-3" : "md:grid-cols-2"}`}>
            {demo.archive.slices.map((s) => (
              <a
                key={s.id}
                href={s.path}
                download
                className="rounded-lg border border-slate-700/60 bg-slate-900/50 p-4 transition hover:border-emerald-500/40"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-slate-100">{s.title}</span>
                  <span className="text-xs text-slate-400">{formatBytes(s.bytes)}</span>
                </div>
                <p className="mt-1 text-sm text-slate-400">{s.description}</p>
                <p className="mt-1 font-mono text-xs text-slate-400">{s.id}</p>
              </a>
            ))}
          </div>
        </section>
      ) : (
        <section className="mb-8 rounded-xl border border-slate-700/60 bg-slate-800/60 p-6 text-sm text-slate-300">
          Metrics only: the bundle for this analysis is not published.
        </section>
      )}
    </>
  );
}

const pct = (v: number | null | undefined) => (v === null || v === undefined ? "n/a" : `${v.toFixed(1)}%`);
const SCOPE_LABEL: Record<string, string> = {
  production: "Production code",
  test: "Test code",
  vendored: "Vendored / generated",
  combined: "All code",
};

function ScopeRows({ blocks, showMacro, lead }: { blocks: Partial<Record<string, CallScope>>; showMacro: boolean; lead?: string }) {
  return (
    <>
      {(["production", "test", "vendored", "combined"] as const).map((k) => {
        const b = blocks[k];
        if (!b || b.sites === 0) return null;
        return (
          <tr key={`${lead ?? ""}${k}`} className="border-b border-slate-800 text-slate-300">
            <th scope="row" className="py-2 pr-4 text-left font-medium text-slate-200">
              {lead ? `${lead} · ` : ""}
              {SCOPE_LABEL[k]}
            </th>
            <td className="py-2 pr-4 text-right">{b.sites.toLocaleString()}</td>
            <td className="py-2 pr-4 text-right">{b.resolved.toLocaleString()}</td>
            <td className="py-2 pr-4 text-right">{b.external.toLocaleString()}</td>
            <td className="py-2 pr-4 text-right">{b.ambiguous.toLocaleString()}</td>
            <td className="py-2 pr-4 text-right">{b.unresolved.toLocaleString()}</td>
            <td className="py-2 pr-4 text-right">{b.dynamic.toLocaleString()}</td>
            {showMacro ? <td className="py-2 pr-4 text-right">{b.macro.toLocaleString()}</td> : null}
            <td className="py-2 pr-4 text-right font-semibold text-white">{pct(b.resolutionPct)}</td>
            <td className="py-2 pr-4 text-right">{pct(b.coveragePct)}</td>
          </tr>
        );
      })}
    </>
  );
}

function ScopeTable({ children, showMacro, caption }: { children: ReactNode; showMacro: boolean; caption: string }) {
  return (
    <ScrollX label={caption}>
      <table className="w-full min-w-[640px] text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="border-b border-slate-700 text-slate-400">
            <th scope="col" className="py-2 pr-4 text-left font-medium">Scope</th>
            <th scope="col" className="py-2 pr-4 text-right font-medium">Call sites</th>
            <th scope="col" className="py-2 pr-4 text-right font-medium">Resolved</th>
            <th scope="col" className="py-2 pr-4 text-right font-medium">Libraries</th>
            <th scope="col" className="py-2 pr-4 text-right font-medium">Ambiguous</th>
            <th scope="col" className="py-2 pr-4 text-right font-medium">Unresolved</th>
            <th scope="col" className="py-2 pr-4 text-right font-medium">Run time</th>
            {showMacro ? <th scope="col" className="py-2 pr-4 text-right font-medium">Macro</th> : null}
            <th scope="col" className="py-2 pr-4 text-right font-medium">Resolution</th>
            <th scope="col" className="py-2 pr-4 text-right font-medium">Coverage</th>
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </ScrollX>
  );
}

// The call numbers by scope, per language when there are several, and what the macro invocations hide.
function CallScopes({ demo }: { demo: Demo }) {
  const h = demo.headline;
  const scopes = h.scopes ?? {};
  const showMacro = Object.values(scopes).some((s) => (s?.macro ?? 0) > 0);
  const langs = h.byLanguage ?? [];
  const macros = Object.entries(h.macroInvocations ?? {});
  const vendored = scopes.vendored;
  return (
    <section aria-label="Call resolution" className="mb-8 rounded-xl border border-slate-700/60 bg-slate-800/60 p-5">
      <h3 className="mb-1 text-base font-semibold text-white">
        Call resolution <span className="font-normal text-slate-400">({(scopes.combined?.sites ?? h.callSites).toLocaleString()} call sites)</span>
      </h3>
      <p className="mb-3 text-sm text-slate-400">
        Production code is the headline. Tests resolve differently and are shown apart, so a test-heavy repository does not move the
        number that describes its application code.
      </p>
      <ScopeTable showMacro={showMacro} caption="Call resolution by scope">
        <ScopeRows blocks={scopes} showMacro={showMacro} />
      </ScopeTable>
      {langs.length > 1 ? (
        <>
          <h4 className="mb-2 mt-6 text-sm font-semibold text-slate-100">By language</h4>
          <ScopeTable showMacro={showMacro} caption="Call resolution by language">
            {langs.map((l) => (
              <ScopeRows
                key={l.language}
                lead={l.language.replace(/_/g, " ")}
                showMacro={showMacro}
                blocks={{ production: l.production, test: l.test, vendored: l.vendored }}
              />
            ))}
          </ScopeTable>
        </>
      ) : null}
      {vendored ? (
        <p className="mt-3 text-xs text-slate-400">
          Vendored / generated: code the repository carries but did not write (a vendor directory, a distributed library, a generated
          file), kept out of both production and test.
        </p>
      ) : null}
      {macros.length > 0 ? (
        <div className="mt-4 rounded-lg border border-slate-700/60 bg-slate-900/50 p-4 text-sm text-slate-300">
          <div className="mb-1 font-medium text-slate-100">Macro invocations are not analyzed</div>
          {macros.map(([lang, m]) => (
            <p key={lang} className="mb-1">
              {m.invocations.toLocaleString()} calls are invocations of macros the repository defines ({lang.replace(/_/g, " ")}). A macro is expanded
              by the preprocessor, so there is no function to resolve it to: it counts against coverage and not against the resolution
              rate. {m.plain.toLocaleString()} of them are of macros that call no function ({" "}constants, casts, control flow).{" "}
              {m.hides_calls.toLocaleString()} are of macros whose body calls functions, and those calls are not seen from the invocation
              site{m.top_hiding_macros.length ? ": " : "."}
              {m.top_hiding_macros.slice(0, 5).map((t, i) => (
                <span key={t.macro}>
                  {i ? ", " : ""}
                  <code className="rounded bg-slate-900/70 px-1 py-0.5 font-mono text-[0.85em] text-slate-200">{t.macro}</code> ({t.invocations})
                </span>
              ))}
              {m.top_hiding_macros.length ? "." : null}
            </p>
          ))}
        </div>
      ) : null}
      <p className="mt-3 text-xs text-slate-400">
        <strong className="font-medium text-slate-300">Resolution</strong> = resolved ÷ (resolved + ambiguous + unresolved): of the calls the
        analysis can settle, the share it did. Calls to libraries cannot reach this repository and are left out, as are calls decided at run
        time (a callback or a function stored in data) and macro invocations. <strong className="font-medium text-slate-300">Coverage</strong>{" "}
        = resolved ÷ (those three added back): the share of every call that might reach repository code that carries an edge.
      </p>
    </section>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <div className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-400">{label}</div>
      <div className="text-slate-200">{children}</div>
    </div>
  );
}

function Big({ value, label }: { value: string; label: string }) {
  return (
    <div className="rounded-xl border border-slate-700/60 bg-slate-800/60 p-6">
      <div className="mb-1 text-3xl font-bold text-white">{value}</div>
      <div className="text-sm text-slate-400">{label}</div>
    </div>
  );
}

function DownloadCard({
  title,
  detail,
  note,
  href,
  icon,
}: {
  title: string;
  detail: string;
  note: string;
  href: string;
  icon?: "zip";
}) {
  return (
    <a href={href} download className="flex flex-col rounded-xl border border-slate-700/60 bg-slate-900/50 p-5 transition hover:border-emerald-500/50">
      <div className="mb-1 flex items-center gap-2 font-semibold text-white">
        {icon === "zip" ? <FileArchive className="h-4 w-4" /> : <Download className="h-4 w-4" />}
        {title}
      </div>
      <div className="mb-2 text-sm text-slate-300">{detail}</div>
      <div className="text-xs text-slate-400">{note}</div>
    </a>
  );
}
