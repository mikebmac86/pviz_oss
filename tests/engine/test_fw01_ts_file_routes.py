# SPDX-License-Identifier: AGPL-3.0-only
"""File-convention routing adapter (analyzer/framework/file_routes.py, `ts.file_routes@1`).

One repository with one npm scope per framework, so every convention's registrar proof (the framework declared
in the scope's manifest + its documented routing directory) is exercised side by side:

  next/      Next.js app router (page, layout, route verbs, loading / error / not-found, route groups, dynamic,
             catch-all and optional catch-all segments, private folders, data exports) and pages router (pages,
             getServerSideProps / getStaticProps / getStaticPaths, api endpoints, _app, 404)
  nuxt/      Nuxt server/api and server/routes Nitro handlers (method suffix, auto-imported defineEventHandler)
  nitro/     standalone Nitro routes/ and api/ (h3 import, `const h = defineEventHandler(..); export default h`)
  kit/       SvelteKit +page.server.ts (load, actions), +page.ts, +server.ts verbs, optional and matcher params
  astro/     Astro endpoints
  remix/     Remix flat routes (index, dynamic, unnested, pathless layout, splat, folder route.tsx, root)
  rr/        React Router routes.ts config (index / route / layout / prefix), unmatched file
  tanstack/  TanStack Router createFileRoute / createRootRoute, path cross-check, excluded files
  solid/     SolidStart pages and API verb exports
  strapi/    Strapi custom routes, controller / service module files
  plain/     the same trees with no framework declared: nothing may be reported

Each registration is a FILE_ROUTE whose target is the export's identity; a route file without its required
export is an `export_missing` diagnostic and a non-callable verb export is UNRESOLVED.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"


def _pkg(name, **deps):
    return json.dumps({"name": name, "version": "1.0.0", "private": True, "dependencies": deps}, indent=2) + "\n"


PAGE = "export default function {name}() {{\n  return <main>{name}</main>;\n}}\n"

FILES = {
    # ------------------------------------------------------------------ Next.js
    "next/package.json": _pkg("next-app", next="14.2.0", react="18.3.0", **{"react-dom": "18.3.0"}),
    "next/app/page.tsx": PAGE.format(name="Home"),
    "next/app/layout.tsx":
        "import type { ReactNode } from 'react';\n\n"
        "export async function generateMetadata() {\n  return { title: 'Shop' };\n}\n\n"
        "export default function RootLayout({ children }: { children: ReactNode }) {\n"
        "  return (\n    <html>\n      <body>{children}</body>\n    </html>\n  );\n}\n",
    "next/app/loading.tsx": PAGE.format(name="Loading"),
    "next/app/error.tsx": "'use client';\n\n" + PAGE.format(name="ErrorBoundary"),
    "next/app/not-found.tsx": PAGE.format(name="NotFound"),
    "next/app/blog/[slug]/page.tsx":
        "export async function generateStaticParams() {\n  return [{ slug: 'hello' }];\n}\n\n"
        "export default async function BlogPost({ params }: { params: { slug: string } }) {\n"
        "  return <article>{params.slug}</article>;\n}\n",
    "next/app/(marketing)/about/page.tsx": PAGE.format(name="About"),
    "next/app/shop/[...parts]/page.tsx": PAGE.format(name="Shop"),
    "next/app/docs/[[...path]]/page.tsx": PAGE.format(name="Docs"),
    "next/app/api/items/route.ts":
        "import { NextResponse } from 'next/server';\n\n"
        "export async function GET() {\n  return NextResponse.json([]);\n}\n\n"
        "export async function POST(request: Request) {\n"
        "  return NextResponse.json(await request.json(), { status: 201 });\n}\n\n"
        "export function helper() {\n  return 1;\n}\n",
    "next/app/api/wrapped/route.ts":
        "import { withAuth } from '../../../lib/auth';\n\n"
        "async function handler() {\n  return new Response('ok');\n}\n\n"
        "export const GET = withAuth(handler);\n",
    "next/app/api/empty/route.ts": "export const dynamic = 'force-dynamic';\n",
    # look-alikes inside the app directory: a private folder and a file that is not a route file
    "next/app/_internal/page.tsx": PAGE.format(name="Internal"),
    "next/app/blog/helpers.ts": "export function GET() {\n  return 1;\n}\n\nexport default function page() {\n  return 2;\n}\n",
    # a route-named file outside the routing directory
    "next/components/page.tsx": PAGE.format(name="NotARoute"),
    "next/lib/auth.ts":
        "export function withAuth(h: () => Promise<Response>) {\n  return async () => h();\n}\n",
    "next/pages/legacy.tsx":
        "export async function getServerSideProps() {\n  return { props: {} };\n}\n\n" + PAGE.format(name="Legacy"),
    "next/pages/posts/[id].tsx":
        "export async function getStaticPaths() {\n  return { paths: [], fallback: false };\n}\n\n"
        "export async function getStaticProps() {\n  return { props: {} };\n}\n\n" + PAGE.format(name="Post"),
    "next/pages/api/hello.ts":
        "import type { NextApiRequest, NextApiResponse } from 'next';\n\n"
        "export default function handler(req: NextApiRequest, res: NextApiResponse) {\n"
        "  res.status(200).json({ ok: true });\n}\n",
    "next/pages/_app.tsx":
        "import type { AppProps } from 'next/app';\n\n"
        "export default function MyApp({ Component, pageProps }: AppProps) {\n"
        "  return <Component {...pageProps} />;\n}\n",
    "next/pages/404.tsx": PAGE.format(name="Custom404"),
    # ------------------------------------------------------------------ no framework declared
    "plain/package.json": _pkg("plain-app", react="18.3.0"),
    "plain/app/page.tsx": PAGE.format(name="PlainHome"),
    "plain/app/api/items/route.ts": "export async function GET() {\n  return new Response('x');\n}\n",
    "plain/pages/index.tsx": PAGE.format(name="PlainIndex"),
    "plain/src/routes/index.tsx": PAGE.format(name="PlainRoutes"),
    "plain/server/api/hello.get.ts": "export default defineEventHandler(() => 'x');\n",
    "plain/app/routes/_index.tsx": PAGE.format(name="PlainRemix"),
    # ------------------------------------------------------------------ Nuxt (Nitro server handlers)
    "nuxt/package.json": _pkg("nuxt-app", nuxt="3.12.0", vue="3.4.0"),
    "nuxt/server/api/hello.get.ts":
        "export default defineEventHandler(() => {\n  return { hello: 'world' };\n});\n",
    "nuxt/server/api/users/[id].ts":
        "export default defineEventHandler(async (event) => {\n"
        "  return { id: getRouterParam(event, 'id') };\n});\n",
    "nuxt/server/api/orders/index.post.ts":
        "async function createOrder(event: unknown) {\n  return { created: Boolean(event) };\n}\n\n"
        "export default defineEventHandler(createOrder);\n",
    "nuxt/server/routes/health.ts":
        "export default defineEventHandler(() => 'ok');\n",
    # a local function of the wrapper's name is not the Nitro wrapper
    "nuxt/server/api/custom.ts":
        "import { defineEventHandler } from '../../utils/wrap';\n\n"
        "export default defineEventHandler(() => 'x');\n",
    "nuxt/utils/wrap.ts": "export function defineEventHandler(fn: () => string) {\n  return fn;\n}\n",
    # server/ files outside api/ and routes/ are not routes
    "nuxt/server/utils/db.ts": "export default function db() {\n  return 1;\n}\n",
    # ------------------------------------------------------------------ standalone Nitro
    "nitro/package.json": _pkg("nitro-app", nitropack="2.9.0"),
    "nitro/routes/index.ts":
        "import { defineEventHandler } from 'h3';\n\nexport default defineEventHandler(() => 'home');\n",
    "nitro/routes/items/[id].delete.ts":
        "import { eventHandler } from 'h3';\n\n"
        "const remove = eventHandler((event) => {\n  return { removed: Boolean(event) };\n});\n\n"
        "export default remove;\n",
    "nitro/api/ping.ts":
        "import { defineEventHandler } from 'h3';\n\nexport default defineEventHandler(() => 'pong');\n",
    # ------------------------------------------------------------------ SvelteKit
    "kit/package.json": _pkg("kit-app", **{"@sveltejs/kit": "2.5.0", "svelte": "4.2.0"}),
    "kit/src/routes/blog/[slug]/+page.server.ts":
        "export async function load({ params }: { params: { slug: string } }) {\n"
        "  return { slug: params.slug };\n}\n\n"
        "export const actions = {\n  default: async () => {\n    return { ok: true };\n  },\n};\n",
    "kit/src/routes/blog/+page.ts":
        "export function load() {\n  return { posts: [] };\n}\n",
    "kit/src/routes/+layout.server.ts":
        "export function load() {\n  return { user: null };\n}\n",
    "kit/src/routes/api/items/+server.ts":
        "import { json } from '@sveltejs/kit';\n\n"
        "export async function GET() {\n  return json([]);\n}\n\n"
        "export async function POST({ request }: { request: Request }) {\n"
        "  return json(await request.json(), { status: 201 });\n}\n",
    "kit/src/routes/[[lang]]/pricing/+page.ts":
        "export function load() {\n  return { plans: [] };\n}\n",
    "kit/src/routes/items/[id=integer]/+server.ts":
        "export function DELETE() {\n  return new Response(null, { status: 204 });\n}\n",
    "kit/src/routes/api/none/+server.ts": "export const prerender = false;\n",
    # not a `+` route file
    "kit/src/routes/blog/server.ts": "export function GET() {\n  return new Response('x');\n}\n",
    # a route file outside src/routes
    "kit/src/lib/+server.ts": "export function GET() {\n  return new Response('x');\n}\n",
    # ------------------------------------------------------------------ Astro
    "astro/package.json": _pkg("astro-site", astro="4.8.0"),
    "astro/src/pages/api/posts/[id].json.ts":
        "import type { APIRoute } from 'astro';\n\n"
        "export const GET: APIRoute = async ({ params }) => {\n"
        "  return new Response(JSON.stringify({ id: params.id }));\n};\n\n"
        "export async function DELETE() {\n  return new Response(null, { status: 204 });\n}\n",
    "astro/src/pages/rss.xml.ts":
        "export function GET() {\n  return new Response('<rss/>');\n}\n",
    # excluded by the underscore prefix
    "astro/src/pages/_helpers.ts": "export function GET() {\n  return new Response('x');\n}\n",
    "astro/src/lib/api.ts": "export function GET() {\n  return new Response('x');\n}\n",
    # ------------------------------------------------------------------ Remix flat routes
    "remix/package.json": _pkg("remix-app", react="18.3.0", **{"@remix-run/react": "2.9.0", "@remix-run/node": "2.9.0"}),
    "remix/app/root.tsx":
        "import { Outlet } from '@remix-run/react';\n\n"
        "export function links() {\n  return [];\n}\n\n"
        "export default function App() {\n  return <Outlet />;\n}\n",
    "remix/app/routes/_index.tsx": PAGE.format(name="Index"),
    "remix/app/routes/posts.$postId.tsx":
        "import { json } from '@remix-run/node';\n\n"
        "export async function loader() {\n  return json({});\n}\n\n"
        "export async function action() {\n  return json({ ok: true });\n}\n\n"
        "export function ErrorBoundary() {\n  return <p>failed</p>;\n}\n\n" + PAGE.format(name="PostRoute"),
    "remix/app/routes/posts_.$postId.edit.tsx": PAGE.format(name="EditPost"),
    "remix/app/routes/_auth.login.tsx": PAGE.format(name="Login"),
    "remix/app/routes/_auth.tsx":
        "import { Outlet } from '@remix-run/react';\n\nexport default function AuthLayout() {\n  return <Outlet />;\n}\n",
    "remix/app/routes/files.$.tsx": PAGE.format(name="Files"),
    "remix/app/routes/dashboard/route.tsx": PAGE.format(name="Dashboard"),
    # a module inside a route folder is not a route; nor is a component outside app/routes
    "remix/app/routes/dashboard/chart.tsx": PAGE.format(name="Chart"),
    "remix/app/components/_index.tsx": PAGE.format(name="NotRoute"),
    # a resource route: loader only, no default export
    "remix/app/routes/api.health.ts":
        "export function loader() {\n  return new Response('ok');\n}\n",
    # ------------------------------------------------------------------ React Router routes.ts
    "rr/package.json": _pkg("rr-app", react="18.3.0", **{"react-router": "7.1.0", "@react-router/dev": "7.1.0"}),
    "rr/app/routes.ts":
        "import { type RouteConfig, index, layout, prefix, route } from '@react-router/dev/routes';\n\n"
        "export default [\n"
        "  index('pages/home.tsx'),\n"
        "  route('about', 'pages/about.tsx'),\n"
        "  layout('layouts/shell.tsx', [\n"
        "    route('settings', 'pages/settings.tsx'),\n"
        "  ]),\n"
        "  ...prefix('admin', [\n"
        "    route('users/:id', 'pages/admin-user.tsx'),\n"
        "  ]),\n"
        "  route('gone', 'pages/gone.tsx'),\n"
        "] satisfies RouteConfig;\n",
    "rr/app/pages/home.tsx": PAGE.format(name="HomePage"),
    "rr/app/pages/about.tsx":
        "export async function loader() {\n  return { team: [] };\n}\n\n" + PAGE.format(name="AboutPage"),
    "rr/app/pages/settings.tsx": PAGE.format(name="SettingsPage"),
    "rr/app/pages/admin-user.tsx": PAGE.format(name="AdminUser"),
    "rr/app/layouts/shell.tsx":
        "import { Outlet } from 'react-router';\n\nexport default function Shell() {\n  return <Outlet />;\n}\n",
    # with a routes.ts that does not call flatRoutes(), files in app/routes are not routes
    "rr/app/routes/ignored.tsx": PAGE.format(name="Ignored"),
    # ------------------------------------------------------------------ TanStack Router
    "tanstack/package.json": _pkg("ts-router-app", react="18.3.0", **{"@tanstack/react-router": "1.45.0"}),
    "tanstack/src/routes/__root.tsx":
        "import { Outlet, createRootRoute } from '@tanstack/react-router';\n\n"
        "function RootComponent() {\n  return <Outlet />;\n}\n\n"
        "export const Route = createRootRoute({\n  component: RootComponent,\n});\n",
    "tanstack/src/routes/index.tsx":
        "import { createFileRoute } from '@tanstack/react-router';\n\n"
        "function HomeComponent() {\n  return <h1>home</h1>;\n}\n\n"
        "export const Route = createFileRoute('/')({\n  component: HomeComponent,\n});\n",
    "tanstack/src/routes/posts.$postId.tsx":
        "import { createFileRoute } from '@tanstack/react-router';\n\n"
        "async function loadPost() {\n  return { title: 't' };\n}\n\n"
        "function PostComponent() {\n  return <h1>post</h1>;\n}\n\n"
        "function PostError() {\n  return <p>failed</p>;\n}\n\n"
        "export const Route = createFileRoute('/posts/$postId')({\n"
        "  loader: loadPost,\n  component: PostComponent,\n  errorComponent: PostError,\n});\n",
    "tanstack/src/routes/settings/profile.tsx":
        "import { createFileRoute } from '@tanstack/react-router';\n\n"
        "export const Route = createFileRoute('/settings/profile')({\n"
        "  component: () => <h1>profile</h1>,\n});\n",
    # the declared path disagrees with the file location
    "tanstack/src/routes/billing.tsx":
        "import { createFileRoute } from '@tanstack/react-router';\n\n"
        "function Billing() {\n  return <h1>billing</h1>;\n}\n\n"
        "export const Route = createFileRoute('/invoices')({\n  component: Billing,\n});\n",
    # createFileRoute from somewhere else is not the router's
    "tanstack/src/routes/fake.tsx":
        "import { createFileRoute } from '../lib/fake-router';\n\n"
        "function Fake() {\n  return <h1>fake</h1>;\n}\n\n"
        "export const Route = createFileRoute('/fake')({\n  component: Fake,\n});\n",
    "tanstack/src/lib/fake-router.ts":
        "export function createFileRoute(path: string) {\n"
        "  return (options: { component: unknown }) => ({ path, options });\n}\n",
    # excluded by convention: `-` prefixed folders and the generated route tree
    "tanstack/src/routes/-components/Header.tsx": PAGE.format(name="Header"),
    "tanstack/src/routeTree.gen.ts": "export const routeTree = {};\n",
    # ------------------------------------------------------------------ SolidStart
    "solid/package.json": _pkg("solid-app", **{"@solidjs/start": "1.0.0", "solid-js": "1.8.0"}),
    "solid/src/routes/index.tsx": PAGE.format(name="SolidHome"),
    "solid/src/routes/users/[id].tsx": PAGE.format(name="SolidUser"),
    "solid/src/routes/api/items.ts":
        "export async function GET() {\n  return new Response('[]');\n}\n\n"
        "export async function POST() {\n  return new Response(null, { status: 201 });\n}\n",
    "solid/src/components/index.tsx": PAGE.format(name="NotSolidRoute"),
    # ------------------------------------------------------------------ Strapi
    "strapi/package.json": _pkg("strapi-app", **{"@strapi/strapi": "4.25.0"}),
    "strapi/src/api/article/routes/custom.ts":
        "export default {\n  routes: [\n"
        "    {\n      method: 'GET',\n      path: '/articles/featured',\n      handler: 'article.featured',\n    },\n"
        "    {\n      method: 'POST',\n      path: '/articles/:id/publish',\n      handler: 'publisher.publish',\n    },\n"
        "  ],\n};\n",
    "strapi/src/api/article/controllers/article.ts":
        "export default {\n  async featured(ctx: { body: unknown }) {\n    ctx.body = [];\n  },\n};\n",
    "strapi/src/api/article/services/article.ts":
        "export default {\n  async findFeatured() {\n    return [];\n  },\n};\n",
    # not under src/api/<api>/<kind>/
    "strapi/src/extensions/controllers/article.ts": "export default {};\n",
    # ------------------------------------------------------------------ more cases per framework
    "next/app/@modal/(.)photo/[id]/page.tsx": PAGE.format(name="PhotoModal"),
    "next/app/@modal/default.tsx": "export default function ModalDefault() {\n  return null;\n}\n",
    "nuxt/pages/index.vue": "<template>\n  <h1>home</h1>\n</template>\n",
    "nuxt/pages/users/[id].vue":
        "<script setup lang=\"ts\">\nconst route = useRoute();\n</script>\n\n"
        "<template>\n  <p>{{ route.params.id }}</p>\n</template>\n",
    "nuxt/pages/[...slug].vue": "<template>\n  <p>not found</p>\n</template>\n",
    "nuxt/layouts/default.vue": "<template>\n  <div><slot /></div>\n</template>\n",
    "nuxt/components/pages/index.vue": "<template>\n  <p>not a page</p>\n</template>\n",
    "kit/src/routes/+page.svelte": "<h1>home</h1>\n",
    "kit/src/routes/+layout.svelte": "<slot />\n",
    "kit/src/routes/+error.svelte": "<p>failed</p>\n",
    "kit/src/routes/blog/[slug]/+page.svelte":
        "<script lang=\"ts\">\n  export let data: { slug: string };\n</script>\n\n<h1>{data.slug}</h1>\n",
    "kit/src/lib/Card.svelte": "<div><slot /></div>\n",
    "astro/src/pages/index.astro": "---\nconst title = 'Home';\n---\n<h1>{title}</h1>\n",
    "astro/src/pages/posts/[slug].astro":
        "---\nexport function getStaticPaths() {\n  return [{ params: { slug: 'a' } }];\n}\n---\n<article />\n",
    "astro/src/pages/[...rest].astro": "---\n---\n<p>fallback</p>\n",
    "astro/src/pages/_partial.astro": "---\n---\n<p>partial</p>\n",
    "astro/src/components/Card.astro": "---\n---\n<div><slot /></div>\n",
    "rrflat/package.json": _pkg("rr-flat", react="18.3.0", **{"react-router": "7.1.0", "@react-router/dev": "7.1.0",
                                                           "@react-router/fs-routes": "7.1.0"}),
    "rrflat/app/routes.ts":
        "import type { RouteConfig } from '@react-router/dev/routes';\n"
        "import { flatRoutes } from '@react-router/fs-routes';\n\n"
        "export default flatRoutes() satisfies RouteConfig;\n",
    "rrflat/app/routes/_index.tsx": PAGE.format(name="FlatIndex"),
    "rrflat/app/routes/($lang).about.tsx": PAGE.format(name="FlatAbout"),
    "tanstack/src/routes/_app.tsx":
        "import { Outlet, createFileRoute } from '@tanstack/react-router';\n\n"
        "function AppLayout() {\n  return <Outlet />;\n}\n\n"
        "export const Route = createFileRoute('/_app')({\n  component: AppLayout,\n});\n",
    "tanstack/src/routes/_app.dashboard.tsx":
        "import { createFileRoute } from '@tanstack/react-router';\n\n"
        "function Dashboard() {\n  return <h1>dashboard</h1>;\n}\n\n"
        "export const Route = createFileRoute('/_app/dashboard')({\n  component: Dashboard,\n});\n",
    "tanstack/src/routes/files.$.tsx":
        "import { createFileRoute } from '@tanstack/react-router';\n\n"
        "function Files() {\n  return <h1>files</h1>;\n}\n\n"
        "export const Route = createFileRoute('/files/$')({\n  component: Files,\n});\n",
    "tanstack/src/routes/about.lazy.tsx":
        "import { createLazyFileRoute } from '@tanstack/react-router';\n\n"
        "function About() {\n  return <h1>about</h1>;\n}\n\n"
        "export const Route = createLazyFileRoute('/about')({\n  component: About,\n});\n",
    "solid/src/routes/(marketing)/pricing.tsx": PAGE.format(name="SolidPricing"),
    "strapi/src/api/article/routes/article.ts":
        "import { factories } from '@strapi/strapi';\n\n"
        "export default factories.createCoreRouter('api::article.article');\n",
    "strapi/src/api/article/content-types/article/schema.json":
        json.dumps({"kind": "collectionType", "collectionName": "articles",
                    "info": {"singularName": "article", "pluralName": "articles", "displayName": "Article"},
                    "attributes": {"title": {"type": "string"}}}, indent=2) + "\n",
    "strapi/src/api/tag/routes/tag.js":
        "'use strict';\n\nconst { createCoreRouter } = require('@strapi/strapi').factories;\n\n"
        "module.exports = createCoreRouter('api::tag.tag');\n",
    "strapi/src/api/tag/controllers/tag.js":
        "'use strict';\n\nconst { createCoreController } = require('@strapi/strapi').factories;\n\n"
        "module.exports = createCoreController('api::tag.tag');\n",
    "strapi/src/api/tag/content-types/tag/schema.json":
        json.dumps({"kind": "collectionType", "collectionName": "tags",
                    "info": {"singularName": "tag", "pluralName": "tags", "displayName": "Tag"},
                    "attributes": {"name": {"type": "string"}}}, indent=2) + "\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def fw(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw01-file-routes")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw01-ts-file-routes")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    framework = bundle["framework"]
    assert framework["population"]["embedded"] is True
    return framework


def _routes(fw):
    return [r for r in fw["population"]["registrations"] if r["kind"] == "FILE_ROUTE"]


def _exact(fw, symbol, export="default"):
    hits = [r for r in _routes(fw) if r["target"].get("symbol") == symbol and r["attributes"]["route"]["export"] == export]
    assert len(hits) == 1, (symbol, export, hits)
    assert hits[0]["status"] == "EXACT" and hits[0]["target"]["status"] == "EXACT", hits[0]
    assert hits[0]["provenance"]["adapter"] == "ts.file_routes@1", hits[0]
    return hits[0]


def _unresolved(fw, file, export):
    hits = [r for r in _routes(fw) if r["site"]["file"] == file and r["attributes"]["route"]["export"] == export
            and r["status"] != "EXACT"]
    assert len(hits) == 1, (file, export, hits)
    assert hits[0]["status"] == "UNRESOLVED" and not hits[0]["target"].get("symbol"), hits[0]
    return hits[0]


def _check(fw, rows):
    """rows: (target symbol, export, framework, rule, role, method, path)."""
    for symbol, export, framework, rule, role, method, path in rows:
        reg = _exact(fw, symbol, export)
        route = reg["attributes"]["route"]
        got = (reg["framework"], reg["provenance"]["rule"], route["role"], route.get("method"), route.get("path"))
        assert got == (framework, rule, role, method, path), (symbol, export, got)


def _segments(fw, symbol, export="default"):
    return [(s["kind"], s["text"]) for s in _exact(fw, symbol, export)["attributes"]["route"]["segments"]]


NEXT_APP = [
    ("next/app/page.tsx#Home", "default", "nextjs", "next:app_router/page", "page", "GET", "/"),
    ("next/app/layout.tsx#RootLayout", "default", "nextjs", "next:app_router/layout", "layout", None, "/"),
    ("next/app/layout.tsx#generateMetadata", "generateMetadata", "nextjs", "next:app_router/data", "data", None, "/"),
    ("next/app/loading.tsx#Loading", "default", "nextjs", "next:app_router/loading", "loading", None, "/"),
    ("next/app/error.tsx#ErrorBoundary", "default", "nextjs", "next:app_router/error", "error", None, "/"),
    ("next/app/not-found.tsx#NotFound", "default", "nextjs", "next:app_router/not_found", "not_found", None, "/"),
    ("next/app/blog/[slug]/page.tsx#BlogPost", "default", "nextjs", "next:app_router/page", "page", "GET",
     "/blog/:slug"),
    ("next/app/blog/[slug]/page.tsx#generateStaticParams", "generateStaticParams", "nextjs", "next:app_router/data",
     "data", None, "/blog/:slug"),
    ("next/app/(marketing)/about/page.tsx#About", "default", "nextjs", "next:app_router/page", "page", "GET",
     "/about"),
    ("next/app/shop/[...parts]/page.tsx#Shop", "default", "nextjs", "next:app_router/page", "page", "GET",
     "/shop/*parts"),
    ("next/app/docs/[[...path]]/page.tsx#Docs", "default", "nextjs", "next:app_router/page", "page", "GET",
     "/docs/*path?"),
    ("next/app/api/items/route.ts#GET", "GET", "nextjs", "next:app_router/endpoint", "endpoint", "GET", "/api/items"),
    ("next/app/api/items/route.ts#POST", "POST", "nextjs", "next:app_router/endpoint", "endpoint", "POST",
     "/api/items"),
    ("next/app/@modal/(.)photo/[id]/page.tsx#PhotoModal", "default", "nextjs", "next:app_router/page", "page", "GET",
     "/photo/:id"),
    ("next/app/@modal/default.tsx#ModalDefault", "default", "nextjs", "next:app_router/parallel_default",
     "parallel_default", None, "/"),
]
NEXT_PAGES = [
    ("next/pages/legacy.tsx#Legacy", "default", "nextjs", "next:pages_router/page", "page", "GET", "/legacy"),
    ("next/pages/legacy.tsx#getServerSideProps", "getServerSideProps", "nextjs", "next:pages_router/data", "data",
     "GET", "/legacy"),
    ("next/pages/posts/[id].tsx#Post", "default", "nextjs", "next:pages_router/page", "page", "GET", "/posts/:id"),
    ("next/pages/posts/[id].tsx#getStaticProps", "getStaticProps", "nextjs", "next:pages_router/data", "data", "GET",
     "/posts/:id"),
    ("next/pages/posts/[id].tsx#getStaticPaths", "getStaticPaths", "nextjs", "next:pages_router/data", "data", None,
     "/posts/:id"),
    ("next/pages/api/hello.ts#handler", "default", "nextjs", "next:pages_router/endpoint", "endpoint", "*",
     "/api/hello"),
    ("next/pages/_app.tsx#MyApp", "default", "nextjs", "next:pages_router/app", "app", None, None),
    ("next/pages/404.tsx#Custom404", "default", "nextjs", "next:pages_router/error_page", "error_page", None, "/404"),
]
NITRO = [
    ("nuxt/server/api/hello.get.ts#<anonymous#1>", "default", "nuxt", "nuxt:server_api/endpoint", "endpoint", "GET",
     "/api/hello"),
    ("nuxt/server/api/users/[id].ts#<anonymous#1>", "default", "nuxt", "nuxt:server_api/endpoint", "endpoint", "*",
     "/api/users/:id"),
    ("nuxt/server/api/orders/index.post.ts#createOrder", "default", "nuxt", "nuxt:server_api/endpoint", "endpoint",
     "POST", "/api/orders"),
    ("nuxt/server/routes/health.ts#<anonymous#1>", "default", "nuxt", "nuxt:server_routes/endpoint", "endpoint", "*",
     "/health"),
    ("nitro/routes/index.ts#<anonymous#1>", "default", "nitro_h3", "nitro:routes/endpoint", "endpoint", "*", "/"),
    ("nitro/routes/items/[id].delete.ts#<anonymous#1>", "default", "nitro_h3", "nitro:routes/endpoint", "endpoint",
     "DELETE", "/items/:id"),
    ("nitro/api/ping.ts#<anonymous#1>", "default", "nitro_h3", "nitro:api/endpoint", "endpoint", "*", "/api/ping"),
]
NUXT_SFC = [
    ("nuxt/pages/index.vue", "default", "nuxt", "nuxt:pages/page", "page", "GET", "/"),
    ("nuxt/pages/users/[id].vue", "default", "nuxt", "nuxt:pages/page", "page", "GET", "/users/:id"),
    ("nuxt/pages/[...slug].vue", "default", "nuxt", "nuxt:pages/page", "page", "GET", "/*slug"),
    ("nuxt/layouts/default.vue", "default", "nuxt", "nuxt:layouts/layout", "layout", None, "/"),
]
KIT = [
    ("kit/src/routes/+page.svelte", "default", "svelte", "sveltekit:routes/page", "page", "GET", "/"),
    ("kit/src/routes/+layout.svelte", "default", "svelte", "sveltekit:routes/layout", "layout", None, "/"),
    ("kit/src/routes/+error.svelte", "default", "svelte", "sveltekit:routes/error", "error", None, "/"),
    ("kit/src/routes/+layout.server.ts#load", "load", "svelte", "sveltekit:routes/data", "data", "GET", "/"),
    ("kit/src/routes/blog/+page.ts#load", "load", "svelte", "sveltekit:routes/data", "data", "GET", "/blog"),
    ("kit/src/routes/blog/[slug]/+page.svelte", "default", "svelte", "sveltekit:routes/page", "page", "GET",
     "/blog/:slug"),
    ("kit/src/routes/blog/[slug]/+page.server.ts#load", "load", "svelte", "sveltekit:routes/data", "data", "GET",
     "/blog/:slug"),
    ("kit/src/routes/api/items/+server.ts#GET", "GET", "svelte", "sveltekit:routes/endpoint", "endpoint", "GET",
     "/api/items"),
    ("kit/src/routes/api/items/+server.ts#POST", "POST", "svelte", "sveltekit:routes/endpoint", "endpoint", "POST",
     "/api/items"),
    ("kit/src/routes/[[lang]]/pricing/+page.ts#load", "load", "svelte", "sveltekit:routes/data", "data", "GET",
     "/:lang?/pricing"),
    ("kit/src/routes/items/[id=integer]/+server.ts#DELETE", "DELETE", "svelte", "sveltekit:routes/endpoint",
     "endpoint", "DELETE", "/items/:id"),
]
ASTRO = [
    ("astro/src/pages/index.astro", "default", "astro", "astro:pages/page", "page", "GET", "/"),
    ("astro/src/pages/posts/[slug].astro", "default", "astro", "astro:pages/page", "page", "GET", "/posts/:slug"),
    ("astro/src/pages/[...rest].astro", "default", "astro", "astro:pages/page", "page", "GET", "/*rest"),
    ("astro/src/pages/api/posts/[id].json.ts#GET", "GET", "astro", "astro:pages/endpoint", "endpoint", "GET",
     "/api/posts/:id.json"),
    ("astro/src/pages/api/posts/[id].json.ts#DELETE", "DELETE", "astro", "astro:pages/endpoint", "endpoint", "DELETE",
     "/api/posts/:id.json"),
    ("astro/src/pages/rss.xml.ts#GET", "GET", "astro", "astro:pages/endpoint", "endpoint", "GET", "/rss.xml"),
]
REMIX = [
    ("remix/app/root.tsx#App", "default", "react_router", "react_router:flat_routes/root", "root", None, None),
    ("remix/app/routes/_index.tsx#Index", "default", "react_router", "react_router:flat_routes/page", "page", "GET",
     "/"),
    ("remix/app/routes/posts.$postId.tsx#PostRoute", "default", "react_router", "react_router:flat_routes/page",
     "page", "GET", "/posts/:postId"),
    ("remix/app/routes/posts.$postId.tsx#loader", "loader", "react_router", "react_router:flat_routes/data", "data",
     "GET", "/posts/:postId"),
    ("remix/app/routes/posts.$postId.tsx#action", "action", "react_router", "react_router:flat_routes/action",
     "action", "POST", "/posts/:postId"),
    ("remix/app/routes/posts.$postId.tsx#ErrorBoundary", "ErrorBoundary", "react_router",
     "react_router:flat_routes/error", "error", None, "/posts/:postId"),
    ("remix/app/routes/posts_.$postId.edit.tsx#EditPost", "default", "react_router", "react_router:flat_routes/page",
     "page", "GET", "/posts/:postId/edit"),
    ("remix/app/routes/_auth.login.tsx#Login", "default", "react_router", "react_router:flat_routes/page", "page",
     "GET", "/login"),
    # a pathless layout wraps its children; it is not a page at "/"
    ("remix/app/routes/_auth.tsx#AuthLayout", "default", "react_router", "react_router:flat_routes/layout", "layout",
     None, "/"),
    ("remix/app/routes/files.$.tsx#Files", "default", "react_router", "react_router:flat_routes/page", "page", "GET",
     "/files/*"),
    ("remix/app/routes/dashboard/route.tsx#Dashboard", "default", "react_router", "react_router:flat_routes/page",
     "page", "GET", "/dashboard"),
    ("remix/app/routes/api.health.ts#loader", "loader", "react_router", "react_router:flat_routes/data", "data",
     "GET", "/api/health"),
    ("rrflat/app/routes/_index.tsx#FlatIndex", "default", "react_router", "react_router:flat_routes/page", "page",
     "GET", "/"),
    ("rrflat/app/routes/($lang).about.tsx#FlatAbout", "default", "react_router", "react_router:flat_routes/page",
     "page", "GET", "/:lang?/about"),
]
TANSTACK = [
    ("tanstack/src/routes/__root.tsx#RootComponent", "Route.component", "tanstack_router", "tanstack:file_routes/root",
     "root", None, None),
    ("tanstack/src/routes/index.tsx#HomeComponent", "Route.component", "tanstack_router", "tanstack:file_routes/page",
     "page", "GET", "/"),
    ("tanstack/src/routes/posts.$postId.tsx#PostComponent", "Route.component", "tanstack_router",
     "tanstack:file_routes/page", "page", "GET", "/posts/:postId"),
    ("tanstack/src/routes/posts.$postId.tsx#loadPost", "Route.loader", "tanstack_router", "tanstack:file_routes/data",
     "data", "GET", "/posts/:postId"),
    ("tanstack/src/routes/posts.$postId.tsx#PostError", "Route.errorComponent", "tanstack_router",
     "tanstack:file_routes/error", "error", None, "/posts/:postId"),
    ("tanstack/src/routes/settings/profile.tsx#<anonymous#1>", "Route.component", "tanstack_router",
     "tanstack:file_routes/page", "page", "GET", "/settings/profile"),
    ("tanstack/src/routes/billing.tsx#Billing", "Route.component", "tanstack_router", "tanstack:file_routes/page",
     "page", "GET", "/billing"),
    ("tanstack/src/routes/_app.tsx#AppLayout", "Route.component", "tanstack_router", "tanstack:file_routes/layout",
     "layout", None, "/"),
    ("tanstack/src/routes/_app.dashboard.tsx#Dashboard", "Route.component", "tanstack_router",
     "tanstack:file_routes/page", "page", "GET", "/dashboard"),
    ("tanstack/src/routes/files.$.tsx#Files", "Route.component", "tanstack_router", "tanstack:file_routes/page",
     "page", "GET", "/files/*"),
    ("tanstack/src/routes/about.lazy.tsx#About", "Route.component", "tanstack_router", "tanstack:file_routes/page",
     "page", "GET", "/about"),
]
SOLID = [
    ("solid/src/routes/index.tsx#SolidHome", "default", "solid", "solidstart:routes/page", "page", "GET", "/"),
    ("solid/src/routes/users/[id].tsx#SolidUser", "default", "solid", "solidstart:routes/page", "page", "GET",
     "/users/:id"),
    ("solid/src/routes/(marketing)/pricing.tsx#SolidPricing", "default", "solid", "solidstart:routes/page", "page",
     "GET", "/pricing"),
    ("solid/src/routes/api/items.ts#GET", "GET", "solid", "solidstart:routes/endpoint", "endpoint", "GET",
     "/api/items"),
    ("solid/src/routes/api/items.ts#POST", "POST", "solid", "solidstart:routes/endpoint", "endpoint", "POST",
     "/api/items"),
]
STRAPI_CTL = "strapi/src/api/article/controllers/article.ts"
STRAPI_TAG_CTL = "strapi/src/api/tag/controllers/tag.js"
STRAPI = [
    (STRAPI_CTL, "core:find", "strapi", "strapi:api/endpoint", "endpoint", "GET", "/api/articles"),
    (STRAPI_CTL, "core:findOne", "strapi", "strapi:api/endpoint", "endpoint", "GET", "/api/articles/:id"),
    (STRAPI_CTL, "core:create", "strapi", "strapi:api/endpoint", "endpoint", "POST", "/api/articles"),
    (STRAPI_CTL, "core:update", "strapi", "strapi:api/endpoint", "endpoint", "PUT", "/api/articles/:id"),
    (STRAPI_CTL, "core:delete", "strapi", "strapi:api/endpoint", "endpoint", "DELETE", "/api/articles/:id"),
    (STRAPI_CTL, "routes", "strapi", "strapi:api/endpoint", "endpoint", "GET", "/api/articles/featured"),
    # the CommonJS form Strapi's JavaScript generator writes: `module.exports = createCoreRouter('api::tag.tag')`
    (STRAPI_TAG_CTL, "core:find", "strapi", "strapi:api/endpoint", "endpoint", "GET", "/api/tags"),
    (STRAPI_TAG_CTL, "core:findOne", "strapi", "strapi:api/endpoint", "endpoint", "GET", "/api/tags/:id"),
    (STRAPI_TAG_CTL, "core:create", "strapi", "strapi:api/endpoint", "endpoint", "POST", "/api/tags"),
    (STRAPI_TAG_CTL, "core:update", "strapi", "strapi:api/endpoint", "endpoint", "PUT", "/api/tags/:id"),
    (STRAPI_TAG_CTL, "core:delete", "strapi", "strapi:api/endpoint", "endpoint", "DELETE", "/api/tags/:id"),
]
# routes made by the React Router routes.ts config: (target, export, helper, role, method, path)
RR_CONFIG = [
    ("rr/app/pages/home.tsx#HomePage", "default", "index", "page", "GET", "/"),
    ("rr/app/pages/about.tsx#AboutPage", "default", "route", "page", "GET", "/about"),
    ("rr/app/pages/about.tsx#loader", "loader", "route", "data", "GET", "/about"),
    ("rr/app/pages/settings.tsx#SettingsPage", "default", "route", "page", "GET", "/settings"),
    ("rr/app/pages/admin-user.tsx#AdminUser", "default", "route", "page", "GET", "/admin/users/:id"),
]
# module files of a Strapi api (no URL of their own): (file, role, api)
STRAPI_MODULES = [
    ("strapi/src/api/article/controllers/article.ts", "controller", "article"),
    ("strapi/src/api/article/services/article.ts", "service", "article"),
    ("strapi/src/api/tag/controllers/tag.js", "controller", "tag"),
]
NOT_ASSERTED = set()


def test_next_app_router(fw):
    _check(fw, NEXT_APP)
    assert _segments(fw, "next/app/(marketing)/about/page.tsx#About") == [("group", "(marketing)"), ("static", "about")]
    assert _segments(fw, "next/app/blog/[slug]/page.tsx#BlogPost") == [("static", "blog"), ("dynamic", "[slug]")]
    assert _segments(fw, "next/app/shop/[...parts]/page.tsx#Shop") == [("static", "shop"), ("catch_all", "[...parts]")]
    assert _segments(fw, "next/app/docs/[[...path]]/page.tsx#Docs") == \
        [("static", "docs"), ("optional_catch_all", "[[...path]]")]
    modal = _exact(fw, "next/app/@modal/(.)photo/[id]/page.tsx#PhotoModal")["attributes"]["route"]
    assert (modal["parallel_slot"], modal["intercepting"]) == ("@modal", True)
    assert [s["kind"] for s in modal["segments"]] == ["parallel", "intercept", "dynamic"]


def test_next_pages_router(fw):
    _check(fw, NEXT_PAGES)
    assert _segments(fw, "next/pages/posts/[id].tsx#Post") == [("static", "posts"), ("dynamic", "[id]")]


def test_route_join_keys(fw):
    """The http join key: canonical parameter names, `*` for any method, `~` when an optional segment makes the
    path two URL shapes; only pages / endpoints / data / actions with a method carry one."""
    def join(symbol, export="default"):
        return _exact(fw, symbol, export)["attributes"]["route"].get("join")

    assert join("next/app/page.tsx#Home") == "http:GET:/"
    assert join("next/app/blog/[slug]/page.tsx#BlogPost") == "http:GET:/blog/:id"
    assert join("next/app/api/items/route.ts#POST", "POST") == "http:POST:/api/items"
    assert join("next/pages/api/hello.ts#handler") == "http:*:/api/hello"
    assert join("next/app/docs/[[...path]]/page.tsx#Docs") == "http:GET:~/docs/*path"
    assert join("kit/src/routes/[[lang]]/pricing/+page.ts#load", "load") == "http:GET:~/:id/pricing"
    assert join("remix/app/routes/posts.$postId.tsx#action", "action") == "http:POST:/posts/:id"
    assert join("next/app/layout.tsx#RootLayout") is None
    assert join("next/app/blog/[slug]/page.tsx#generateStaticParams", "generateStaticParams") is None
    assert join("next/pages/posts/[id].tsx#getStaticPaths", "getStaticPaths") is None


def test_a_wrapped_verb_export_is_unresolved_and_a_route_file_without_exports_is_a_diagnostic(fw):
    reg = _unresolved(fw, "next/app/api/wrapped/route.ts", "GET")
    route = reg["attributes"]["route"]
    assert (route["role"], route["method"], route["path"]) == ("endpoint", "GET", "/api/wrapped")
    assert reg["target"]["reason"] == "dynamic_expression"
    # the function handed to the wrapper is not reported as the route's target
    assert not [r for r in _routes(fw) if r["target"].get("symbol") == "next/app/api/wrapped/route.ts#handler"]
    missing = {(d["site"]["file"], d["raw"]) for d in fw["population"]["diagnostics"]
               if d["kind"] == "FILE_ROUTE" and d["reason"] == "export_missing"}
    assert missing == {("next/app/api/empty/route.ts", "endpoint:verb_exports"),
                       ("kit/src/routes/api/none/+server.ts", "endpoint:verb_exports"),
                       ("tanstack/src/routes/fake.tsx", "page:createFileRoute")}
    # an export of a route file that is not a verb is not a route
    assert not [r for r in _routes(fw) if r["target"].get("symbol") == "next/app/api/items/route.ts#helper"]


def test_nitro_handlers_in_nuxt_and_standalone(fw):
    _check(fw, NITRO)
    anonymous = _exact(fw, "nuxt/server/api/hello.get.ts#<anonymous#1>")["attributes"]["handler"]
    assert anonymous == {"anonymous": True, "wrapper": "defineEventHandler"}
    named = _exact(fw, "nuxt/server/api/orders/index.post.ts#createOrder")["attributes"]["handler"]
    assert named == {"wrapper": "defineEventHandler"}
    # `const remove = eventHandler(..); export default remove`
    bound = _exact(fw, "nitro/routes/items/[id].delete.ts#<anonymous#1>")["attributes"]["handler"]
    assert bound == {"anonymous": True, "wrapper": "eventHandler"}
    # a project function named like the wrapper proves nothing about its argument
    custom = _unresolved(fw, "nuxt/server/api/custom.ts", "default")
    assert custom["attributes"]["route"]["path"] == "/api/custom" and custom["target"]["reason"] == "dynamic_expression"


def test_nuxt_pages_and_layouts_are_the_sfc_files(fw):
    _check(fw, NUXT_SFC)
    for symbol, *_ in NUXT_SFC:
        assert _exact(fw, symbol)["target"]["target_kind"] == "file"
    assert _exact(fw, "nuxt/layouts/default.vue")["attributes"]["route"]["layout"] == "default"


def test_sveltekit_routes(fw):
    _check(fw, KIT)
    assert _exact(fw, "kit/src/routes/+page.svelte")["target"]["target_kind"] == "file"
    optional = _exact(fw, "kit/src/routes/[[lang]]/pricing/+page.ts#load", "load")["attributes"]["route"]["segments"]
    assert [(s["kind"], s.get("name")) for s in optional] == [("optional", "lang"), ("static", None)]
    matcher = _exact(fw, "kit/src/routes/items/[id=integer]/+server.ts#DELETE", "DELETE")["attributes"]["route"]
    assert matcher["segments"][-1] == {"kind": "dynamic", "text": "[id=integer]", "name": "id", "matcher": "integer"}
    # `export const actions = {..}` is a form-action route whose target is not one callable
    actions = _unresolved(fw, "kit/src/routes/blog/[slug]/+page.server.ts", "actions")
    route = actions["attributes"]["route"]
    assert (route["role"], route["method"], route["path"]) == ("action", "POST", "/blog/:slug")


def test_astro_pages_and_endpoints(fw):
    _check(fw, ASTRO)
    assert _exact(fw, "astro/src/pages/index.astro")["target"]["target_kind"] == "file"


def test_remix_flat_routes(fw):
    _check(fw, REMIX)
    assert _segments(fw, "remix/app/routes/_auth.login.tsx#Login") == [("pathless", "_auth"), ("static", "login")]
    assert _segments(fw, "remix/app/routes/_index.tsx#Index") == [("index", "_index")]
    unnested = _exact(fw, "remix/app/routes/posts_.$postId.edit.tsx#EditPost")["attributes"]["route"]["segments"]
    assert unnested[0] == {"kind": "static", "text": "posts_", "unnested": True}
    assert _segments(fw, "rrflat/app/routes/($lang).about.tsx#FlatAbout") == [("optional", "($lang)"), ("static", "about")]


def _config_line(target_rel):
    """1-based line of the routes.ts call that names `target_rel`."""
    return next(i for i, ln in enumerate(FILES["rr/app/routes.ts"].splitlines(), 1) if target_rel in ln)


def test_react_router_routes_config(fw):
    for symbol, export, helper, role, method, path in RR_CONFIG:
        reg = _exact(fw, symbol, export)
        route = reg["attributes"]["route"]
        got = (reg["framework"], reg["mechanism"], route["config_file"], route["config_helper"], route["role"],
               route.get("method"), route.get("path"))
        assert got == ("react_router", "config_file", "rr/app/routes.ts", helper, role, method, path), (symbol, got)
        assert reg["site"]["registrar"] == "react_router:routes.ts/" + helper
        if export == "default":
            # the registration site is the config call, and the rule is the config's, not the file convention's
            assert reg["site"]["file"] == "rr/app/routes.ts", (symbol, reg["site"])
            assert reg["site"]["line"] == _config_line(symbol.split("#")[0][len("rr/app/"):]), (symbol, reg["site"])
            assert reg["provenance"]["rule"] == "react_router:routes.ts/" + role, (symbol, reg["provenance"])
    shell =_exact(fw, "rr/app/layouts/shell.tsx#Shell")["attributes"]["route"]
    assert (shell["role"], shell["config_helper"], shell.get("method"), shell.get("join")) == ("layout", "layout", None, None)
    # a configured module that does not exist
    gone = _unresolved(fw, "rr/app/routes.ts", "default")
    assert (gone["target"]["reason"], gone["target"]["raw"]) == ("string_target_unmatched", "pages/gone.tsx")
    assert gone["attributes"]["route"]["path"] == "/gone"
    # routes.ts without flatRoutes() is the only source of routes: app/routes/ files are plain modules
    assert not [r for r in _routes(fw) if "rr/app/routes/ignored.tsx" in json.dumps(r)]


def test_tanstack_file_routes(fw):
    _check(fw, TANSTACK)

    def route(symbol):
        return _exact(fw, symbol, "Route.component")["attributes"]["route"]

    post = route("tanstack/src/routes/posts.$postId.tsx#PostComponent")
    assert (post["declared_path"], post["path_cross_check"]) == ("/posts/$postId", "match")
    assert route("tanstack/src/routes/_app.dashboard.tsx#Dashboard")["path_cross_check"] == "match"
    assert route("tanstack/src/routes/files.$.tsx#Files")["path_cross_check"] == "match"
    # the path written in createFileRoute() disagrees with the file's location: the file decides, and it is said
    billing = route("tanstack/src/routes/billing.tsx#Billing")
    assert (billing["declared_path"], billing["path_cross_check"]) == ("/invoices", "mismatch")
    assert route("tanstack/src/routes/about.lazy.tsx#About")["lazy"] is True
    assert route("tanstack/src/routes/settings/profile.tsx#<anonymous#1>")["export"] == "Route.component"
    inline = _exact(fw, "tanstack/src/routes/settings/profile.tsx#<anonymous#1>", "Route.component")
    assert inline["attributes"]["handler"] == {"anonymous": True}
    # createFileRoute imported from a project module registers nothing
    assert not [r for r in _routes(fw) if r["site"]["file"] == "tanstack/src/routes/fake.tsx"]


def test_solidstart_routes(fw):
    _check(fw, SOLID)


def test_strapi_routes_and_modules(fw):
    _check(fw, STRAPI)
    core = _exact(fw, STRAPI_CTL, "core:findOne")
    assert core["site"]["registrar"] == "strapi:createCoreRouter" and core["target"]["target_kind"] == "file"
    assert core["site"]["file"] == "strapi/src/api/article/routes/article.ts"
    assert core["attributes"]["route"]["handler"] == "api::article.article.findOne"
    custom = _exact(fw, STRAPI_CTL, "routes")
    assert custom["site"]["file"] == "strapi/src/api/article/routes/custom.ts"
    assert custom["attributes"]["route"]["handler"] == "article.featured"
    # a handler naming a controller that does not exist
    publish = _unresolved(fw, "strapi/src/api/article/routes/custom.ts", "routes")
    assert (publish["target"]["raw"], publish["target"]["reason"]) == ("publisher.publish", "string_target_unmatched")
    assert (publish["attributes"]["route"]["method"], publish["attributes"]["route"]["path"]) == \
        ("POST", "/api/articles/:id/publish")
    for file, role, api in STRAPI_MODULES:
        reg = _exact(fw, file, "module")
        route = reg["attributes"]["route"]
        assert (reg["framework"], route["role"], route["api"], route.get("method"), route.get("join")) == \
            ("strapi", role, api, None, None)
        assert "path" not in route, (file, route)       # a module file has no URL of its own
    links = _exact(fw, "remix/app/root.tsx#links", "links")["attributes"]["route"]
    assert "path" not in links and "join" not in links  # nor has an export of the root module


def test_every_route_is_accounted_for(fw):
    """Nothing beyond the expected routes: look-alikes outside a routing directory, excluded files (private folders,
    underscore / dash prefixes, generated files) and the same trees in a scope that declares no framework report
    nothing."""
    expected = {(row[0], row[1]) for table in (NEXT_APP, NEXT_PAGES, NITRO, NUXT_SFC, KIT, ASTRO, REMIX, TANSTACK,
                                               SOLID, STRAPI, RR_CONFIG) for row in table}
    expected |= {(file, "module") for file, _role, _api in STRAPI_MODULES}
    expected |= {("rr/app/layouts/shell.tsx#Shell", "default"), ("remix/app/root.tsx#links", "links")}
    actual = {(r["target"]["symbol"], r["attributes"]["route"]["export"]) for r in _routes(fw) if r["status"] == "EXACT"}
    assert actual - NOT_ASSERTED == expected
    unresolved = {(r["site"]["file"], r["attributes"]["route"]["export"]) for r in _routes(fw) if r["status"] != "EXACT"}
    assert unresolved == {("next/app/api/wrapped/route.ts", "GET"), ("nuxt/server/api/custom.ts", "default"),
                          ("kit/src/routes/blog/[slug]/+page.server.ts", "actions"), ("rr/app/routes.ts", "default"),
                          ("strapi/src/api/article/routes/custom.ts", "routes")}
    assert not [r for r in _routes(fw) if r["site"]["file"].startswith("plain/")]
    assert not [d for d in fw["population"]["diagnostics"] if d["kind"] == "FILE_ROUTE"
                and d["site"]["file"].startswith("plain/")]


def test_summary_counts_and_relations(fw):
    regs = fw["population"]["registrations"]
    assert fw["population"]["complete"] is True
    assert fw["summary"]["registrations_by_kind"]["FILE_ROUTE"] == len(_routes(fw))
    assert fw["summary"]["registrations_total"] == len(regs)
    assert set(fw["summary"]["frameworks_detected"]) >= {"nextjs", "nuxt", "nitro_h3", "svelte", "astro",
                                                         "react_router", "tanstack_router", "solid", "strapi"}
    # every EXACT route registers its target, and nothing else does
    registers = {(rel["src"], rel["dst"]) for rel in fw["population"]["relations"] if rel["kind"] == "REGISTERS"}
    assert registers == {(r["id"], r["target"]["symbol"]) for r in _routes(fw) if r["status"] == "EXACT"}
