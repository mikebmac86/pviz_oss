// SPDX-License-Identifier: AGPL-3.0-only
// components/layout/SiteFooter.tsx
//
// The one site footer (PVIZ-RELAUNCH-009 replaced nine hand-written copies).
//   public  — marketing, blog, demos, showcase and legal pages
//   compact — sign-in / sign-up pages
// Every variant links to the feedback page: PVizGenerator is a free project and feedback is
// welcome, without promising response times. The signed-in shell has no page footer: its
// sidebar carries the same links, Feedback included (components/layout/navItems.tsx).
import Link from "next/link";
import { PVizMark } from "@/components/PVizMark";
import { OPEN_SOURCE_NOTICE_ENABLED, OPEN_SOURCE_REPO_URL } from "@/lib/openSource";

type Variant = "public" | "compact";

const LINKS: Record<Variant, { href: string; label: string }[]> = {
  public: [
    { href: "/about", label: "About" },
    { href: "/faq", label: "FAQ" },
    { href: "/blog", label: "Blog" },
    { href: "/showcase/archive", label: "Showcase" },
    { href: "/demos", label: "Demos" },
    { href: "/demos/archive", label: "Past demo sets" },
    { href: "/explorer", label: "Explorer" },
    { href: "/contact", label: "Feedback" },
    { href: "/terms", label: "Terms" },
    { href: "/privacy", label: "Privacy" },
  ],
  compact: [
    { href: "/terms", label: "Terms" },
    { href: "/privacy", label: "Privacy" },
    { href: "/faq", label: "FAQ" },
    { href: "/contact", label: "Feedback" },
  ],
};

// The AGPL (section 13) asks a hosted modified version to offer its users the source: a link on every page's footer.
function SourceLink({ className }: { className: string }) {
  if (!OPEN_SOURCE_NOTICE_ENABLED) return null;
  return (
    <a href={OPEN_SOURCE_REPO_URL} target="_blank" rel="noopener noreferrer" className={className}>
      Source code
    </a>
  );
}

export function SiteFooter({ variant = "public", className = "" }: { variant?: Variant; className?: string }) {
  const links = LINKS[variant];

  if (variant === "compact") {
    return (
      <footer className={`border-t border-slate-800 px-4 py-4 ${className}`}>
        <nav aria-label="Footer" className="flex flex-wrap justify-center gap-x-4 gap-y-1 text-xs text-slate-400">
          {links.map((l) => (
            <Link key={l.href} href={l.href} className="hover:text-emerald-300">
              {l.label}
            </Link>
          ))}
          <SourceLink className="hover:text-emerald-300" />
        </nav>
      </footer>
    );
  }

  return (
    <footer className={`border-t border-slate-800 bg-slate-900/60 ${className}`}>
      <div className="mx-auto max-w-7xl px-6 py-10">
        <div className="flex flex-col items-center justify-between gap-6 md:flex-row">
          <Link href="/" className="flex items-center gap-3">
            <PVizMark size={44} />
            <span className="leading-tight">
              <span className="block text-lg font-bold tracking-tight text-slate-50">PViz</span>
              <span className="block text-xs text-slate-400">Structural analysis for code repositories</span>
            </span>
          </Link>
          <nav aria-label="Footer" className="flex flex-wrap items-center justify-center gap-x-6 gap-y-2 text-sm text-slate-400">
            {links.map((l) => (
              <Link key={l.href} href={l.href} className="transition-colors hover:text-emerald-300">
                {l.label}
              </Link>
            ))}
            <SourceLink className="transition-colors hover:text-emerald-300" />
          </nav>
        </div>
        <div className="mt-8 flex flex-col items-center justify-between gap-3 border-t border-slate-800 pt-6 text-xs text-slate-400 md:flex-row">
          <p>
            PVizGenerator is a free project, and feedback is welcome.{" "}
            <Link href="/contact" className="text-emerald-400 underline underline-offset-2 hover:text-emerald-300">
              Send feedback
            </Link>
          </p>
          <p>© {new Date().getFullYear()} PViz</p>
        </div>
      </div>
    </footer>
  );
}
