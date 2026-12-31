// SPDX-License-Identifier: AGPL-3.0-only
// components/about/AboutContent.tsx — the About page body, shared by /about and the
// signed-in /dashboard/about (PVIZ-RELAUNCH-009: the signed-in copy had drifted into unsupported claims).
import Link from "next/link";
import { OPEN_SOURCE_REPO_URL } from "@/lib/openSource";

function Card({ title, subtitle, children }: {
  title: string;
  subtitle?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="rounded-2xl bg-slate-800/60 p-6 shadow-sm ring-1 ring-slate-700/40">
      <div className="mb-4">
        <h2 className="text-lg font-semibold text-slate-50">{title}</h2>
        {subtitle ? <p className="mt-1 text-sm text-slate-400">{subtitle}</p> : null}
      </div>
      {children}
    </div>
  );
}

function Bullet({ text }: { text: string }) {
  return (
    <li className="flex gap-2 text-sm text-slate-300">
      <span className="mt-0.5 inline-flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-full bg-emerald-600/15 text-emerald-300 ring-1 ring-emerald-500/20">✓</span>
      <span>{text}</span>
    </li>
  );
}

function Cross({ text }: { text: string }) {
  return (
    <li className="flex gap-2 text-sm text-slate-400">
      <span className="mt-0.5 inline-flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-full bg-slate-700/40 text-slate-400 ring-1 ring-slate-600/20">✕</span>
      <span>{text}</span>
    </li>
  );
}

