// SPDX-License-Identifier: AGPL-3.0-only
// components/demos/DemosShell.tsx
import Link from "next/link";
import { SiteNav } from "@/components/SiteNav";
import { ArrowLeft, FolderGit2 } from "lucide-react";
import type { ReactNode } from "react";
import { DEMOS, ANALYSIS_DATE, type Demo } from "@/lib/demos";
import { SiteFooter } from "@/components/layout/SiteFooter";

const EXTERNAL_DEMOS = DEMOS.filter((d) => d.githubUrl);
const EXTERNAL_LANGUAGES = new Set(EXTERNAL_DEMOS.map((d) => d.language));

export function DemosShell({
  children,
  title = `Code Analysis Demos (analyzed ${ANALYSIS_DATE})`,
  subtitle = (
    <>
      {EXTERNAL_DEMOS.length} open-source repositories in {EXTERNAL_LANGUAGES.size} languages, pinned to a recorded
      commit, plus a metrics-only analysis of the full PViz product.
    </>
  ),
  demoCount,
  countLabel = "Repositories",
  activeDemo,
}: {
  children: ReactNode;
  title?: string;
  subtitle?: ReactNode;
  /** The count shown beside the title; omit it on a page about a single analysis. */
  demoCount?: number;
  countLabel?: string;
  activeDemo?: Demo | null;
}) {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-50">
      {/* Navigation */}
      <SiteNav />

      {/* Header */}
      <header className="border-b border-slate-700/60 bg-slate-900/60 backdrop-blur-sm">
        <div className="mx-auto max-w-7xl px-6 py-12">
          <div className="mb-6">
            <Link
              href="/"
              className="mb-6 inline-flex items-center gap-2 text-slate-400 transition-colors hover:text-emerald-400"
            >
              <ArrowLeft className="h-4 w-4" />
              Back to Home
            </Link>
          </div>

          <div className="flex items-center justify-between gap-8">
            <div>
              <div className="mb-4 inline-flex items-center gap-2 rounded-full border border-emerald-800/60 bg-emerald-950/30 px-4 py-1.5">
                <div className="h-2 w-2 animate-pulse rounded-full bg-emerald-400" />
                <span className="text-sm text-emerald-300">Real open-source codebases, pinned to a commit</span>
              </div>

              <h1 className="mb-3 text-4xl font-bold tracking-tight text-white md:text-5xl">
                {title}
              </h1>
              <p className="text-xl text-slate-300">{subtitle}</p>

              {activeDemo?.githubUrl && (
                <div className="mt-6">
                  <a
                    href={activeDemo.githubUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-2 text-emerald-400 hover:text-emerald-300 transition-colors"
                  >
                    <FolderGit2 className="h-4 w-4" />
                    <span>View on GitHub</span>
                  </a>
                </div>
              )}
            </div>

            {demoCount !== undefined ? (
              <div className="hidden text-right md:block">
                <div className="mb-1 text-sm text-slate-400">{countLabel}</div>
                <div className="text-3xl font-bold text-white">{demoCount}</div>
              </div>
            ) : null}
          </div>
        </div>
      </header>

      {children}

      <SiteFooter className="mt-20" />
    </div>
  );
}