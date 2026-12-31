// SPDX-License-Identifier: AGPL-3.0-only
// components/layout/Topbar.tsx — page title, menu button (below lg), New analysis, user menu.
"use client";

import { ChevronDown, LogOut, Plus, User as UserIcon } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import { fetchCurrentUser, logout, type CurrentUser } from "@/lib/api/auth";
import { errMessage } from "@/lib/api/client";
import { ThemeToggle } from "@/components/ThemeToggle";
import MobileNav from "./MobileNav";
import { pageTitle } from "./navItems";

export default function Topbar() {
  const pathname = usePathname();
  const router = useRouter();
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [loadingUser, setLoadingUser] = useState(true);
  const [menuOpen, setMenuOpen] = useState(false);
  const [logoutError, setLogoutError] = useState<string | null>(null);
  const menuId = useId();
  const menuRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    let cancelled = false;
    fetchCurrentUser()
      .then((u) => !cancelled && setUser(u))
      .catch(() => !cancelled && setUser(null))
      .finally(() => !cancelled && setLoadingUser(false));
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!menuOpen) return;
    function onClick(e: MouseEvent) {
      if (!menuRef.current?.contains(e.target as Node)) setMenuOpen(false);
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setMenuOpen(false);
        buttonRef.current?.focus();
      }
    }
    document.addEventListener("click", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("click", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [menuOpen]);

  async function handleLogout() {
    try {
      await logout();
    } catch (err: unknown) {
      setLogoutError(errMessage(err) ?? "Sign-out failed. Please try again.");
      return;
    }
    setUser(null);
    setMenuOpen(false);
    router.push("/login");
  }

  return (
    <header className="sticky top-0 z-40 flex h-16 items-center justify-between gap-3 border-b border-slate-800 bg-slate-900/95 px-4 backdrop-blur-sm sm:px-6">
      <div className="flex min-w-0 items-center gap-3">
        <MobileNav />
        <h1 className="truncate text-lg font-semibold tracking-tight sm:text-xl">{pageTitle(pathname)}</h1>
      </div>

      <div className="flex shrink-0 items-center gap-2 sm:gap-3">
        {!pathname.startsWith("/jobs/new") && (
          <Link
            href="/jobs/new"
            className="hidden sm:inline-flex items-center gap-1.5 rounded-md bg-emerald-600 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-emerald-500 transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400"
          >
            <Plus aria-hidden className="h-4 w-4" />
            New analysis
          </Link>
        )}

        <ThemeToggle compact className="hidden sm:inline-flex" />

        <div className="relative" ref={menuRef}>
          <button
            ref={buttonRef}
            type="button"
            onClick={() => setMenuOpen((o) => !o)}
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            aria-controls={menuId}
            aria-label={user ? `Account menu for ${user.email}` : "Account menu"}
            className="flex h-11 items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 text-sm hover:bg-slate-800 transition-colors focus-visible:outline-2 focus-visible:outline-emerald-400"
          >
            {/* Same footprint while loading and when signed in, so the header does not shift when the user loads. */}
            {loadingUser || user ? (
              <>
                {user ? (
                  <span aria-hidden className="flex h-6 w-6 items-center justify-center rounded-full border border-emerald-700/40 bg-emerald-900/30 text-xs font-medium text-emerald-300">
                    {user.email.charAt(0).toUpperCase()}
                  </span>
                ) : (
                  <span aria-hidden className="h-6 w-6 animate-pulse rounded-full bg-slate-700 motion-reduce:animate-none" />
                )}
                <span className="hidden w-[160px] truncate text-left text-slate-200 md:inline-block">
                  {user ? user.email : <span aria-hidden className="inline-block h-3 w-28 rounded bg-slate-700" />}
                </span>
                <ChevronDown aria-hidden className={`h-4 w-4 text-slate-400 transition-transform ${menuOpen ? "rotate-180" : ""}`} />
              </>
            ) : (
              <span className="text-slate-300">Sign in</span>
            )}
          </button>

          {menuOpen && (
            <div id={menuId} role="menu" className="absolute right-0 mt-2 w-64 rounded-lg border border-slate-800 bg-slate-900 shadow-xl">
              {user ? (
                <>
                  <div className="border-b border-slate-800 p-3">
                    <p className="mb-1 text-xs uppercase text-slate-400">Signed in as</p>
                    <p className="truncate text-sm text-slate-200">{user.email}</p>
                  </div>
                  <div className="p-2">
                    <Link
                      role="menuitem"
                      href="/account"
                      onClick={() => setMenuOpen(false)}
                      className="flex min-h-11 w-full items-center gap-2 rounded-md px-3 py-2 text-sm text-slate-200 hover:bg-slate-800"
                    >
                      <UserIcon aria-hidden className="h-4 w-4" />
                      Account settings
                    </Link>
                    <button
                      role="menuitem"
                      type="button"
                      onClick={handleLogout}
                      className="flex min-h-11 w-full items-center gap-2 rounded-md px-3 py-2 text-sm text-slate-200 hover:bg-slate-800 hover:text-red-200"
                    >
                      <LogOut aria-hidden className="h-4 w-4" />
                      Sign out
                    </button>
                  </div>
                  {logoutError && (
                    <p role="alert" className="border-t border-slate-800 p-3 text-xs text-red-300">
                      {logoutError}
                    </p>
                  )}
                </>
              ) : (
                <div className="p-2">
                  <Link role="menuitem" href="/login" className="flex min-h-11 items-center rounded-md px-3 py-2 text-sm text-slate-200 hover:bg-slate-800">
                    Sign in
                  </Link>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
