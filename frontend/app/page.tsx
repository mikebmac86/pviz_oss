// SPDX-License-Identifier: AGPL-3.0-only
// app/page.tsx
// Landing page. The bundles are deterministic exports for the user's own tools; PViz runs no hosted LLM.

import Link from "next/link";
import {
  Network,
  Layers,
  BarChart3,
  AlertTriangle,
  MessageSquare,
  Download,
  ArrowRight,
  Zap,
  Scissors,
  Workflow,
} from "lucide-react";
import { HeroSlides } from "@/components/home/HeroSlides";
import { SiteNav } from "@/components/SiteNav";
import { HERO_SLIDES } from "@/lib/heroSlides.generated";
import { SiteFooter } from "@/components/layout/SiteFooter";

const TITLE = "PViz: structural analysis of code repositories";
const DESCRIPTION =
  "Analyze a GitHub, GitLab or Bitbucket repository into a structural bundle: dependencies, cycles, calls and routes. Free, with JSON download and focused slices.";

// A page's openGraph and twitter objects replace the layout's whole, so they are restated here.
export const metadata = {
  title: { absolute: TITLE },
  description: DESCRIPTION,
  alternates: { canonical: "/" },
  openGraph: { type: "website", locale: "en_US", url: "/", siteName: "PViz", title: TITLE, description: DESCRIPTION },
  twitter: { card: "summary_large_image", title: TITLE, description: DESCRIPTION },
};

