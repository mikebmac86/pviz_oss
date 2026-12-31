// SPDX-License-Identifier: AGPL-3.0-only
import type { NextConfig } from "next";

const PUBLIC_PAGE_CACHE =
  "public, max-age=3600, s-maxage=86400, stale-while-revalidate=86400";

const LONG_PUBLIC_PAGE_CACHE =
  "public, max-age=86400, s-maxage=604800, stale-while-revalidate=604800";

const SHORT_PUBLIC_PAGE_CACHE =
  "public, max-age=3600, s-maxage=3600, stale-while-revalidate=3600";

const IMMUTABLE_ASSET_CACHE = "public, max-age=31536000, immutable";

const NO_INDEX = "noindex, nofollow";

const nextConfig: NextConfig = {
  output: "standalone",
  productionBrowserSourceMaps: false,

  async redirects() {
    return [
      {
        source: "/blog/what-is-dependency-graph",
        destination: "/blog/what-is-a-dependency-graph",
        permanent: true,
      },
      // Old blog URLs: the filename-style or earlier slugs of posts whose published slug differs.
      { source: "/blog/using_bundle_with_llm", destination: "/blog/using-bundle-with-llm", permanent: true },
      { source: "/blog/the-star-pattern", destination: "/blog/reading-graph-star", permanent: true },
      { source: "/blog/scoping-agent-tasks", destination: "/blog/scoping-agent-tasks-node-graph", permanent: true },
      { source: "/blog/legacy_code_onboarding", destination: "/blog/legacy-code-onboarding-2-hours", permanent: true },
      // No rule for /blog/what-Is-a-dependency-graph: Next matches redirect sources case-insensitively, so it
      // would match its own destination (/blog/what-is-a-dependency-graph) and loop. The slug is lower case.
      { source: "/blog/code-coupling", destination: "/blog/what-is-code-coupling-and-how-to-address-it", permanent: true },
      { source: "/blog/monoliths-to-microservices", destination: "/blog/identifying-service-boundaries", permanent: true },
      // Old demo download links (/demos/<id>-compressed.json, -readable.json): the demo pages carry the downloads now.
      { source: "/demos/:id([a-z0-9]+)-compressed.json", destination: "/demos/:id", permanent: true },
      { source: "/demos/:id([a-z0-9]+)-readable.json", destination: "/demos/:id", permanent: true },
      // 2026-12: the public info pages moved from /publicX to plain names (the signed-in copies moved to /dashboard/X).
      { source: "/publicabout", destination: "/about", permanent: true },
      { source: "/publicFAQ", destination: "/faq", permanent: true },
      { source: "/publiccontact", destination: "/contact", permanent: true },
      { source: "/publicterms", destination: "/terms", permanent: true },
      { source: "/publicprivacy", destination: "/privacy", permanent: true },
      // Retired paid-service URLs (PVIZ-RELAUNCH-008): the service is free, with usage limits.
      { source: "/pricing", destination: "/", permanent: false },
      { source: "/tokens", destination: "/usage", permanent: false },
      { source: "/tokens/:path*", destination: "/usage", permanent: false },
      { source: "/billing", destination: "/usage", permanent: false },
      { source: "/billing/:path*", destination: "/usage", permanent: false },
      {
        source: "/test-cases",
        destination: "/demos",
        permanent: true,
      },
      {
        source: "/test-cases/:path*",
        destination: "/demos/:path*",
        permanent: true,
      },
    ];
  },

  async headers() {
    return [
      // ── Security headers: all routes ─────────────────────────────────────
      {
        source: "/(.*)",
        headers: [
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
          { key: "X-Frame-Options", value: "DENY" },
          // HTTPS only, for 30 days: a short first period, because a browser that has seen this header refuses plain
          // HTTP for that long and nothing sent later can end it early. Raise it (the API host sends a year) once it has
          // run cleanly. No includeSubDomains and no preload: the other hosts under this domain are not covered by this
          // decision, and a preload entry cannot be taken back quickly.
          { key: "Strict-Transport-Security", value: "max-age=2592000" },
        ],
      },

      // ── Auth/account routes: do not index or cache ──────────────────────
      {
        source: "/login",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/signup",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/forgot-password",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/reset-password",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/verify",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/auth/:path*",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },

      // ── Authenticated app routes: do not index or cache ──────────────────
      {
        source: "/dashboard",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/dashboard/:path*",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/account",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/account/:path*",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/jobs",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/jobs/:path*",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/slices",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/slices/:path*",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/usage",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },
      {
        source: "/usage/:path*",
        headers: [
          { key: "X-Robots-Tag", value: NO_INDEX },
          { key: "Cache-Control", value: "private, no-store" },
        ],
      },

      // ── Public HTML pages ────────────────────────────────────────────────
      {
        source: "/",
        headers: [{ key: "Cache-Control", value: PUBLIC_PAGE_CACHE }],
      },
      {
        source: "/blog/:path*",
        headers: [{ key: "Cache-Control", value: PUBLIC_PAGE_CACHE }],
      },
      {
        source: "/showcase/archive",
        headers: [{ key: "Cache-Control", value: SHORT_PUBLIC_PAGE_CACHE }],
      },
      {
        source: "/showcase/:slug",
        headers: [{ key: "Cache-Control", value: PUBLIC_PAGE_CACHE }],
      },
      {
        source: "/demos",
        headers: [{ key: "Cache-Control", value: PUBLIC_PAGE_CACHE }],
      },
      {
        source: "/demos/:path*",
        headers: [{ key: "Cache-Control", value: PUBLIC_PAGE_CACHE }],
      },
      {
        source: "/pricing",
        headers: [{ key: "Cache-Control", value: PUBLIC_PAGE_CACHE }],
      },

      // ── Public info routes (the signed-in copies live under /dashboard/) ─
      {
        source: "/about",
        headers: [{ key: "Cache-Control", value: LONG_PUBLIC_PAGE_CACHE }],
      },
      {
        source: "/faq",
        headers: [{ key: "Cache-Control", value: LONG_PUBLIC_PAGE_CACHE }],
      },
      {
        source: "/contact",
        headers: [{ key: "Cache-Control", value: LONG_PUBLIC_PAGE_CACHE }],
      },
      {
        source: "/terms",
        headers: [{ key: "Cache-Control", value: LONG_PUBLIC_PAGE_CACHE }],
      },
      {
        source: "/privacy",
        headers: [{ key: "Cache-Control", value: LONG_PUBLIC_PAGE_CACHE }],
      },

      // ── Images and static assets ─────────────────────────────────────────
      {
        source: "/images/:path*",
        headers: [{ key: "Cache-Control", value: IMMUTABLE_ASSET_CACHE }],
      },
      {
        source: "/_next/static/:path*",
        headers: [{ key: "Cache-Control", value: IMMUTABLE_ASSET_CACHE }],
      },

      // ── Demo downloadable artifacts: cache, but do not index ─────────────
      {
        source: "/demos/:format(compressed|readable)/:file*",
        headers: [
          { key: "Cache-Control", value: IMMUTABLE_ASSET_CACHE },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Robots-Tag", value: NO_INDEX },
        ],
      },

      // ── Showcase downloadable reports ───────────────────────────────────
      {
        source: "/showcases/:path*.pdf",
        headers: [
          { key: "Cache-Control", value: IMMUTABLE_ASSET_CACHE },
          { key: "X-Content-Type-Options", value: "nosniff" },
        ],
      },

      // ── Showcase JSON artifacts: cache, but do not index ────────────────
      {
        source: "/showcases/:path*.json",
        headers: [
          { key: "Cache-Control", value: IMMUTABLE_ASSET_CACHE },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Robots-Tag", value: NO_INDEX },
        ],
      },
    ];
  },
};

export default nextConfig;