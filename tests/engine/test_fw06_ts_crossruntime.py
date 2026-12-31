# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-runtime clients and server functions (analyzer/framework/ts_crossruntime.py).

  web/     a Next.js app: route handlers called by `fetch` (default and explicit method), by `axios.get` and by a
           module-scope `axios.create({ baseURL })` instance; a URL no route serves; a `'use server'` module
           whose exported functions are server actions, called from a `'use client'` module; a project function
           named fetch and a shadowed fetch (no client site)
  rpc/     a tRPC router and a `createTRPCReact` proxy: `trpc.post.list.useQuery()` -> procedure `post.list`;
           a procedure path the router does not have
  desktop/ Tauri `invoke('cmd')` from `@tauri-apps/api/core` (no Rust side in the repository), a plugin command,
           and an `invoke` from a project module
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


FILES = {
    # ------------------------------------------------------------------ Next.js: http clients + server actions
    "web/package.json": _pkg("web-app", next="14.2.0", react="18.3.0", axios="1.7.0", **{"react-dom": "18.3.0"}),
    "web/app/api/items/route.ts":
        "import { NextResponse } from 'next/server';\n\n"
        "export async function GET() {\n  return NextResponse.json([]);\n}\n\n"
        "export async function POST(request: Request) {\n"
        "  return NextResponse.json(await request.json(), { status: 201 });\n}\n",
    "web/app/api/items/[id]/route.ts":
        "import { NextResponse } from 'next/server';\n\n"
        "export async function DELETE() {\n  return new NextResponse(null, { status: 204 });\n}\n",
    "web/app/actions.ts":
        "'use server';\n\n"
        "export async function saveItem(name: string) {\n  return { name };\n}\n\n"
        "export async function removeItem(id: number) {\n  return id;\n}\n\n"
        "function audit(name: string) {\n  return name;\n}\n\n"
        "audit('boot');\n",
    "web/app/ItemList.tsx":
        "'use client';\n\n"
        "import axios from 'axios';\n"
        "import { saveItem } from './actions';\n\n"
        "const api = axios.create({ baseURL: '/api' });\n\n"
        "export async function loadItems() {\n"
        "  const response = await fetch('/api/items');\n"
        "  return response.json();\n}\n\n"
        "export async function createItem(name: string) {\n"
        "  await fetch('/api/items', { method: 'POST', body: JSON.stringify({ name }) });\n"
        "  return saveItem(name);\n}\n\n"
        "export async function reloadItems() {\n"
        "  return axios.get('/api/items');\n}\n\n"
        "export async function deleteItem(id: number) {\n"
        "  return api.delete(`/items/${id}`);\n}\n\n"
        "export async function loadReport() {\n"
        "  return fetch('/api/reports');\n}\n\n"
        "export default function ItemList() {\n  return <ul />;\n}\n",
    # `fetch` here is a project function, and a parameter named fetch shadows the global
    "web/lib/local.ts":
        "import { fetch } from './http';\n\n"
        "export function loadLocal() {\n  return fetch('/api/items');\n}\n",
    "web/lib/shadow.ts":
        "export function loadWith(fetch: (url: string) => unknown) {\n  return fetch('/api/items');\n}\n",
    "web/lib/http.ts": "export function fetch(url: string) {\n  return url;\n}\n",
    # ------------------------------------------------------------------ tRPC client
    "rpc/package.json": _pkg("rpc-app", react="18.3.0", **{"@trpc/server": "10.45.0", "@trpc/react-query": "10.45.0"}),
    "rpc/src/server/trpc.ts":
        "import { initTRPC } from '@trpc/server';\n\n"
        "const t = initTRPC.create();\n\n"
        "export const router = t.router;\n"
        "export const publicProcedure = t.procedure;\n",
    "rpc/src/server/root.ts":
        "import { publicProcedure, router } from './trpc';\n\n"
        "async function listPosts() {\n  return [];\n}\n\n"
        "const postRouter = router({\n"
        "  list: publicProcedure.query(listPosts),\n"
        "  create: publicProcedure.mutation(async () => ({ id: 1 })),\n"
        "});\n\n"
        "export const appRouter = router({\n  post: postRouter,\n});\n\n"
        "export type AppRouter = typeof appRouter;\n",
    "rpc/src/client/trpc.ts":
        "import { createTRPCReact } from '@trpc/react-query';\n"
        "import type { AppRouter } from '../server/root';\n\n"
        "export const trpc = createTRPCReact<AppRouter>();\n",
    "rpc/src/client/Posts.tsx":
        "import { trpc } from './trpc';\n\n"
        "export function Posts() {\n"
        "  const posts = trpc.post.list.useQuery();\n"
        "  const create = trpc.post.create.useMutation();\n"
        "  const stats = trpc.stats.daily.useQuery();\n"
        "  return <ul data-count={String(posts.data)} data-busy={String(create.isLoading)} data-stats={String(stats.data)} />;\n"
        "}\n",
    # ------------------------------------------------------------------ Tauri client
    "desktop/package.json": _pkg("desktop-app", **{"@tauri-apps/api": "2.0.0"}),
    "desktop/src/commands.ts":
        "import { invoke } from '@tauri-apps/api/core';\n\n"
        "export function greet(name: string) {\n  return invoke('greet', { name });\n}\n\n"
        "export function readText(path: string) {\n  return invoke('plugin:fs|read_text_file', { path });\n}\n",
    "desktop/src/local.ts":
        "import { invoke } from './bridge';\n\n"
        "export function ping() {\n  return invoke('ping');\n}\n",
    "desktop/src/bridge.ts": "export function invoke(command: string) {\n  return command;\n}\n",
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
    tmp = tmp_path_factory.mktemp("fw06-crossruntime")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw06-ts-crossruntime")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    framework = bundle["framework"]
    assert framework["population"]["embedded"] is True
    return framework


def _calls(fw):
    out = {}
    for c in fw["population"]["cross_runtime"]["calls"]:
        key = (c["client"]["caller_symbol"], c["client"]["line"])
        assert key not in out, key
        out[key] = c
    return out


def _row(call):
    return (call["channel"], call["client"]["client"], call["key"], call["key_status"], call["status"],
            call.get("reason"), (call.get("server") or {}).get("handler"))


LIST = "web/app/ItemList.tsx#"
ROUTE = "web/app/api/items/route.ts#"


def test_http_clients_join_route_handlers(fw):
    calls = _calls(fw)
    got = {key: _row(c) for key, c in calls.items() if c["channel"] == "http"}
    assert got == {
        (LIST + "loadItems", 9): ("http", "fetch", "http:GET:/api/items", "EXACT", "EXACT", None, ROUTE + "GET"),
        # `fetch(url, { method: 'POST' })`
        (LIST + "createItem", 14): ("http", "fetch", "http:POST:/api/items", "EXACT", "EXACT", None, ROUTE + "POST"),
        (LIST + "reloadItems", 19): ("http", "axios:get", "http:GET:/api/items", "EXACT", "EXACT", None, ROUTE + "GET"),
        # `api.delete(`/items/${id}`)` on `axios.create({ baseURL: '/api' })`: the base is applied, and a template
        # URL never joins (the matching route is only a hint)
        (LIST + "deleteItem", 23): ("http", "axios.create:delete", "http:DELETE:~/api/items/:id", "PARTIAL",
                                    "UNRESOLVED", "partial_key", None),
        # a URL no route of the repository serves
        (LIST + "loadReport", 27): ("http", "fetch", "http:GET:/api/reports", "EXACT", "UNRESOLVED",
                                    "no_server_registration", None),
    }
    exact = calls[(LIST + "createItem", 14)]
    assert exact["server"]["framework"] == "nextjs" and exact["server"]["handler_status"] == "EXACT"
    assert exact["server"]["registration"].startswith("fw:nextjs:FILE_ROUTE:web/app/api/items/route.ts#POST")
    assert calls[(LIST + "deleteItem", 23)]["pattern_candidates"] == \
        ["fw:nextjs:FILE_ROUTE:web/app/api/items/[id]/route.ts#DELETE:endpoint:DELETE#1"]
    # a project function named fetch and a parameter named fetch are not the global fetch
    sites = {s["site"]["file"] for s in fw["population"]["client_sites"]}
    assert not sites & {"web/lib/local.ts", "web/lib/shadow.ts"}


def test_server_actions(fw):
    actions = {r["target"]["symbol"]: r for r in fw["population"]["registrations"]
               if r["kind"] == "RPC_IMPLEMENTATION" and r["framework"] == "nextjs"}
    # every exported function of the `'use server'` module, not its private helper
    assert set(actions) == {"web/app/actions.ts#saveItem", "web/app/actions.ts#removeItem"}
    save = actions["web/app/actions.ts#saveItem"]
    assert (save["status"], save["provenance"]["rule"], save["attributes"]["rpc"]) == \
        ("EXACT", "react.use_server.module",
         {"protocol": "server_action", "directive_scope": "module", "join": "fn:web/app/actions.ts#saveItem"})
    call = _calls(fw)[(LIST + "createItem", 15)]
    assert _row(call) == ("server_action", "nextjs:server_function_call", "fn:web/app/actions.ts#saveItem", "EXACT",
                          "EXACT", None, "web/app/actions.ts#saveItem")
    assert call["attributes"] == {"client_module": "use_client"}
    assert call["server"]["registration"] == save["id"]


def test_trpc_proxy_calls(fw):
    posts = "rpc/src/client/Posts.tsx#Posts"
    got = {key: _row(c) for key, c in _calls(fw).items() if c["channel"] == "trpc"}
    assert got == {
        (posts, 4): ("trpc", "@trpc/react-query:createTRPCReact.useQuery", "trpc:post.list", "EXACT", "EXACT", None,
                     "rpc/src/server/root.ts#listPosts"),
        (posts, 5): ("trpc", "@trpc/react-query:createTRPCReact.useMutation", "trpc:post.create", "EXACT", "EXACT",
                     None, "rpc/src/server/root.ts#<anonymous#1>"),
        # a procedure path the router does not have
        (posts, 6): ("trpc", "@trpc/react-query:createTRPCReact.useQuery", "trpc:stats.daily", "EXACT", "UNRESOLVED",
                     "no_server_registration", None),
    }
    assert _calls(fw)[(posts, 4)]["attributes"] == {"operation": "useQuery", "procedure": "post.list"}


def test_tauri_invoke(fw):
    got = {key: _row(c) for key, c in _calls(fw).items() if c["channel"] == "tauri"}
    client = "@tauri-apps/api/core:invoke"
    assert got == {
        # no Rust command in this repository
        ("desktop/src/commands.ts#greet", 4): ("tauri", client, "tauri:greet", "EXACT", "UNRESOLVED",
                                               "no_server_registration", None),
        ("desktop/src/commands.ts#readText", 8): ("tauri", client, "tauri:plugin:fs|read_text_file", "EXACT",
                                                  "EXTERNAL", "tauri_plugin_command", None),
    }
    # `invoke` imported from a project module
    assert not [s for s in fw["population"]["client_sites"] if s["site"]["file"] == "desktop/src/local.ts"]


def test_client_sites_and_summary(fw):
    sites = fw["population"]["client_sites"]
    assert len(sites) == 11 and all(s["provenance"]["adapter"] == "ts.crossruntime@1" for s in sites)
    by_channel = {}
    for s in sites:
        by_channel[s["channel"]] = by_channel.get(s["channel"], 0) + 1
    assert by_channel == {"http": 5, "server_action": 1, "trpc": 3, "tauri": 2}
    summary = fw["population"]["cross_runtime"]["summary"]
    assert summary["calls_by_status"] == {"AMBIGUOUS": 0, "EXACT": 6, "EXTERNAL": 1, "UNRESOLVED": 4}
    assert summary["calls_total"] == 11 and summary["relations_total"] == 6
    assert fw["summary"]["cross_runtime_calls_by_status"] == summary["calls_by_status"]
