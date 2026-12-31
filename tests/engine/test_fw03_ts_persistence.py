# SPDX-License-Identifier: AGPL-3.0-only
"""Declared schemas, RPC routers and generated code (analyzer/framework/ts_persistence.py, `ts.persistence@1`).

One npm scope per library:

  prisma/     schema.prisma models -> ORM_ENTITY (`@@map` table, default table), relation fields -> ORM_RELATION
              (one_to_many, many_to_one, one_to_one by a unique fk, implicit many_to_many), the default generated
              client reported absent, client delegate calls `prisma.user.findMany()` -> ORM_ACCESS (read / write),
              `$` client operations, an unknown delegate, a look-alike object
  prismagen/  a generator with an `output` that is in the tree -> GENERATED_BINDING + GENERATED_FILE
  typeorm/    `@Entity` classes (literal, `{ name }` and default table names), relation decorators with
              `@JoinColumn` / `@JoinTable`, entity listeners -> LIFECYCLE_HOOK, an `Entity` decorator from the project
  drizzle/    pgTable / sqliteTable entities with columns, `relations()` one / many, a local `pgTable` function,
              a table built inside a function
  trpc/       `initTRPC.create()` builder, `router` / `publicProcedure` aliases used across modules, nested routers
              -> one RPC_IMPLEMENTATION per procedure path, a look-alike object with router / procedure members
  tanstack/   routeTree.gen.ts with the generator banner -> GENERATED_FILE + GENERATED_BINDING per route file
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
    # ------------------------------------------------------------------ Prisma
    "prisma/package.json": _pkg("prisma-app", prisma="5.14.0", **{"@prisma/client": "5.14.0"}),
    "prisma/prisma/schema.prisma":
        "generator client {\n  provider = \"prisma-client-js\"\n}\n\n"
        "datasource db {\n  provider = \"postgresql\"\n  url      = env(\"DATABASE_URL\")\n}\n\n"
        "model User {\n"
        "  id      Int      @id @default(autoincrement())\n"
        "  email   String   @unique\n"
        "  posts   Post[]\n"
        "  profile Profile?\n\n"
        "  @@map(\"users\")\n"
        "}\n\n"
        "model Post {\n"
        "  id       Int    @id @default(autoincrement())\n"
        "  title    String\n"
        "  author   User   @relation(fields: [authorId], references: [id])\n"
        "  authorId Int\n"
        "  tags     Tag[]\n"
        "}\n\n"
        "model Profile {\n"
        "  id     Int    @id @default(autoincrement())\n"
        "  bio    String\n"
        "  user   User   @relation(fields: [userId], references: [id])\n"
        "  userId Int    @unique\n"
        "}\n\n"
        "model Tag {\n"
        "  id    Int    @id @default(autoincrement())\n"
        "  name  String\n"
        "  posts Post[]\n"
        "}\n",
    "prisma/src/db.ts":
        "import { PrismaClient } from '@prisma/client';\n\n"
        "export const prisma = new PrismaClient();\n",
    "prisma/src/users.ts":
        "import { prisma } from './db';\n\n"
        "export async function listUsers() {\n  return prisma.user.findMany();\n}\n\n"
        "export async function createPost(title: string, authorId: number) {\n"
        "  return prisma.post.create({ data: { title, authorId } });\n}\n\n"
        "export async function ping() {\n  return prisma.$queryRaw`SELECT 1`;\n}\n\n"
        "export async function audit() {\n  return prisma.auditLog.findMany();\n}\n",
    # an object that merely has a `user` member is not a Prisma client
    "prisma/src/memory.ts":
        "const store = {\n  user: {\n    findMany() {\n      return [];\n    },\n  },\n};\n\n"
        "export function listCached() {\n  return store.user.findMany();\n}\n",
    "prismagen/package.json": _pkg("prisma-generated", prisma="5.14.0", **{"@prisma/client": "5.14.0"}),
    "prismagen/prisma/schema.prisma":
        "generator client {\n  provider = \"prisma-client-js\"\n  output   = \"../src/generated/client\"\n}\n\n"
        "datasource db {\n  provider = \"sqlite\"\n  url      = \"file:./dev.db\"\n}\n\n"
        "model Invoice {\n  id    Int @id\n  total Int\n}\n",
    "prismagen/src/generated/client/index.d.ts":
        "export declare class PrismaClient {\n  invoice: unknown;\n}\n",
    "prismagen/src/generated/client/index.js":
        "class PrismaClient {}\n\nmodule.exports = { PrismaClient };\n",
    # ------------------------------------------------------------------ TypeORM
    "typeorm/package.json": _pkg("typeorm-app", typeorm="0.3.20"),
    "typeorm/src/entity/User.ts":
        "import { BeforeInsert, Column, Entity, OneToMany, PrimaryGeneratedColumn } from 'typeorm';\n"
        "import { Photo } from './Photo';\n\n"
        "@Entity('app_users')\n"
        "export class User {\n"
        "  @PrimaryGeneratedColumn()\n  id: number;\n\n"
        "  @Column()\n  name: string;\n\n"
        "  @OneToMany(() => Photo, (photo) => photo.owner)\n  photos: Photo[];\n\n"
        "  @BeforeInsert()\n  normalize() {\n    this.name = this.name.trim();\n  }\n\n"
        "  describe() {\n    return this.name;\n  }\n"
        "}\n",
    "typeorm/src/entity/Photo.ts":
        "import { Column, Entity, JoinColumn, JoinTable, ManyToMany, ManyToOne, PrimaryGeneratedColumn } from 'typeorm';\n"
        "import { Tag } from './Tag';\n"
        "import { User } from './User';\n\n"
        "@Entity()\n"
        "export class Photo {\n"
        "  @PrimaryGeneratedColumn()\n  id: number;\n\n"
        "  @Column()\n  url: string;\n\n"
        "  @ManyToOne(() => User, (user) => user.photos)\n"
        "  @JoinColumn({ name: 'owner_id' })\n  owner: User;\n\n"
        "  @ManyToMany(() => Tag)\n  @JoinTable()\n  tags: Tag[];\n"
        "}\n",
    "typeorm/src/entity/Tag.ts":
        "import { AfterLoad, Column, Entity, PrimaryGeneratedColumn } from 'typeorm';\n\n"
        "@Entity({ name: 'tags' })\n"
        "export class Tag {\n"
        "  @PrimaryGeneratedColumn()\n  id: number;\n\n"
        "  @Column()\n  label: string;\n\n"
        "  @AfterLoad()\n  trim() {\n    this.label = this.label.trim();\n  }\n"
        "}\n",
    # `Entity` from a project module is not TypeORM's
    "typeorm/src/domain/Order.ts":
        "import { Entity } from './decorators';\n\n"
        "@Entity('orders')\n"
        "export class Order {\n  id: number;\n}\n",
    "typeorm/src/domain/decorators.ts":
        "export function Entity(name: string) {\n"
        "  return (target: unknown) => {\n    void name;\n    void target;\n  };\n}\n",
    # ------------------------------------------------------------------ Drizzle
    "drizzle/package.json": _pkg("drizzle-app", **{"drizzle-orm": "0.31.0"}),
    "drizzle/src/schema.ts":
        "import { relations } from 'drizzle-orm';\n"
        "import { integer, pgTable, serial, text } from 'drizzle-orm/pg-core';\n\n"
        "export const users = pgTable('users', {\n"
        "  id: serial('id').primaryKey(),\n"
        "  name: text('name'),\n"
        "});\n\n"
        "export const posts = pgTable('posts', {\n"
        "  id: serial('id').primaryKey(),\n"
        "  title: text('title'),\n"
        "  authorId: integer('author_id'),\n"
        "});\n\n"
        "export const usersRelations = relations(users, ({ many }) => ({\n"
        "  posts: many(posts),\n"
        "}));\n\n"
        "export const postsRelations = relations(posts, ({ one }) => ({\n"
        "  author: one(users, { fields: [posts.authorId], references: [users.id] }),\n"
        "}));\n",
    "drizzle/src/cache.ts":
        "import { sqliteTable, text } from 'drizzle-orm/sqlite-core';\n\n"
        "export const cacheEntries = sqliteTable('cache_entries', {\n"
        "  key: text('key').primaryKey(),\n"
        "  value: text('value'),\n"
        "});\n\n"
        "export function tenantTable(tenant: string) {\n"
        "  return sqliteTable(`${tenant}_events`, { id: text('id') });\n}\n",
    # a project function named pgTable is not Drizzle's
    "drizzle/src/legacy.ts":
        "function pgTable(name: string, columns: Record<string, string>) {\n  return { name, columns };\n}\n\n"
        "export const things = pgTable('things', { id: 'int' });\n",
    # ------------------------------------------------------------------ tRPC
    "trpc/package.json": _pkg("trpc-app", zod="3.23.0", **{"@trpc/server": "10.45.0"}),
    "trpc/src/trpc.ts":
        "import { initTRPC } from '@trpc/server';\n\n"
        "const t = initTRPC.create();\n\n"
        "export const router = t.router;\n"
        "export const publicProcedure = t.procedure;\n",
    "trpc/src/routers/post.ts":
        "import { z } from 'zod';\n"
        "import { publicProcedure, router } from '../trpc';\n\n"
        "async function listPosts() {\n  return [];\n}\n\n"
        "export const postRouter = router({\n"
        "  list: publicProcedure.query(listPosts),\n"
        "  create: publicProcedure\n"
        "    .input(z.object({ title: z.string() }))\n"
        "    .mutation(async ({ input }) => {\n      return { id: 1, title: input.title };\n    }),\n"
        "});\n",
    "trpc/src/root.ts":
        "import { postRouter } from './routers/post';\n"
        "import { publicProcedure, router } from './trpc';\n\n"
        "export const appRouter = router({\n"
        "  post: postRouter,\n"
        "  health: publicProcedure.query(() => 'ok'),\n"
        "});\n\n"
        "export type AppRouter = typeof appRouter;\n",
    # an object with router / procedure members that is not the tRPC builder
    "trpc/src/fake.ts":
        "const api = {\n"
        "  router(routes: Record<string, unknown>) {\n    return routes;\n  },\n"
        "  procedure: {\n    query(fn: () => unknown) {\n      return fn;\n    },\n  },\n"
        "};\n\n"
        "export const fakeRouter = api.router({\n  ping: api.procedure.query(() => 'pong'),\n});\n",
    # ------------------------------------------------------------------ TanStack Router generated tree
    "tanstack/package.json": _pkg("tanstack-app", react="18.3.0", **{"@tanstack/react-router": "1.45.0"}),
    "tanstack/src/routeTree.gen.ts":
        "/* eslint-disable */\n\n"
        "// @ts-nocheck\n\n"
        "// noinspection JSUnusedGlobalSymbols\n\n"
        "// This file was automatically generated by TanStack Router.\n"
        "// You should NOT make any changes in this file as it will be overwritten.\n\n"
        "import { Route as rootRoute } from './routes/__root'\n"
        "import { Route as IndexImport } from './routes/index'\n\n"
        "const IndexRoute = IndexImport.update({\n  id: '/',\n  path: '/',\n  getParentRoute: () => rootRoute,\n} as any)\n\n"
        "export const routeTree = rootRoute.addChildren({ IndexRoute })\n",
    "tanstack/src/routes/__root.tsx":
        "import { Outlet, createRootRoute } from '@tanstack/react-router';\n\n"
        "function Root() {\n  return <Outlet />;\n}\n\n"
        "export const Route = createRootRoute({ component: Root });\n",
    "tanstack/src/routes/index.tsx":
        "import { createFileRoute } from '@tanstack/react-router';\n\n"
        "function Home() {\n  return <h1>home</h1>;\n}\n\n"
        "export const Route = createFileRoute('/')({ component: Home });\n",
    # a second TanStack app whose route tree has not been generated
    "tanstack2/package.json": _pkg("tanstack-fresh", react="18.3.0", **{"@tanstack/react-router": "1.45.0"}),
    "tanstack2/src/routes/index.tsx":
        "import { createFileRoute } from '@tanstack/react-router';\n\n"
        "function Fresh() {\n  return <h1>fresh</h1>;\n}\n\n"
        "export const Route = createFileRoute('/')({ component: Fresh });\n",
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
    tmp = tmp_path_factory.mktemp("fw03-persistence")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw03-ts-persistence")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    framework = bundle["framework"]
    assert framework["population"]["embedded"] is True
    return framework


def _entities(fw, framework):
    return {d["symbol"]: d for d in fw["population"]["declarations"]
            if d["kind"] == "ORM_ENTITY" and d["framework"] == framework}


def _table(decl):
    a = decl["attributes"]
    return a["table"], a["table_status"], a["table_source"], a["fields"]


def _relations(fw, kind, framework):
    return {(r["src"], r["dst"], r["attributes"].get("field") or r["attributes"].get("delegate")): r
            for r in fw["population"]["relations"] if r["kind"] == kind and r["framework"] == framework}


def _relation(fw, framework, src, dst, field):
    rel = _relations(fw, "ORM_RELATION", framework)[(src, dst, field)]
    assert rel["status"] == "EXACT", rel
    return rel["attributes"]


def _diags(fw, framework):
    return [d for d in fw["population"]["diagnostics"] if d["framework"] == framework]


def _regs(fw, kind, framework):
    return [r for r in fw["population"]["registrations"] if r["kind"] == kind and r["framework"] == framework]


P = "prisma/prisma/schema.prisma#"


def test_prisma_models(fw):
    models = _entities(fw, "prisma")
    assert set(models) == {P + "User", P + "Post", P + "Profile", P + "Tag", "prismagen/prisma/schema.prisma#Invoice"}
    assert _table(models[P + "User"]) == ("users", "EXACT", "@@map", ["email", "id", "posts", "profile"])
    # no @@map: Prisma's default table is the model name
    assert _table(models[P + "Post"]) == ("Post", "EXACT", "model_name", ["author", "authorId", "id", "tags", "title"])
    assert models[P + "User"]["status"] == "EXACT" and models[P + "User"]["evidence"]["rule"] == "prisma.model"


def test_prisma_relation_fields(fw):
    assert set(_relations(fw, "ORM_RELATION", "prisma")) == {
        (P + "User", P + "Post", "posts"), (P + "Post", P + "User", "author"),
        (P + "User", P + "Profile", "profile"), (P + "Profile", P + "User", "user"),
        (P + "Post", P + "Tag", "tags"), (P + "Tag", P + "Post", "posts"),
    }
    many = _relation(fw, "prisma", P + "User", P + "Post", "posts")
    assert (many["cardinality"], many["owning_side"]) == ("one_to_many", False)
    owner = _relation(fw, "prisma", P + "Post", P + "User", "author")
    assert (owner["cardinality"], owner["owning_side"], owner["fk"], owner["references"]) == \
        ("many_to_one", True, "authorId", "id")
    # the fk scalar is @unique: one to one, owned by the side holding the fk
    one = _relation(fw, "prisma", P + "Profile", P + "User", "user")
    assert (one["cardinality"], one["owning_side"], one["fk"]) == ("one_to_one", True, "userId")
    back = _relation(fw, "prisma", P + "User", P + "Profile", "profile")
    assert (back["cardinality"], back["owning_side"]) == ("one_to_one", False)
    # lists on both sides without @relation(fields): implicit many to many through `_PostToTag`
    for src, dst, field in ((P + "Post", P + "Tag", "tags"), (P + "Tag", P + "Post", "posts")):
        implicit = _relation(fw, "prisma", src, dst, field)
        assert (implicit["cardinality"], implicit["join_table"]) == ("many_to_many", "_PostToTag")


def test_prisma_client_delegate_calls(fw):
    access = _relations(fw, "ORM_ACCESS", "prisma")
    assert set(access) == {("prisma/src/users.ts#listUsers", P + "User", "user"),
                           ("prisma/src/users.ts#createPost", P + "Post", "post")}
    read = access[("prisma/src/users.ts#listUsers", P + "User", "user")]["attributes"]
    assert (read["operation"], read["access"], read["client"], read["line"]) == \
        ("findMany", "read", "prisma/src/db.ts#prisma", 4)
    write = access[("prisma/src/users.ts#createPost", P + "Post", "post")]["attributes"]
    assert (write["operation"], write["access"]) == ("create", "write")
    # a delegate that is no model of the schema; `$queryRaw` is a client operation and `store.user` is no client
    rows = [(d["raw"], d["status"], d["reason"], d["site"]["caller_symbol"]) for d in _diags(fw, "prisma")
            if d["kind"] == "ORM_ACCESS"]
    assert rows == [("prisma.auditLog.findMany", "UNRESOLVED", "string_target_unmatched", "prisma/src/users.ts#audit")]


def test_prisma_generated_client(fw):
    # the default output is node_modules, which is never analyzed
    absent = [d for d in _diags(fw, "prisma") if d["kind"] == "GENERATED_BINDING"]
    assert [(d["site"]["file"], d["reason"], d["expected_output"], d["provider"]) for d in absent] == \
        [("prisma/prisma/schema.prisma", "generated_absent", "node_modules/.prisma/client", "prisma-client-js")]
    # a generator output that is in the tree
    generated = "prismagen/src/generated/client/index.d.ts"
    bindings = [r for r in fw["population"]["relations"] if r["kind"] == "GENERATED_BINDING" and r["framework"] == "prisma"]
    assert [(r["src"], r["dst"], r["status"], r["attributes"]["delegate"]) for r in bindings] == \
        [("prismagen/prisma/schema.prisma#Invoice", generated, "EXACT", "invoice")]
    files = [d for d in fw["population"]["declarations"] if d["kind"] == "GENERATED_FILE" and d["framework"] == "prisma"]
    assert [(d["symbol"], d["attributes"]["generator"], d["attributes"]["linked"]) for d in files] == \
        [(generated, "prisma-client-js", ["prismagen/prisma/schema.prisma#Invoice"])]


T = "typeorm/src/entity/"


def test_typeorm_entities(fw):
    entities = _entities(fw, "typeorm")
    assert set(entities) == {T + "User.ts#User", T + "Photo.ts#Photo", T + "Tag.ts#Tag"}
    assert _table(entities[T + "User.ts#User"]) == ("app_users", "EXACT", "@Entity(name)", ["id", "name", "photos"])
    assert _table(entities[T + "Tag.ts#Tag"]) == ("tags", "EXACT", "@Entity({name})", ["id", "label"])
    # no name given: the naming strategy's default, which the source does not state
    assert _table(entities[T + "Photo.ts#Photo"]) == ("photo", "PARTIAL", "naming_convention",
                                                       ["id", "owner", "tags", "url"])
    # `@Entity('orders')` with Entity imported from a project module
    assert not [d for d in fw["population"]["declarations"] if "Order" in d["symbol"]]


def test_typeorm_relations_and_listeners(fw):
    assert set(_relations(fw, "ORM_RELATION", "typeorm")) == {
        (T + "User.ts#User", T + "Photo.ts#Photo", "photos"), (T + "Photo.ts#Photo", T + "User.ts#User", "owner"),
        (T + "Photo.ts#Photo", T + "Tag.ts#Tag", "tags")}
    photos = _relation(fw, "typeorm", T + "User.ts#User", T + "Photo.ts#Photo", "photos")
    assert (photos["cardinality"], photos["owning_side"], photos["mapped_by"]) == ("one_to_many", False, "owner")
    owner = _relation(fw, "typeorm", T + "Photo.ts#Photo", T + "User.ts#User", "owner")
    assert (owner["cardinality"], owner["owning_side"], owner["fk"]) == ("many_to_one", True, "owner_id")
    tags = _relation(fw, "typeorm", T + "Photo.ts#Photo", T + "Tag.ts#Tag", "tags")
    assert (tags["cardinality"], tags["owning_side"], tags["join_table"]) == ("many_to_many", True, "default")
    hooks = {r["target"]["symbol"]: r for r in _regs(fw, "LIFECYCLE_HOOK", "typeorm")}
    assert set(hooks) == {T + "User.ts#User.normalize", T + "Tag.ts#Tag.trim"}
    before = hooks[T + "User.ts#User.normalize"]
    assert (before["status"], before["provenance"]["rule"], before["attributes"]["lifecycle"]["phase"],
            before["attributes"]["lifecycle"]["owner"]) == ("EXACT", "typeorm.BeforeInsert", "before_insert",
                                                            T + "User.ts#User")
    assert hooks[T + "Tag.ts#Tag.trim"]["attributes"]["lifecycle"]["phase"] == "after_load"
    # an undecorated method is no listener
    assert not [r for r in fw["population"]["registrations"] if r["target"].get("symbol", "").endswith("User.describe")]


D = "drizzle/src/"


def test_drizzle_tables_and_relations(fw):
    tables = _entities(fw, "drizzle")
    assert set(tables) == {D + "schema.ts#users", D + "schema.ts#posts", D + "cache.ts#cacheEntries"}
    assert _table(tables[D + "schema.ts#posts"]) == ("posts", "EXACT", "pgTable(name)", ["authorId", "id", "title"])
    assert tables[D + "schema.ts#posts"]["attributes"]["dialect"] == "pg"
    assert _table(tables[D + "cache.ts#cacheEntries"]) == ("cache_entries", "EXACT", "sqliteTable(name)",
                                                            ["key", "value"])
    assert tables[D + "cache.ts#cacheEntries"]["attributes"]["dialect"] == "sqlite"
    assert set(_relations(fw, "ORM_RELATION", "drizzle")) == {
        (D + "schema.ts#users", D + "schema.ts#posts", "posts"), (D + "schema.ts#posts", D + "schema.ts#users", "author")}
    many = _relation(fw, "drizzle", D + "schema.ts#users", D + "schema.ts#posts", "posts")
    assert (many["cardinality"], many["owning_side"]) == ("one_to_many", False)
    one = _relation(fw, "drizzle", D + "schema.ts#posts", D + "schema.ts#users", "author")
    assert (one["cardinality"], one["owning_side"], one["config"]) == ("many_to_one", True, "fields")
    # a table built inside a function has no module identity: said, not guessed
    rows = [(d["kind"], d["status"], d["reason"], d["site"]["file"], d["site"]["line"]) for d in _diags(fw, "drizzle")]
    assert rows == [("ORM_ENTITY", "UNRESOLVED", "unsupported_form", D + "cache.ts", 9)]
    # a project function named pgTable declares nothing
    assert not [d for d in fw["population"]["declarations"] if d["symbol"].startswith(D + "legacy.ts")]


def test_trpc_procedures(fw):
    procedures = {r["attributes"]["rpc"]["method"]: r for r in _regs(fw, "RPC_IMPLEMENTATION", "trpc")}
    assert set(procedures) == {"post.list", "post.create", "health"}
    got = {path: (r["status"], r["target"]["symbol"], r["attributes"]["rpc"]["procedure_kind"],
                  r["attributes"]["rpc"]["join"], r["attributes"]["rpc"]["router"], r["site"]["file"], r["site"]["line"])
           for path, r in procedures.items()}
    root = "trpc/src/root.ts#appRouter"
    post = "trpc/src/routers/post.ts#postRouter"
    assert got == {
        "post.list": ("EXACT", "trpc/src/routers/post.ts#listPosts", "query", "trpc:post.list", post,
                      "trpc/src/routers/post.ts", 9),
        "post.create": ("EXACT", "trpc/src/routers/post.ts#<anonymous#1>", "mutation", "trpc:post.create", post,
                        "trpc/src/routers/post.ts", 12),
        "health": ("EXACT", "trpc/src/root.ts#<anonymous#1>", "query", "trpc:health", root, "trpc/src/root.ts", 6),
    }
    # the nested router is reached only through the root router: no second `list` / `create` path
    assert {r["attributes"]["rpc"]["root_router"] for r in procedures.values()} == {root}
    assert all(r["provenance"]["adapter"] == "ts.persistence@1" for r in procedures.values())
    # `api.router({ ping: api.procedure.query(..) })` on a project object
    assert "trpc/src/fake.ts" not in json.dumps([fw["population"]["registrations"], _diags(fw, "trpc")])


def test_tanstack_generated_route_tree(fw):
    tree = "tanstack/src/routeTree.gen.ts"
    files = [d for d in fw["population"]["declarations"]
             if d["kind"] == "GENERATED_FILE" and d["framework"] == "tanstack_router"]
    assert [(d["symbol"], d["status"], d["attributes"]["generator"], d["attributes"]["linked"]) for d in files] == \
        [(tree, "EXACT", "TanStack Router", ["tanstack/src/routes/__root.tsx", "tanstack/src/routes/index.tsx"])]
    bindings = sorted((r["src"], r["dst"], r["status"], r["attributes"]["binding"])
                      for r in fw["population"]["relations"]
                      if r["kind"] == "GENERATED_BINDING" and r["framework"] == "tanstack_router")
    assert bindings == [("tanstack/src/routes/__root.tsx", tree, "EXACT", "route_tree_entry"),
                        ("tanstack/src/routes/index.tsx", tree, "EXACT", "route_tree_entry")]
    # the app that has its tree is not told that it is missing
    assert not [d for d in _diags(fw, "tanstack_router")
                if d.get("reason") == "generated_absent" and d["site"]["file"].startswith("tanstack/")]
    # and the other package of the repository, which has file routes and no tree, is: once
    assert [d["site"]["file"] for d in _diags(fw, "tanstack_router") if d.get("reason") == "generated_absent"] ==         ["tanstack2/src/routes/index.tsx"]


def test_summary_declarations(fw):
    by_kind = fw["summary"]["declarations_by_kind"]
    assert by_kind["ORM_ENTITY"] == 11 and by_kind["GENERATED_FILE"] == 2
    assert fw["summary"]["registrations_by_kind"]["RPC_IMPLEMENTATION"] == 3
    assert set(fw["summary"]["frameworks_detected"]) >= {"prisma", "typeorm", "drizzle", "trpc", "tanstack_router"}
