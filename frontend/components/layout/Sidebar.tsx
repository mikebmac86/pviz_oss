// SPDX-License-Identifier: AGPL-3.0-only
// components/layout/Sidebar.tsx — desktop navigation (lg and up; the drawer serves smaller screens).
"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { NavLinks } from "./NavLinks";
import { APP_FOOTER_LINKS } from "./navItems";
import { PVizMark } from "@/components/PVizMark";
import { SourceLink } from "./SourceLink";

export default function Sidebar() {
  const pathname = usePathname();
  return (
    <aside className="hidden lg:flex lg:flex-col w-60 shrink-0 border-r border-slate-800 bg-slate-900/50">
      <div className="flex items-center h-16 px-5 border-b border-slate-800">
        <Brand />
      </div>
      <nav aria-label="Main" className="flex-1 px-3 py-5">
        <NavLinks pathname={pathname} />
      </nav>
      <FooterLinks />
    </aside>
  );
}

export function Brand({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <Link href="/dashboard" onClick={onNavigate} className="flex items-center gap-2 group rounded-md focus-visible:outline-2 focus-visible:outline-emerald-400">
      <PVizMark size={32} />
      <span className="text-xl font-bold tracking-tight">PViz</span>
    </Link>
  );
}

export function FooterLinks({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <div className="border-t border-slate-800 px-4 py-3">
      <ul className="flex flex-wrap gap-x-3 gap-y-1 text-xs">
        {APP_FOOTER_LINKS.map((link) => (
          <li key={link.href}>
            <Link href={link.href} onClick={onNavigate} className="text-slate-400 hover:text-emerald-300 transition-colors">
              {link.label}
            </Link>
          </li>
        ))}
        <li>
          <SourceLink className="text-slate-400 hover:text-emerald-300 transition-colors" />
        </li>
      </ul>
      <p className="mt-2 text-xs text-slate-400">© {new Date().getFullYear()} PViz</p>
    </div>
  );
}
