# SPDX-License-Identifier: AGPL-3.0-only
"""Unique-semantics adapters (analyzer/framework/ts_unique.py, `ts.unique@1`).

One npm scope per library:

  redux/    Redux Toolkit: createSlice reducers (method, arrow, function reference, `{reducer, prepare}`) ->
            EVENT_SUBSCRIBER on `<slice>/<reducer>`; extraReducers addCase (thunk lifecycle, literal type);
            createAsyncThunk payload creator; `dispatch(<generated action creator>)` -> EVENT_PUBLISHES; a
            project `createSlice`, and a dispatch of a plain function
  query/    TanStack Query: useQuery / useMutation subscribers keyed by the rendered query key (exact and partial),
            v4 positional form, invalidateQueries / setQueryData publishers on a proven client, a project
            `useQuery`, and an `invalidateQueries` on an object that is no client
  adonis/   AdonisJS v6 routes on the router service: controller tuples (imported class, lazy `#controllers`
            import through the package.json imports map), group prefixes, an inline closure, a method the
            controller does not declare, a v5-style IoC string, and a project `router`
  vite/     index.html (and rollupOptions.input html) module scripts -> RUNTIME_ENTRY html_entry
  novite/   an index.html in a scope without Vite: nothing
  strapi/   content-type schema.json -> ORM_ENTITY + relation attributes -> ORM_RELATION
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"


def _pkg(name, extra=None, **deps):
    data = {"name": name, "version": "1.0.0", "private": True, "dependencies": deps}
    data.update(extra or {})
    return json.dumps(data, indent=2) + "\n"


def _schema(collection, singular, plural, attributes):
    return json.dumps({"kind": "collectionType", "collectionName": collection,
                       "info": {"singularName": singular, "pluralName": plural, "displayName": singular.title()},
                       "attributes": attributes}, indent=2) + "\n"


FILES = {
    # ------------------------------------------------------------------ Redux Toolkit
    "redux/package.json": _pkg("redux-app", react="18.3.0", **{"@reduxjs/toolkit": "2.2.0", "react-redux": "9.1.0"}),
    "redux/src/todosSlice.ts":
        "import { createAsyncThunk, createSlice } from '@reduxjs/toolkit';\n"
        "import type { PayloadAction } from '@reduxjs/toolkit';\n\n"
        "interface TodosState {\n  items: string[];\n}\n\n"
        "const initialState: TodosState = { items: [] };\n\n"
        "export const fetchTodos = createAsyncThunk('todos/fetch', async () => {\n"
        "  const response = await fetch('/api/todos');\n"
        "  return (await response.json()) as string[];\n"
        "});\n\n"
        "function clearAll(state: TodosState) {\n  state.items = [];\n}\n\n"
        "function markLoading(state: TodosState) {\n  state.items = [];\n}\n\n"
        "const todosSlice = createSlice({\n"
        "  name: 'todos',\n"
        "  initialState,\n"
        "  reducers: {\n"
        "    added(state, action: PayloadAction<string>) {\n      state.items.push(action.payload);\n    },\n"
        "    removed: (state, action: PayloadAction<string>) => {\n"
        "      state.items = state.items.filter((item) => item !== action.payload);\n    },\n"
        "    cleared: clearAll,\n"
        "    renamed: {\n"
        "      reducer(state, action: PayloadAction<string>) {\n        state.items[0] = action.payload;\n      },\n"
        "      prepare(text: string) {\n        return { payload: text.trim() };\n      },\n"
        "    },\n"
        "  },\n"
        "  extraReducers: (builder) => {\n"
        "    builder.addCase(fetchTodos.fulfilled, (state, action) => {\n      state.items = action.payload;\n    });\n"
        "    builder.addCase('session/reset', (state) => {\n      state.items = [];\n    });\n"
        "    builder\n"
        "      .addCase(fetchTodos.pending, markLoading)\n"
        "      .addCase(fetchTodos.rejected, (state) => {\n        state.items = [];\n      });\n"
        "  },\n"
        "});\n\n"
        "export const { added, removed } = todosSlice.actions;\n"
        "export function resetTodos(dispatch: (action: unknown) => void) {\n"
        "  dispatch(todosSlice.actions.cleared());\n}\n\n"
        "export default todosSlice.reducer;\n",
    "redux/src/TodoForm.tsx":
        "import { useDispatch } from 'react-redux';\n"
        "import { added, fetchTodos } from './todosSlice';\n"
        "import { track } from './analytics';\n\n"
        "export function TodoForm() {\n"
        "  const dispatch = useDispatch<any>();\n"
        "  const submit = () => {\n    dispatch(added('milk'));\n  };\n"
        "  const reload = () => {\n    dispatch(fetchTodos());\n  };\n"
        "  const log = () => {\n    dispatch(track('form'));\n  };\n"
        "  return (\n    <form onSubmit={submit} onReset={reload} onClick={log}>\n      <button>add</button>\n    </form>\n  );\n"
        "}\n",
    # a plain function handed to dispatch is not a generated action creator
    "redux/src/analytics.ts":
        "export function track(name: string) {\n  return { type: 'analytics/track', payload: name };\n}\n",
    # a project function named createSlice is not Redux Toolkit's
    "redux/src/legacy.ts":
        "function createSlice(options: { name: string; reducers: Record<string, () => void> }) {\n  return options;\n}\n\n"
        "export const legacy = createSlice({\n  name: 'legacy',\n  reducers: {\n    touched() {},\n  },\n});\n",
    # ------------------------------------------------------------------ TanStack Query
    "query/package.json": _pkg("query-app", react="18.3.0", **{"@tanstack/react-query": "5.40.0"}),
    "query/src/todos.ts":
        "import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';\n\n"
        "async function fetchTodos() {\n  return [] as string[];\n}\n\n"
        "async function fetchTodo(id: number) {\n  return String(id);\n}\n\n"
        "async function saveTodo(text: string) {\n  return text;\n}\n\n"
        "export function useTodos() {\n"
        "  return useQuery({ queryKey: ['todos'], queryFn: fetchTodos });\n}\n\n"
        "export function useTodo(id: number) {\n"
        "  return useQuery({ queryKey: ['todo', id], queryFn: () => fetchTodo(id) });\n}\n\n"
        "export function useSaveTodo() {\n"
        "  const queryClient = useQueryClient();\n"
        "  return useMutation({\n"
        "    mutationKey: ['saveTodo'],\n"
        "    mutationFn: saveTodo,\n"
        "    onSuccess: () => {\n"
        "      queryClient.invalidateQueries({ queryKey: ['todos'] });\n"
        "      queryClient.setQueryData(['draft'], null);\n"
        "    },\n"
        "  });\n}\n\n"
        "export function useLegacyStats() {\n"
        "  return useQuery(['stats'], fetchTodos);\n}\n",
    # `useQuery` from a project module, and a look-alike object with invalidateQueries
    "query/src/local.ts":
        "import { useQuery } from './hooks';\n\n"
        "const cache = {\n  invalidateQueries(options: { queryKey: string[] }) {\n    return options;\n  },\n};\n\n"
        "export function useLocal() {\n"
        "  cache.invalidateQueries({ queryKey: ['local'] });\n"
        "  return useQuery({ queryKey: ['local'], queryFn: () => 1 });\n}\n",
    "query/src/hooks.ts":
        "export function useQuery(options: { queryKey: string[]; queryFn: () => number }) {\n  return options.queryFn();\n}\n",
    # ------------------------------------------------------------------ AdonisJS
    "adonis/package.json": _pkg("adonis-app", {"type": "module", "imports": {"#controllers/*": "./app/controllers/*.js"}},
                                **{"@adonisjs/core": "6.9.0"}),
    "adonis/start/routes.ts":
        "import router from '@adonisjs/core/services/router';\n"
        "import HealthController from '#controllers/health_controller';\n\n"
        "const UsersController = () => import('#controllers/users_controller');\n\n"
        "router.get('/health', [HealthController, 'check']);\n"
        "router.get('/users', [UsersController, 'index']);\n"
        "router.post('/users', [UsersController, 'store']);\n"
        "router.delete('/users/:id', [UsersController, 'destroy']);\n"
        "router.get('/ping', async () => {\n  return 'pong';\n});\n"
        "router.get('/legacy', 'LegacyController.index');\n\n"
        "router\n"
        "  .group(() => {\n"
        "    router.get('/stats', [UsersController, 'index']);\n"
        "  })\n"
        "  .prefix('/admin');\n",
    "adonis/app/controllers/users_controller.ts":
        "export default class UsersController {\n"
        "  async index() {\n    return [];\n  }\n\n"
        "  async store() {\n    return { created: true };\n  }\n"
        "}\n",
    "adonis/app/controllers/health_controller.ts":
        "export default class HealthController {\n  async check() {\n    return { ok: true };\n  }\n}\n",
    # a project object named router is not the Adonis router service
    "adonis/app/jobs.ts":
        "import router from './job_router';\n\n"
        "router.get('/jobs', () => 'jobs');\n",
    "adonis/app/job_router.ts":
        "const router = {\n  get(path: string, handler: () => string) {\n    return [path, handler];\n  },\n};\n\n"
        "export default router;\n",
    # ------------------------------------------------------------------ Vite
    "vite/package.json": _pkg("vite-app", vite="5.2.0"),
    "vite/index.html":
        "<!doctype html>\n<html>\n  <head>\n    <script src=\"/legacy.js\"></script>\n  </head>\n  <body>\n"
        "    <div id=\"app\"></div>\n"
        "    <script type=\"module\" src=\"/src/main.ts\"></script>\n"
        "    <script type=\"module\" src=\"/src/missing.ts\"></script>\n"
        "    <script type=\"module\" src=\"https://cdn.example.com/widget.js\"></script>\n"
        "  </body>\n</html>\n",
    "vite/admin/index.html":
        "<!doctype html>\n<html>\n  <body>\n    <script type=\"module\" src=\"./admin.ts\"></script>\n  </body>\n</html>\n",
    "vite/vite.config.ts":
        "import { defineConfig } from 'vite';\n\n"
        "export default defineConfig({\n"
        "  build: {\n    rollupOptions: {\n      input: {\n        main: 'index.html',\n        admin: 'admin/index.html',\n"
        "      },\n    },\n  },\n});\n",
    "vite/src/main.ts": "export function boot() {\n  return 'app';\n}\n\nboot();\n",
    "vite/admin/admin.ts": "export function bootAdmin() {\n  return 'admin';\n}\n\nbootAdmin();\n",
    "novite/package.json": _pkg("static-site", lodash="4.17.21"),
    "novite/index.html":
        "<!doctype html>\n<html>\n  <body>\n    <script type=\"module\" src=\"/src/main.ts\"></script>\n  </body>\n</html>\n",
    "novite/src/main.ts": "export function boot() {\n  return 'static';\n}\n",
    # ------------------------------------------------------------------ Strapi content types
    "strapi/package.json": _pkg("strapi-app", **{"@strapi/strapi": "4.25.0"}),
    "strapi/src/api/article/content-types/article/schema.json": _schema("articles", "article", "articles", {
        "title": {"type": "string"},
        "author": {"type": "relation", "relation": "manyToOne", "target": "api::author.author",
                   "inversedBy": "articles"},
        "category": {"type": "relation", "relation": "manyToOne", "target": "api::category.category"},
        "editor": {"type": "relation", "relation": "oneToOne", "target": "plugin::users-permissions.user"},
    }),
    "strapi/src/api/author/content-types/author/schema.json": _schema("authors", "author", "authors", {
        "name": {"type": "string"},
        "articles": {"type": "relation", "relation": "oneToMany", "target": "api::article.article",
                     "mappedBy": "author"},
    }),
    "strapi/src/api/article/controllers/article.ts":
        "import { factories } from '@strapi/strapi';\n\n"
        "export default factories.createCoreController('api::article.article');\n",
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
    tmp = tmp_path_factory.mktemp("fw04-unique")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw04-ts-unique")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    framework = bundle["framework"]
    assert framework["population"]["embedded"] is True
    return framework


def _regs(fw, kind, framework):
    return [r for r in fw["population"]["registrations"] if r["kind"] == kind and r["framework"] == framework]


def _subscribers(fw, framework):
    out = {}
    for r in _regs(fw, "EVENT_SUBSCRIBER", framework):
        key = (r["attributes"]["event"]["key"], r["site"]["line"])
        assert key not in out, key
        out[key] = r
    return out


def _publishes(fw, framework):
    return {(r["src"], r["attributes"]["key"]): r for r in fw["population"]["relations"]
            if r["kind"] == "EVENT_PUBLISHES" and r["framework"] == framework}


SLICE = "redux/src/todosSlice.ts"


def test_redux_slice_reducers_subscribe_to_their_action_types(fw):
    subs = {key: r for (key, _line), r in _subscribers(fw, "redux_toolkit").items()}
    assert set(subs) == {"todos/added", "todos/removed", "todos/cleared", "todos/renamed", "todos/fetch",
                         "todos/fetch/fulfilled", "todos/fetch/pending", "todos/fetch/rejected", "session/reset"}
    for key in ("todos/added", "todos/removed", "todos/cleared"):
        event = subs[key]["attributes"]["event"]
        assert (subs[key]["status"], event["bus"], event["key_kind"], event["key_status"], event["slice"],
                event["reducer"]) == ("EXACT", "redux", "action_type", "EXACT", "todos", key.split("/")[1]), key
        assert subs[key]["provenance"] == {**subs[key]["provenance"], "adapter": "ts.unique@1",
                                           "rule": "redux_toolkit.createSlice"}
    # a function reference is that function; inline reducers are their own scopes
    assert subs["todos/cleared"]["target"]["symbol"] == SLICE + "#clearAll"
    assert subs["todos/added"]["target"]["symbol"] == SLICE + "#<object#1>.added"
    assert subs["todos/removed"]["target"]["symbol"].startswith(SLICE + "#<anonymous#")
    assert subs["todos/removed"]["attributes"]["handler"] == {"anonymous": True}
    # `{ reducer, prepare }`: the reducer method is the target (it was UNRESOLVED unsupported_form: the object was one
    # level deeper than the call-site facts kept)
    assert subs["todos/renamed"]["attributes"]["event"]["key_status"] == "EXACT"
    renamed = subs["todos/renamed"]["target"]
    assert renamed["status"] == "EXACT" and renamed["symbol"].startswith(SLICE + "#<object#")         and renamed["symbol"].endswith(".reducer"), renamed


def test_redux_thunks_and_extra_reducers(fw):
    subs = {key: r for (key, _line), r in _subscribers(fw, "redux_toolkit").items()}
    thunk = subs["todos/fetch"]
    assert (thunk["status"], thunk["provenance"]["rule"], thunk["attributes"]["event"]["role"],
            thunk["attributes"]["event"]["thunk"]) == ("EXACT", "redux_toolkit.createAsyncThunk",
                                                       "thunk_payload_creator", "fetchTodos")
    assert thunk["target"]["symbol"].startswith(SLICE + "#<anonymous#")
    # `builder.addCase(fetchTodos.fulfilled, ..)`: the thunk's lifecycle action type
    fulfilled = subs["todos/fetch/fulfilled"]
    assert (fulfilled["status"], fulfilled["provenance"]["rule"], fulfilled["attributes"]["event"]["role"]) == \
        ("EXACT", "redux_toolkit.extraReducers.addCase", "extra_reducer")
    assert fulfilled["target"]["status"] == "EXACT" and fulfilled["target"]["symbol"].startswith(SLICE + "#<anonymous#")
    # the other lifecycle actions, in a chained builder: a named reducer and an arrow
    pending, rejected = subs["todos/fetch/pending"], subs["todos/fetch/rejected"]
    assert (pending["status"], pending["target"].get("symbol")) == ("EXACT", SLICE + "#markLoading"), pending
    assert rejected["status"] == "EXACT" and rejected["target"]["symbol"].startswith(SLICE + "#<anonymous#"), rejected
    assert rejected["provenance"]["rule"] == "redux_toolkit.extraReducers.addCase"
    # `builder.addCase('session/reset', ..)`: a literal action type
    assert subs["session/reset"]["attributes"]["event"]["key_status"] == "EXACT"
    assert subs["session/reset"]["site"]["registrar"] == "@reduxjs/toolkit:builder.addCase"


def test_redux_dispatch_of_generated_action_creators_publishes(fw):
    form = "redux/src/TodoForm.tsx#TodoForm."
    publishes = _publishes(fw, "redux_toolkit")
    assert set(publishes) == {
        (form + "submit", "todos/added"),              # `added` destructured from slice.actions, imported
        (form + "reload", "todos/fetch"),              # a createAsyncThunk value
        (SLICE + "#resetTodos", "todos/cleared"),      # `todosSlice.actions.cleared()`
    }
    added = publishes[(form + "submit", "todos/added")]
    assert (added["status"], added["dst"], added["attributes"]["bus"]) == ("EXACT", "event:redux:todos/added", "redux")
    subs = {key: r for (key, _line), r in _subscribers(fw, "redux_toolkit").items()}
    assert added["attributes"]["subscriber"] == [subs["todos/added"]["id"]]
    assert subs["todos/added"]["attributes"]["event"]["publishers"] == [form + "submit"]
    assert subs["todos/cleared"]["attributes"]["event"]["publishers"] == [SLICE + "#resetTodos"]
    # `dispatch(track('form'))`: track is a plain function, not a generated action creator
    assert not [k for k in publishes if k[0] == form + "log"]


def test_a_project_createslice_registers_nothing(fw):
    everything = json.dumps([fw["population"]["registrations"], fw["population"]["relations"],
                             fw["population"]["diagnostics"]])
    assert "redux/src/legacy.ts" not in everything and "legacy/touched" not in everything


Q = "query/src/todos.ts"


def test_tanstack_query_subscribers(fw):
    subs = _subscribers(fw, "tanstack_query")
    got = {key: (r["status"], r["target"]["symbol"], r["attributes"]["event"]["key_kind"],
                 r["attributes"]["event"]["key_status"], r["provenance"]["rule"]) for key, r in subs.items()}
    assert got == {
        ('["todos"]', 16): ("EXACT", Q + "#fetchTodos", "query_key", "EXACT", "tanstack_query.useQuery"),
        # a non-literal element makes the key partial
        ('["todo",{?}]', 20): ("EXACT", Q + "#useTodo.<anonymous#1>", "query_key", "PARTIAL", "tanstack_query.useQuery"),
        ('["saveTodo"]', 25): ("EXACT", Q + "#saveTodo", "mutation_key", "EXACT", "tanstack_query.useMutation"),
        # v4 positional form `useQuery(['stats'], fetchTodos)`
        ('["stats"]', 36): ("EXACT", Q + "#fetchTodos", "query_key", "EXACT", "tanstack_query.useQuery"),
    }
    assert subs[('["todos"]', 16)]["attributes"]["event"]["bus"] == "tanstack_query"
    # a partial key never joins
    assert "key_id" not in subs[('["todo",{?}]', 20)]["attributes"]["event"]


def test_tanstack_query_client_publishers(fw):
    publishes = _publishes(fw, "tanstack_query")
    assert set(publishes) == {(Q + "#useSaveTodo", '["todos"]'), (Q + "#useSaveTodo", '["draft"]')}
    invalidate = publishes[(Q + "#useSaveTodo", '["todos"]')]
    subs = _subscribers(fw, "tanstack_query")
    assert invalidate["attributes"]["registrar"] == "@tanstack/query-core:QueryClient.invalidateQueries"
    assert invalidate["attributes"]["subscriber"] == [subs[('["todos"]', 16)]["id"]]
    assert subs[('["todos"]', 16)]["attributes"]["event"]["publishers"] == [Q + "#useSaveTodo"]
    # setQueryData on a key nothing queries: published, and said to reach no subscriber
    assert publishes[(Q + "#useSaveTodo", '["draft"]')]["attributes"]["subscriber"] == []
    lonely = [d for d in fw["population"]["diagnostics"] if d["framework"] == "tanstack_query"]
    assert [(d["kind"], d["reason"], d["raw"], d["site"]["line"]) for d in lonely] == \
        [("EVENT_PUBLISHES", "event_no_subscriber", '["draft"]', 30)]
    # useQuery from a project module and invalidateQueries on a plain object are nothing
    everything = json.dumps([fw["population"]["registrations"], fw["population"]["relations"]])
    assert "query/src/local.ts" not in everything


A = "adonis/start/routes.ts"
CTL = "adonis/app/controllers/"


def test_adonis_routes(fw):
    routes = {r["site"]["line"]: r for r in _regs(fw, "ROUTE_HANDLER", "adonisjs")}
    got = {line: (r["status"], r["attributes"]["route"]["method"], r["attributes"]["route"]["path"],
                  r["target"].get("symbol")) for line, r in routes.items()}
    assert got == {
        # an imported controller class through the package.json `imports` map
        6: ("EXACT", "GET", "/health", CTL + "health_controller.ts#HealthController.check"),
        # a lazy `() => import('#controllers/users_controller')` binding
        7: ("EXACT", "GET", "/users", CTL + "users_controller.ts#UsersController.index"),
        8: ("EXACT", "POST", "/users", CTL + "users_controller.ts#UsersController.store"),
        # the controller declares no `destroy`
        9: ("UNRESOLVED", "DELETE", "/users/:id", None),
        10: ("EXACT", "GET", "/ping", A + "#<anonymous#1>"),
        # a v5 IoC string is not resolvable from source
        13: ("UNRESOLVED", "GET", "/legacy", None),
        # router.group(..).prefix('/admin')
        17: ("EXACT", "GET", "/admin/stats", CTL + "users_controller.ts#UsersController.index"),
    }
    assert routes[9]["target"]["reason"] == "string_target_unmatched"
    assert routes[9]["target"]["raw"] == "#controllers/users_controller.destroy"
    assert routes[13]["target"]["raw"] == "LegacyController.index"
    grouped = routes[17]["attributes"]["route"]
    assert (grouped["group_prefixes"], grouped["local_path"], grouped["join"]) == \
        (["/admin"], "/stats", "http:GET:/admin/stats")
    assert routes[9]["attributes"]["route"]["join"] == "http:DELETE:/users/:id"
    assert routes[7]["site"]["registrar"] == "@adonisjs/core:Router.get"
    assert routes[7]["provenance"]["rule"] == "adonisjs.router.get"
    # `router.get(..)` on a project object named router
    assert not [r for r in fw["population"]["registrations"] if r["site"]["file"] == "adonis/app/jobs.ts"]


def test_vite_html_entries(fw):
    entries = {(r["site"]["file"], r["site"]["line"]): r for r in _regs(fw, "RUNTIME_ENTRY", "vite")}
    got = {key: (r["status"], r["target"].get("symbol"), r["target"]["raw"], r["target"]["target_kind"])
           for key, r in entries.items()}
    assert got == {
        ("vite/index.html", 8): ("EXACT", "vite/src/main.ts", "/src/main.ts", "file"),
        ("vite/index.html", 9): ("UNRESOLVED", None, "/src/missing.ts", "file"),
        # an html entry named by build.rollupOptions.input; its script path is relative to the html file
        ("vite/admin/index.html", 4): ("EXACT", "vite/admin/admin.ts", "./admin.ts", "file"),
    }
    entry = entries[("vite/index.html", 8)]
    assert entry["attributes"]["entry"] == {"entry_kind": "html_entry", "runtime": "vite", "html": "vite/index.html"}
    assert (entry["mechanism"], entry["provenance"]["rule"]) == ("config_file", "vite.html_module_script")
    assert entries[("vite/index.html", 9)]["target"]["reason"] == "string_target_unmatched"
    # the classic script and the CDN module are not entries; an index.html without Vite is nothing
    assert not [r for r in fw["population"]["registrations"] if r["site"]["file"].startswith("novite/")]


S = "strapi/src/api/"


def test_strapi_content_types(fw):
    article = S + "article/content-types/article/schema.json"
    author = S + "author/content-types/author/schema.json"
    entities = {d["symbol"]: d["attributes"] for d in fw["population"]["declarations"]
                if d["kind"] == "ORM_ENTITY" and d["framework"] == "strapi"}
    assert set(entities) == {article, author}
    assert (entities[article]["table"], entities[article]["table_status"], entities[article]["uid"],
            entities[article]["entity_kind"], entities[article]["fields"]) == \
        ("articles", "EXACT", "api::article.article", "content_type", ["author", "category", "editor", "title"])
    relations = {(r["src"], r["dst"], r["attributes"]["field"]): r["attributes"]
                 for r in fw["population"]["relations"] if r["kind"] == "ORM_RELATION" and r["framework"] == "strapi"}
    assert set(relations) == {(article, author, "author"), (author, article, "articles")}
    owner = relations[(article, author, "author")]
    assert (owner["cardinality"], owner["owning_side"], owner["inversedBy"]) == ("many_to_one", True, "articles")
    inverse = relations[(author, article, "articles")]
    assert (inverse["cardinality"], inverse["owning_side"], inverse["mappedBy"]) == ("one_to_many", False, "author")
    # a target content type that is not in the project, and a plugin's content type
    rows = sorted((d["status"], d["reason"], d["raw"].split(" -> ")[1]) for d in fw["population"]["diagnostics"]
                  if d["kind"] == "ORM_RELATION" and d["framework"] == "strapi")
    assert rows == [("EXTERNAL", "string_target_unmatched", "plugin::users-permissions.user"),
                    ("UNRESOLVED", "string_target_unmatched", "api::category.category")]


def test_summary(fw):
    by_kind = fw["summary"]["registrations_by_kind"]
    # 13 subscribers: 11, then the pending and rejected thunk reducers of the chained builder
    assert (by_kind["EVENT_SUBSCRIBER"], by_kind["ROUTE_HANDLER"], by_kind["RUNTIME_ENTRY"]) == (13, 7, 3)
    assert set(fw["summary"]["frameworks_detected"]) >= {"redux_toolkit", "tanstack_query", "adonisjs", "vite", "strapi"}
