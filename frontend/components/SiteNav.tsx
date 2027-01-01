// SPDX-License-Identifier: AGPL-3.0-only
// components/SiteNav.tsx — the one top navigation of the public site (home, blog, demos,
// showcase, explorer, 3D viewer, FAQ, about, contact, legal). Below lg the links move into a menu panel (V-02);
// every public page uses this component (V-05: there were five separate copies).
"use client";

import clsx from "clsx";
import { Menu, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import { OpenSourceNotice } from "@/components/layout/OpenSourceNotice";
import { PVizMark } from "@/components/PVizMark";
import { ThemeToggle } from "@/components/ThemeToggle";

const LINKS = [
  { href: "/demos", label: "Demos" },
  { href: "/showcase/archive", label: "Showcase" },
  { href: "/explorer", label: "Explorer" },
  { href: "/slice-viewer", label: "3D viewer" },
  { href: "/blog", label: "Blog" },
  { href: "/faq", label: "FAQ" },
  { href: "/about", label: "About" },
  { href: "/contact", label: "Feedback" },
];

function isActive(pathname: string, href: string): boolean {
  const base = href === "/showcase/archive" ? "/showcase" : href;
  return pathname === base || pathname.startsWith(base + "/");
}

export function SiteNav() {
  const pathname = usePathname() ?? "/";
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    panelRef.current?.querySelector<HTMLElement>("a")?.focus();
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    }
    function onClick(e: MouseEvent) {
      const t = e.target as Node;
      if (!panelRef.current?.contains(t) && !buttonRef.current?.contains(t)) setOpen(false);
    }
    document.addEventListener("keydown", onKey);
    document.addEventListener("click", onClick);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("click", onClick);
    };
  }, [open]);

  return (
    <>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[60] focus:rounded-md focus:bg-emerald-600 focus:px-4 focus:py-2 focus:text-slate-950"
      >
        Skip to content
      </a>
      <OpenSourceNotice />
      <nav aria-label="Site" className="sticky top-0 z-40 border-b border-slate-700/60 bg-slate-900/90 backdrop-blur-sm">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-4 py-3 sm:px-6">
          <Link href="/" className="flex items-center gap-3 rounded-lg focus-visible:outline-2 focus-visible:outline-emerald-400">
            <PVizMark size={36} priority />
            <span className="text-xl font-bold tracking-tight text-slate-50">PViz</span>
          </Link>

          <ul className="hidden items-center gap-4 text-sm lg:flex xl:gap-6">
            {LINKS.map((l) => (
              <li key={l.href}>
                <Link
                  href={l.href}
                  aria-current={isActive(pathname, l.href) ? "page" : undefined}
                  className={clsx(
                    "whitespace-nowrap transition-colors hover:text-emerald-300",
                    isActive(pathname, l.href) ? "font-medium text-slate-50" : "text-slate-300",
                  )}
                >
                  {l.label}
                </Link>
              </li>
            ))}
          </ul>

          <div className="flex items-center gap-2">
            <span className="hidden sm:inline-flex">
              <ThemeToggle compact />
            </span>
            <Link href="/login" className="hidden min-h-10 items-center rounded-lg border border-slate-700 bg-slate-900 px-4 text-sm font-medium text-slate-200 hover:bg-slate-800 sm:inline-flex">
              Log in
            </Link>
            <Link href="/signup" className="inline-flex min-h-10 items-center whitespace-nowrap rounded-lg bg-emerald-600 px-3 text-sm sm:px-4 font-semibold text-slate-950 hover:bg-emerald-500">
              Sign up free
            </Link>
            <button
              ref={buttonRef}
              type="button"
              onClick={() => setOpen((o) => !o)}
              aria-expanded={open}
              aria-controls={panelId}
              aria-label={open ? "Close menu" : "Open menu"}
              className="inline-flex h-10 w-10 items-center justify-center rounded-lg border border-slate-700 text-slate-200 hover:bg-slate-800 focus-visible:outline-2 focus-visible:outline-emerald-400 lg:hidden"
            >
              {open ? <X aria-hidden className="h-5 w-5" /> : <Menu aria-hidden className="h-5 w-5" />}
            </button>
          </div>
        </div>

        {open && (
          <div ref={panelRef} id={panelId} className="border-t border-slate-800 bg-slate-900 px-4 pb-4 lg:hidden">
            <ul className="py-2">
              {LINKS.map((l) => (
                <li key={l.href}>
                  <Link
                    href={l.href}
                    onClick={() => setOpen(false)}
                    aria-current={isActive(pathname, l.href) ? "page" : undefined}
                    className="flex min-h-11 items-center rounded-lg px-3 text-base text-slate-200 hover:bg-slate-800"
                  >
                    {l.label}
                  </Link>
                </li>
              ))}
              <li className="px-3 py-2 sm:hidden">
                <ThemeToggle />
              </li>
              <li className="sm:hidden">
                <Link href="/login" onClick={() => setOpen(false)} className="flex min-h-11 items-center rounded-lg px-3 text-base text-slate-200 hover:bg-slate-800">
                  Log in
                </Link>
              </li>
            </ul>
          </div>
        )}
      </nav>
    </>
  );
}
