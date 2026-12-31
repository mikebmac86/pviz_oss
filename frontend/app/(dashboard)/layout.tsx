// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/layout.tsx
import type { Metadata } from "next";
import DashboardShell from "@/components/layout/DashboardShell";

// The signed-in app is not for search engines; pages set their own titles.
export const metadata: Metadata = { title: "Dashboard", robots: { index: false, follow: false } };

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <DashboardShell>{children}</DashboardShell>;
}