export function AboutContent({ inApp = false }: { inApp?: boolean }) {
  return (
    <>
      {/* Header */}
      <header className="relative overflow-hidden">
        <div className="absolute inset-0 bg-gradient-to-b from-slate-900 via-slate-900 to-slate-800/60" />
        <div className="absolute -top-40 left-1/2 h-[520px] w-[920px] -translate-x-1/2 rounded-full bg-emerald-500/10 blur-3xl" />
        <div className="relative mx-auto max-w-7xl px-6 py-16 md:py-20">
          <div className="max-w-3xl">
            <div className="mb-6 inline-flex items-center gap-2 rounded-full border border-emerald-800/60 bg-emerald-950/30 px-4 py-1.5">
              <span className="h-2 w-2 rounded-full bg-emerald-400" />
              <span className="text-sm text-emerald-300">Why PViz exists</span>
            </div>

            <h1 className="text-4xl md:text-5xl font-bold tracking-tight leading-tight">
              Built because large codebases became{" "}
              <span className="text-emerald-400">impossible to reason about</span>
            </h1>

            <p className="mt-6 text-lg text-slate-300 leading-relaxed">
              PViz analyzes a GitHub, GitLab or Bitbucket repository and produces structural artifacts — dependency graphs,
              coupling signals, entry points, and architectural groupings — so you can understand the shape of a
              codebase before you get lost in the details.
            </p>

            {/* LLM angle — reframed around user benefit */}
            <div className="mt-6 rounded-xl border border-emerald-800/40 bg-emerald-950/20 px-5 py-4">
              <p className="text-sm text-slate-300 leading-relaxed">
                <span className="font-semibold text-emerald-400">Built for LLM-assisted development.</span>{" "}
                PViz bundles and focused slices describe a repository&apos;s structure in a compact JSON format you
                can give to an AI assistant, so it works from the architecture rather than from whatever fragments
                happened to be in context. A full bundle of a large repository can still exceed a model&apos;s
                context window; slices are smaller.
              </p>
            </div>

            <p className="mt-4 text-sm text-slate-400">
              PViz focuses on structure. Interpretation and engineering judgment stay with you.
            </p>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-6 py-14 space-y-14">

        {/* Problem / Solution */}
        <section className="grid lg:grid-cols-2 gap-8">
          <Card
            title="What problem PViz is solving"
            subtitle="Large codebases become hard to reason about because structure is implicit"
          >
            <p className="text-sm text-slate-300 leading-relaxed">
              Most onboarding approaches operate at the wrong level: reading files sequentially, grepping for
              symbols, asking teammates, or pasting snippets into AI. You accumulate details without first
              establishing context — where the complexity lives, what depends on what, and where execution begins.
            </p>
            <p className="mt-4 text-sm text-slate-300 leading-relaxed">
              PViz extracts structural signals directly from the repository to restore orientation: central vs
              peripheral modules, dependency paths, coupling hotspots, and cycles.
            </p>
            <p className="mt-4 text-sm text-slate-300 leading-relaxed">
              The same problem applies when using LLMs for code work. Pasting fragments gets you fragment-level
              answers — confident, plausible, and often wrong. A structural bundle gives the assistant the shape of
              the whole repository to work from; checking its answers is still up to you.
            </p>
          </Card>

          <Card
            title="What PViz does (and does not do)"
            subtitle="Narrow scope by design"
          >
            <div className="grid sm:grid-cols-2 gap-6">
              <div>
                <div className="text-sm font-semibold text-slate-100 mb-2">It does</div>
                <ul className="space-y-2">
                  <Bullet text="Map dependency relationships" />
                  <Bullet text="Surface coupling hotspots" />
                  <Bullet text="Detect circular dependencies" />
                  <Bullet text="Identify entry points" />
                  <Bullet text="Group code into zones" />
                  <Bullet text="Export JSON bundles and focused slices" />
                </ul>
              </div>
              <div>
                <div className="text-sm font-semibold text-slate-100 mb-2">It does not</div>
                <ul className="space-y-2">
                  <Cross text="Infer business intent" />
                  <Cross text="Explain domain logic" />
                  <Cross text="Write documentation for you" />
                  <Cross text="Claim architectural correctness" />
                  <Cross text="Replace engineering judgment" />
                  <Cross text="Guess missing context" />
                </ul>
              </div>
            </div>
            <p className="mt-5 text-sm text-slate-400 leading-relaxed">
              PViz produces evidence about structure. How you act on it is intentionally left to you.
            </p>
          </Card>
        </section>

        {/* Who */}
        <section>
          <Card title="Who built it">
            <div className="space-y-4 text-sm text-slate-300 leading-relaxed">
              <p>PViz was built by a solo builder who is not a programmer by trade.</p>
              <p>
                It started with a one-time problem: dealing with a program that got large enough that normal
                &quot;read files and figure it out&quot; approaches stopped working. The issue wasn&apos;t syntax or missing
                documentation — it was not having a reliable way to see how the system fit together.
              </p>
              <p>
                AI tools were used heavily during development, and PViz is designed for AI-assisted analysis as
                well: its artifacts give an assistant the repository&apos;s structure to work from, instead of
                whatever fragments you happened to paste in.
              </p>
              <p className="text-slate-400">
                The guiding principle has been consistent: make implicit structure explicit, then let
                understanding follow.
              </p>
              <p>
                PViz is free software under the AGPL-3.0. The source for the analyzer, the API and this site is{" "}
                <a
                  href={OPEN_SOURCE_REPO_URL}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-emerald-300 underline underline-offset-4 hover:no-underline"
                >
                  on GitHub
                </a>
                ; bug reports and fixes are welcome.
              </p>
            </div>
          </Card>
        </section>

        {/* Intended use + Privacy */}
        <section className="grid lg:grid-cols-2 gap-8">
          <Card title="Intended use" subtitle="Where PViz tends to help the most">
            <ul className="space-y-2">
              <Bullet text="Giving an AI assistant the structure of a repository, not just fragments" />
              <Bullet text="Joining a new team or inheriting a legacy system" />
              <Bullet text="Evaluating open-source projects or third-party libraries" />
              <Bullet text="Planning refactors and understanding change impact" />
              <Bullet text="Identifying coupling hotspots and circular dependencies" />
            </ul>
          </Card>

          <Card title="Privacy and safety" subtitle="Designed to minimize risk when analyzing code">
            <ul className="space-y-2">
              <Bullet text="Repository clones are temporary and removed after analysis" />
              <Bullet text="A private repository uses an access token you provide, only for that analysis: encrypted, short-lived, never stored in our database or logs" />
              <Bullet text="Artifacts are generated per job and per user" />
              <Bullet text="No cross-user sharing of repositories or outputs" />
            </ul>
            <p className="mt-4 text-sm text-slate-400 leading-relaxed">
              Review the privacy and terms pages for how account and analysis data are handled, including how the
              access token of a private repository is treated.
            </p>
          </Card>
        </section>

        {/* CTA */}
        <section className="rounded-2xl bg-slate-800/50 p-8 ring-1 ring-slate-700/40">
          <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-6">
            <div>
              <h2 className="text-xl font-semibold">Want the map before you dive into the code?</h2>
              <p className="mt-2 text-sm text-slate-300 leading-relaxed max-w-2xl">
                See what PViz found in the FastAPI codebase across 9 versions — dependency graphs, coupling
                signals, and architectural metrics — then try it on your own repo.
              </p>
            </div>
            <div className="flex flex-col sm:flex-row items-center gap-3 flex-shrink-0">
              <Link
                href={inApp ? "/jobs/new" : "/signup"}
                className="w-full sm:w-auto rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-emerald-500 transition-colors text-center"
              >
                {inApp ? "Start an analysis" : "Start for free"}
              </Link>
              <Link
                href="/showcase/2026-02-fastapi-progression"
                className="w-full sm:w-auto rounded-lg border border-slate-700 bg-slate-900 px-4 py-2 text-sm font-medium text-slate-200 hover:bg-slate-800 transition-colors text-center"
              >
                See a real analysis →
              </Link>
            </div>
          </div>
        </section>
      </div>
    </>
  );
}
