// SPDX-License-Identifier: AGPL-3.0-only
// components/ThemeToggle.tsx — System / Light / Dark. Three buttons in one group; the pressed one is the visitor's choice.
// `compact` shows icons only (the names stay for screen readers), for the nav and the account menu.
"use client";

import { Monitor, Moon, Sun } from "lucide-react";
import { useSyncExternalStore } from "react";

import { type ThemePreference, readPreference, setPreference, subscribe } from "@/lib/theme";

const OPTIONS: { value: ThemePreference; label: string; Icon: typeof Sun }[] = [
  { value: "system", label: "System", Icon: Monitor },
  { value: "light", label: "Light", Icon: Sun },
  { value: "dark", label: "Dark", Icon: Moon },
];

export function ThemeToggle({ compact = false, className = "" }: { compact?: boolean; className?: string }) {
  // "system" on the server and until hydration: the same markup both times
  const preference = useSyncExternalStore(subscribe, readPreference, () => "system" as ThemePreference);
  return (
    <div role="group" aria-label="Color theme" className={`inline-flex items-center gap-0.5 rounded-lg border border-slate-700 bg-slate-900/60 p-0.5 ${className}`}>
      {OPTIONS.map(({ value, label, Icon }) => {
        const on = preference === value;
        return (
          <button
            key={value}
            type="button"
            aria-pressed={on}
            title={compact ? label : undefined}
            onClick={() => setPreference(value)}
            className={`inline-flex items-center gap-1.5 rounded-md text-xs font-medium focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-emerald-400 ${
              compact ? "h-8 w-8 justify-center" : "min-h-8 px-2.5"
            } ${on ? "bg-slate-700 text-slate-50" : "text-slate-400 hover:text-slate-100"}`}
          >
            <Icon aria-hidden className="h-4 w-4" />
            <span className={compact ? "sr-only" : ""}>{label}</span>
          </button>
        );
      })}
    </div>
  );
}
