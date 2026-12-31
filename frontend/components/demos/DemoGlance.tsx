// SPDX-License-Identifier: AGPL-3.0-only
// components/demos/DemoGlance.tsx — "At a glance": the pictures of a demo's analysis (call resolution, lines of code by
// folder, the most depended-on files, the largest import cycle when it is small enough to draw).
// They are the home page slideshow's drawings, built from the same bundle by the same code
// (dev/le01/website/make_demo_visuals.py), so a number here cannot disagree with the home page.
import { SlideArt } from "@/components/home/SlideArt";
import { DEMO_VISUALS } from "@/lib/demoVisuals.generated";

export function DemoGlance({ demoId }: { demoId: string }) {
  const visuals = DEMO_VISUALS[demoId];
  if (!visuals || visuals.length === 0) return null;
  return (
    <section aria-labelledby="glance-title" className="mb-8">
      <h3 id="glance-title" className="mb-1 text-xl font-semibold text-white">
        At a glance
      </h3>
      <p className="mb-4 text-sm text-slate-400">Drawn from this analysis&apos;s bundle. The tables below give every number.</p>
      <div className="grid gap-4 md:grid-cols-2">
        {visuals.map((v) => (
          <figure key={v.kind} className="m-0 min-w-0 rounded-xl border border-slate-700/60 bg-slate-800/60 p-4">
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2">
              <SlideArt slide={v} />
            </div>
            <figcaption className="mt-3 space-y-1 [overflow-wrap:anywhere]">
              <p className="text-sm font-semibold text-slate-50">{v.title}</p>
              <p className="text-xs leading-relaxed text-slate-400">{v.caption}</p>
            </figcaption>
          </figure>
        ))}
      </div>
    </section>
  );
}
