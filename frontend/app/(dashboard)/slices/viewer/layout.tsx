// SPDX-License-Identifier: AGPL-3.0-only
// Title for the signed-in 3D slice viewer (the route is under /slices, which the proxy protects).
export const metadata = { title: "3D slice viewer" };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