export default function LandingPage() {

  return (
    <div className="min-h-screen bg-slate-950 text-slate-50">
      <SiteNav />

      <main id="main" tabIndex={-1} className="outline-none">

      {/* Hero Section */}
      <section className="relative overflow-hidden">
        <div className="absolute inset-0 bg-gradient-to-b from-slate-900 via-slate-900 to-slate-800/60" />

        {/* Subtle grid background */}
        <div
          className="absolute inset-0 opacity-[0.04]"
          style={{
            backgroundImage:
              "linear-gradient(rgba(255,255,255,0.1) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.1) 1px, transparent 1px)",
            backgroundSize: "48px 48px",
          }}
        />

        <div className="relative mx-auto max-w-7xl px-6 py-20 md:py-32">
          <div className="mx-auto grid max-w-7xl grid-cols-1 gap-12 lg:grid-cols-[minmax(0,1fr)_minmax(0,460px)]">
            {/* Hero Content */}
            <div className="order-1 text-center lg:text-left">
              <div className="mb-6 inline-flex items-center gap-2 rounded-full border border-emerald-700/50 bg-emerald-950/30 px-4 py-1.5">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                <span className="text-sm text-emerald-300">Static analysis · 14 languages</span>
              </div>

              {/* H1 */}
              <h1 className="mb-6 text-4xl font-bold leading-tight tracking-tight md:text-6xl">
                Give your AI the <span className="text-emerald-400">structure of your codebase</span>
              </h1>

              <p className="mb-10 max-w-xl text-xl leading-relaxed text-slate-300 lg:mx-0 mx-auto">
                PViz analyzes a GitHub, GitLab or Bitbucket repository and produces a bundle of its dependencies, cycles and calls, plus small
                slices you can paste into any assistant.
              </p>

              {/* CTA Buttons */}
              <div className="flex flex-col items-center justify-center gap-4 sm:flex-row lg:justify-start mb-10">
                <Link
                  href="/signup"
                  className="group w-full rounded-lg bg-emerald-600 px-8 py-3.5 text-base font-medium text-slate-950 transition-colors hover:bg-emerald-500 sm:w-auto flex items-center justify-center gap-2"
                >
                  Analyze your repo free
                  <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
                </Link>
                <Link
                  href="/demos"
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-8 py-3.5 text-base font-medium text-slate-200 transition-colors hover:bg-slate-800 sm:w-auto text-center"
                >
                  See real analyses
                </Link>
              </div>

              {/* Social proof strip */}
              <div className="mx-auto flex w-fit flex-col items-start gap-2 text-sm text-slate-400 sm:mx-0 sm:w-auto sm:flex-row sm:flex-wrap sm:items-center sm:justify-center sm:gap-6 lg:justify-start">
                <span className="flex items-center gap-1.5">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                  Free with an account
                </span>
                <span className="flex items-center gap-1.5">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                  Public and private repositories
                </span>
                <span className="flex items-center gap-1.5">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                  Readable JSON you can download
                </span>
              </div>
            </div>

            {/* Slideshow: real analyses */}
            <div className="order-2 mx-auto w-full max-w-lg lg:mx-0 lg:max-w-none">
              <HeroSlides slides={HERO_SLIDES} />
              <p className="mt-3 text-xs leading-relaxed text-slate-400">
                Every number comes from a real analysis of an open-source repository. This is static analysis: calls it
                cannot resolve are counted and reported, not guessed.
              </p>
            </div>
          </div>

          {/* Languages */}
          <p className="mx-auto mt-14 max-w-4xl text-center text-sm leading-relaxed text-slate-400 lg:mx-0 lg:text-left">
            <span className="font-medium text-slate-300">Languages: </span>
            Python · TypeScript · JavaScript · Go · Java · Kotlin · Rust · Ruby · C# · PHP · C and C++ (read without
            building the project) · Swift and Scala (from their syntax).
          </p>
        </div>
      </section>

      {/* Problem → Solution Bridge */}
      <section className="border-y border-slate-700/40 bg-slate-800/30">
        <div className="mx-auto max-w-7xl px-6 py-14">
          <div className="grid gap-8 md:grid-cols-3 text-center">
            <div className="space-y-2">
              <div className="text-3xl font-bold text-slate-200">The problem</div>
              <p className="text-slate-400 leading-relaxed">
                Large codebases exceed LLM context limits. You paste partial
                files, get partial answers, and make decisions based on
                incomplete context.
              </p>
            </div>
            <div className="flex items-center justify-center">
              <div className="hidden md:flex flex-col items-center gap-2">
                <Zap className="h-8 w-8 text-emerald-400" />
                <div className="h-px w-16 bg-emerald-400/40" />
              </div>
            </div>
            <div className="space-y-2">
              <div className="text-3xl font-bold text-emerald-400">The fix</div>
              <p className="text-slate-400 leading-relaxed">
                PViz generates a structural bundle of the repository — architecture,
                dependencies, metrics, and focused slices — so an assistant can
                work from the codebase&apos;s structure rather than from fragments.
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* Features Grid */}
      <section id="features" className="mx-auto max-w-7xl px-6 py-20">
        <div className="mb-16 text-center">
          <h2 className="mb-4 text-3xl font-bold tracking-tight md:text-4xl">
            Structure you can bring to your own tools
          </h2>
          <p className="mx-auto max-w-2xl text-lg text-slate-400">
            PViz generates a structural analysis bundle and focused slices you
            can bring to your own tools, to orient yourself, assess risk and
            plan changes. Results come from static analysis: verify important
            conclusions.
          </p>
        </div>

        <div className="grid gap-8 md:grid-cols-2 lg:grid-cols-3">
          {[
            {
              icon: <Network className="h-6 w-6 text-blue-400" />,
              title: "Dependency Graph",
              desc: "Build a graph of a repository's files, packages, and dependencies to understand its architecture at a glance.",
            },
            {
              icon: <Layers className="h-6 w-6 text-purple-400" />,
              title: "Zones & Grouping",
              desc: "Group files into package-level zones and see the busiest links between them.",
            },
            {
              icon: <BarChart3 className="h-6 w-6 text-green-400" />,
              title: "Language & SLOC Metrics",
              desc: "Get a clear breakdown of code size by language, directory, and hotspots to prioritize attention.",
            },
            {
              icon: <AlertTriangle className="h-6 w-6 text-amber-400" />,
              title: "Cycles & Risk Signals",
              desc: "Identify dependency cycles and high-coupling areas, with coupling per directory, and check the code against your own architecture rules in .pviz/rules.yml.",
            },
            {
              icon: <Workflow className="h-6 w-6 text-teal-400" />,
              title: "Calls & Framework Structure",
              desc: "See which functions call which, routes, handlers and hooks registered through frameworks such as Flask, Rails, Next.js and Ktor, and the HTTP, gRPC, queue and background-job links between services, where static analysis can resolve them.",
            },
            {
              icon: <Scissors className="h-6 w-6 text-rose-400" />,
              title: "Sliced Outputs",
              desc: "Break large analysis bundles into focused artifacts: nodes, edges, cycles, directories, tests, hubs, entry points, blast radius, symbols, frameworks, call diagnostics and affected tests.",
            },
            {
              icon: <Download className="h-6 w-6 text-indigo-400" />,
              title: "LLM-Ready Bundle Export",
              desc: "Download whole-repository bundles or focused slices and give them to the assistant or tool you already use, or browse a bundle and compare two analyses in the explorer. Downloads are available for a limited time.",
            },
            {
              icon: <MessageSquare className="h-6 w-6 text-cyan-400" />,
              title: "Free With an Account",
              desc: "Analyze GitHub, GitLab.com and Bitbucket Cloud repositories, public or private, at no cost. Each account has fair-use limits on analyses, slices and repository size, shown on your usage page.",
            },
          ].map((f) => (
            <div
              key={f.title}
              className="rounded-xl bg-slate-800/60 p-6 shadow-sm transition-colors hover:bg-slate-800/80"
            >
              <div className="mb-3 flex items-center gap-3">
                {f.icon}
                <h3 className="text-lg font-semibold">{f.title}</h3>
              </div>
              <p className="text-slate-400">{f.desc}</p>
            </div>
          ))}
        </div>
      </section>

      {/* CTA Banner */}
      <section className="mx-auto max-w-7xl px-6 pb-20">
        <div className="relative overflow-hidden rounded-2xl border border-emerald-800/40 bg-emerald-950/20 px-8 py-12 text-center">
          <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-emerald-500/40 to-transparent" />
          <h2 className="mb-3 text-2xl font-bold md:text-3xl">
            See what PViz finds in a real codebase
          </h2>
          <p className="mb-8 text-slate-400 max-w-lg mx-auto">
            Browse our FastAPI longitudinal analysis — 9 versions, full
            dependency graphs, and architectural metrics generated by PViz.
          </p>
          <div className="flex flex-col sm:flex-row gap-4 justify-center">
            <Link
              href="/showcase/2026-02-fastapi-progression"
              className="rounded-lg border border-emerald-700/60 bg-emerald-900/40 px-6 py-3 text-sm font-medium text-emerald-300 transition-colors hover:bg-emerald-900/60"
            >
              View FastAPI showcase
            </Link>
            <Link
              href="/signup"
              className="rounded-lg bg-emerald-600 px-6 py-3 text-sm font-medium text-slate-950 transition-colors hover:bg-emerald-500"
            >
              Analyze your repo free
            </Link>
          </div>
        </div>
      </section>

      </main>

      <SiteFooter className="mt-4" />
    </div>
  );
}