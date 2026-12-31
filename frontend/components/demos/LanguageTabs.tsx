// SPDX-License-Identifier: AGPL-3.0-only
// components/demos/LanguageTabs.tsx
import Link from "next/link";
import { ScrollX } from "@/components/ui/ScrollX";
import { DEMOS, LANGUAGE_GROUPS } from "@/lib/demos";

export function LanguageTabs({ activeDemoId }: { activeDemoId?: string }) {
  return (
    <div className="sticky top-0 z-10 border-b border-slate-700/60 bg-slate-900/30 backdrop-blur-sm">
      <div className="mx-auto max-w-7xl px-6">
        <ScrollX label="Languages">
          <div className="flex gap-1">
          {Object.entries(LANGUAGE_GROUPS).map(([language, demoIds]) => {
            const demoId = demoIds[0];
            const demoInfo = DEMOS.find((d) => d.id === demoId)!;
            const isActive = activeDemoId === demoId;

            return (
              <Link
                key={demoId}
                href={`/demos/${demoId}`}
                className={[
                  "whitespace-nowrap px-4 py-4 font-medium transition-all",
                  isActive
                    ? "border-b-2 border-emerald-400 bg-slate-800/50 text-white"
                    : "text-slate-400 hover:bg-slate-800/30 hover:text-slate-200",
                ].join(" ")}
              >
                <div className="flex items-center gap-2">
                  <span>{language}</span>
                  <span className="hidden text-xs 2xl:inline">({demoInfo.name})</span>
                </div>
              </Link>
            );
          })}
          </div>
        </ScrollX>
      </div>
    </div>
  );
}
