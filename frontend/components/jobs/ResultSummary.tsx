// SPDX-License-Identifier: AGPL-3.0-only
// components/jobs/ResultSummary.tsx — what a completed analysis found, before any download: import cycles and where
// the calls went (the same drawing as the demo pages). Size is not repeated: the job's header already shows files and lines. Read from the job's `summary`; nothing is fetched.
import { SlideArt } from "@/components/home/SlideArt";
import type { Job } from "@/lib/api/jobs";
import { cyclesText, resolutionSlide } from "@/lib/jobSummary";

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/40 p-3">
      <dt className="text-xs text-slate-400">{label}</dt>
      <dd className="mt-1 text-base font-semibold text-slate-50">{value}</dd>
    </div>
  );
}

export function ResultSummary({ job }: { job: Job }) {
  const s = job.summary;
  if (job.status !== "completed" || !s) return null;
  const cycles = cyclesText(s.cycles);
  const slide = resolutionSlide(job);
  if (!cycles && !slide) return null;
  return (
    <section aria-labelledby="found-title" className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6">
      <h3 id="found-title" className="text-lg font-semibold text-slate-100">
        What was found
      </h3>
      <div className="mt-4 grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <dl className="grid grid-cols-2 gap-3 self-start lg:grid-cols-1">
          {cycles ? <Stat label="Import cycles" value={cycles} /> : null}
        </dl>
        {slide ? (
          <figure className="m-0 min-w-0">
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2">
              <SlideArt slide={slide} />
            </div>
            <figcaption className="mt-2 text-xs leading-relaxed text-slate-400 [overflow-wrap:anywhere]">{slide.caption}</figcaption>
          </figure>
        ) : (
          <p className="text-sm text-slate-400">No call in this analysis could be traced into the repository&apos;s own code.</p>
        )}
      </div>
    </section>
  );
}
