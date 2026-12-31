// SPDX-License-Identifier: AGPL-3.0-only
// Titles for a client page, which cannot export metadata itself.
export const metadata = { title: "Reset your password", alternates: { canonical: "/forgot-password" } };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
