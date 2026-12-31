// SPDX-License-Identifier: AGPL-3.0-only
import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import { THEME_SCRIPT } from "@/lib/theme";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  metadataBase: new URL("https://pvizgenerator.com"),
  title: {
    default: "PViz - Dependency Graph Analysis for Code Repositories",
    template: "%s | PViz",
  },
  description:
    "Dependency graph analysis for GitHub, GitLab and Bitbucket repositories, public or private, free with an account. PViz produces a structured bundle that makes architecture patterns visible and actionable.",
  keywords: [
    "dependency graph",
    "code architecture",
    "repository analysis",
    "codebase analysis",
    "software architecture",
    "code complexity",
    "refactoring",
    "technical debt",
  ],
  authors: [{ name: "PViz" }],
  creator: "PViz",
  openGraph: {
    type: "website",
    locale: "en_US",
    url: "https://pvizgenerator.com",
    title: "PViz - Dependency Graph Analysis for Code Repositories",
    description:
      "Dependency graph analysis for GitHub, GitLab and Bitbucket repositories, public or private, free with an account. PViz produces a structured bundle that makes architecture patterns visible and actionable.",
    siteName: "PViz",
  },
  twitter: {
    card: "summary_large_image",
    title: "PViz - Dependency Graph Analysis for Code Repositories",
    description:
      "Dependency graph analysis for GitHub, GitLab and Bitbucket repositories, public or private, free with an account. PViz produces a structured bundle that makes architecture patterns visible and actionable.",
  },
  robots: {
    index: true,
    follow: true,
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark" suppressHydrationWarning>
      <head>
        {/* sets data-theme before the first paint, from the saved choice or the system setting (lib/theme.ts) */}
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body
        className={`${geistSans.variable} ${geistMono.variable} antialiased bg-slate-950 text-slate-50`}
      >
        {children}
      </body>
    </html>
  );
}