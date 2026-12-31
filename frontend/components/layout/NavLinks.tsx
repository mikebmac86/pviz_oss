// SPDX-License-Identifier: AGPL-3.0-only
// components/layout/NavLinks.tsx — the app's nav list (shared by the sidebar and the drawer).
"use client";

import clsx from "clsx";
import Link from "next/link";
import { APP_NAV, activeHref } from "./navItems";

export function NavLinks({ pathname, onNavigate }: { pathname: string; onNavigate?: () => void }) {
  const current = activeHref(pathname);
  return (
    <ul className="space-y-1">
      {APP_NAV.map((item) => {
        const active = item.href === current;
        const Icon = item.icon;
        return (
          <li key={item.href}>
            <Link
              href={item.href}
              onClick={onNavigate}
              aria-current={active ? "page" : undefined}
              className={clsx(
                "flex min-h-11 items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors border",
                "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400",
                active
                  ? "bg-emerald-900/30 text-emerald-200 border-emerald-700/50"
                  : "text-slate-300 hover:bg-slate-800/70 hover:text-emerald-200 border-transparent",
              )}
            >
              <Icon aria-hidden className={clsx("h-5 w-5 shrink-0", active ? "text-emerald-400" : "text-slate-400")} />
              {item.label}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}
