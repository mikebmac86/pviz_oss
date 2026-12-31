// SPDX-License-Identifier: AGPL-3.0-only
// components/layout/navItems.tsx — the signed-in app's navigation (sidebar and mobile drawer).
import { CircleHelp, Gauge, LayoutDashboard, List, MessageSquare, Plus, Scissors, User } from "lucide-react";
import type { ComponentType } from "react";

export interface NavItem {
  href: string;
  label: string;
  icon: ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
}

export const APP_NAV: NavItem[] = [
  { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { href: "/jobs/new", label: "New analysis", icon: Plus },
  { href: "/jobs", label: "Analyses", icon: List },
  { href: "/slices", label: "Slicer", icon: Scissors },
  { href: "/usage", label: "Usage & limits", icon: Gauge },
  { href: "/account", label: "Account", icon: User },
  { href: "/dashboard/faq", label: "FAQ", icon: CircleHelp },
  // Feedback is welcome (bug reports, suggestions); no support-time promise (PVIZ-RELAUNCH-009).
  { href: "/dashboard/contact", label: "Feedback", icon: MessageSquare },
];

export const APP_FOOTER_LINKS = [
  { href: "/dashboard/terms", label: "Terms" },
  { href: "/dashboard/privacy", label: "Privacy" },
  { href: "/dashboard/about", label: "About" },
];

/** The most specific nav item for a path ("/jobs/new" beats "/jobs"). */
export function activeHref(pathname: string): string | null {
  const matches = APP_NAV.filter((i) => pathname === i.href || pathname.startsWith(i.href + "/"));
  matches.sort((a, b) => b.href.length - a.href.length);
  return matches[0]?.href ?? null;
}

/** Title shown in the top bar. */
export function pageTitle(pathname: string): string {
  if (/^\/jobs\/[^/]+$/.test(pathname) && pathname !== "/jobs/new") return "Analysis";
  const href = activeHref(pathname);
  return APP_NAV.find((i) => i.href === href)?.label ?? "PViz";
}
