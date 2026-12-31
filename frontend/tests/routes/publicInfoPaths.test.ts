// SPDX-License-Identifier: AGPL-3.0-only
// The public info pages have plain URLs (/about, /faq, /contact, /terms, /privacy); the signed-in copies live under
// /dashboard/ (2026-12). A signed-out visitor must never reach the in-app copy, and old /publicX links keep working.
import { existsSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it, vi } from "vitest";

import nextConfig from "../../next.config";
import sitemap from "../../app/sitemap";
import { APP_FOOTER_LINKS, APP_NAV } from "@/components/layout/navItems";

// The sitemap reads the showcase index over the network in production; it is not what this test is about.
vi.mock("@/lib/showcase/loadIndex", () => ({ getShowcaseIndex: async () => ({ items: [], featuredSlug: null }) }));

const APP = resolve(__dirname, "../../app");
const PAGES = ["about", "faq", "contact", "terms", "privacy"] as const;
const LEGACY: Record<string, string> = {
  "/publicabout": "/about",
  "/publicFAQ": "/faq",
  "/publiccontact": "/contact",
  "/publicterms": "/terms",
  "/publicprivacy": "/privacy",
};

describe("public info pages", () => {
  it("each has a public route at its plain name and a signed-in copy under /dashboard", () => {
    for (const name of PAGES) {
      expect(existsSync(resolve(APP, name, "page.tsx")), `app/${name}/page.tsx`).toBe(true);
      expect(existsSync(resolve(APP, "(dashboard)", "dashboard", name, "page.tsx")), `dashboard/${name}`).toBe(true);
    }
  });

  it("no route is left under the old public* names or at the in-app names outside /dashboard", () => {
    for (const old of ["publicabout", "publicFAQ", "publiccontact", "publicterms", "publicprivacy"]) {
      expect(existsSync(resolve(APP, old)), old).toBe(false);
    }
    for (const name of ["about", "contact", "privacy", "terms", "FAQ", "faq"]) {
      expect(existsSync(resolve(APP, "(dashboard)", name)), `(dashboard)/${name}`).toBe(false);
    }
  });

  it("the old /publicX URLs redirect permanently to the plain names", async () => {
    const redirects = await nextConfig.redirects!();
    for (const [source, destination] of Object.entries(LEGACY)) {
      const r = redirects.find((x) => x.source === source);
      expect(r, source).toBeDefined();
      expect(r!.destination).toBe(destination);
      expect((r as { permanent?: boolean }).permanent).toBe(true);
    }
  });

  it("the app navigation points at the signed-in copies, never at the public pages", () => {
    const hrefs = [...APP_NAV, ...APP_FOOTER_LINKS].map((i) => i.href);
    for (const name of ["faq", "contact", "terms", "privacy", "about"]) {
      const inApp = hrefs.filter((h) => h.endsWith(`/${name}`));
      expect(inApp.every((h) => h.startsWith("/dashboard/")), `${name}: ${inApp.join(",")}`).toBe(true);
    }
  });

  it("the sitemap lists the plain names and none of the old ones", async () => {
    const urls = (await sitemap()).map((e) => e.url);
    for (const name of PAGES) expect(urls).toContain(`https://pvizgenerator.com/${name}`);
    expect(urls.filter((u) => /\/public(about|FAQ|contact|terms|privacy)/.test(u))).toEqual([]);
    expect(urls.filter((u) => u.includes("/dashboard"))).toEqual([]);
  });
});
