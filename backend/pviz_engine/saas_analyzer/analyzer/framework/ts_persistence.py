# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/ts_persistence.py
"""
TS/JS declared schemas, RPC routers and generated code (FW-25 / FW-26,
campaign PVIZ-FRAMEWORK-20261020, pass F06): Prisma, TypeORM, Drizzle, tRPC,
TanStack Router's generated route tree.

Registrar proof = an ESM import binding of the framework package (the F03 /
F05 rule): a same-named local `Entity` decorator, `pgTable` function or an
object with `router` / `procedure` members registers nothing.

Prisma   every `*.prisma` schema of the scan root (tree-sitter `prisma`
         grammar): models -> ORM_ENTITY `<schema>#<Model>` (table `@@map`
         literal, else the model name: Prisma's default, EXACT), relation
         fields -> ORM_RELATION (list -> one_to_many; `@relation(fields)` ->
         many_to_one, one_to_one when the scalar fk field is `@unique`; a
         back-reference without fields -> one_to_one inverse; list on both
         sides without fields -> implicit many_to_many). The generated
         client (`generator { provider, output }`) is checked in the tree:
         absent (default `node_modules/.prisma/client`, never ingested) ->
         UNRESOLVED `generated_absent`; present -> GENERATED_BINDING model ->
         the generated client file + GENERATED_FILE.
         Pass F09 (FW-29, F06-OBS-8): client delegate calls. A module-scope
         `const|let x = new PrismaClient()` (`PrismaClient` imported from
         `@prisma/client`) is a proven client; a call `x.<delegate>.<op>(..)`
         whose `x` denotes that binding (same file, or a named import of
         the declaring file) -> ORM_ACCESS caller -> model, the delegate
         being the model name with a lower-case first letter (Prisma's
         client naming rule; one schema model EXACT, several AMBIGUOUS
         diagnostics, none UNRESOLVED `string_target_unmatched`); `$`
         delegates (`$transaction`, `$queryRaw`) are client operations, not
         model access. A look-alike object with a `user` member is no client.
TypeORM  `@Entity()` classes (`'typeorm'` import): table = literal name
         (string / `{ name }`), else the default snake_case class name
         (PARTIAL); relation decorators `@OneToMany / @ManyToOne / @OneToOne /
         @ManyToMany(() => Target, (t) => t.inverse)` (the target arrow body
         is a class reference resolved by the TS resolver's class / heritage
         rule), `@JoinColumn({ name })`, `@JoinTable()`; entity listeners
         `@BeforeInsert` .. `@AfterLoad` -> LIFECYCLE_HOOK.
Drizzle  `export const users = pgTable('users', { col: .. })` (also
         mysqlTable / sqliteTable from `drizzle-orm/*-core`) -> ORM_ENTITY
         `<file>#users` (table literal EXACT, column keys as fields);
         `relations(users, ({ one, many }) => ({ key: many(posts), author:
         one(users, ..) }))` -> ORM_RELATION (table arguments by module-scope /
         import binding identity; the relation key by a bounded source scan
         of the property before the call).
tRPC     builder `initTRPC.create()` / `initTRPC.context<..>().create()`
         (`@trpc/server`), aliases `const router = t.router` / `const
         publicProcedure = t.procedure[.use(..)]` (module scope; bounded text
         scan for member aliases), `router({ key: <procedure chain>.query |
         mutation | subscription(handler), sub: otherRouter })`: one
         RPC_IMPLEMENTATION per procedure path from every root router
         (a router nested nowhere), target = the handler (inline arrow ->
         its anonymous id, identifier -> the TS resolver).
TanStack Router  `routeTree.gen.ts` (generator banner): GENERATED_FILE
         linked to the route files it imports; GENERATED_BINDING route file
         -> generated tree; a TanStack app with `createFileRoute` files and no
         route tree -> UNRESOLVED `generated_absent`.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer.framework import idl
from analyzer.framework.orm import OrmFacts, snake
from analyzer_store import framework_facts as ff

ADAPTER = "ts.persistence@1"
LANG = "typescript_javascript"
_INPUTS = ("ts.call_sites", "ts.decorator_facts", "ts.import_bindings")
TYPEORM_REL = {"OneToMany": "one_to_many", "ManyToOne": "many_to_one", "OneToOne": "one_to_one",
               "ManyToMany": "many_to_many"}
TYPEORM_HOOKS = {"BeforeInsert": ("before_insert", 1), "AfterInsert": ("after_insert", 2),
                 "BeforeUpdate": ("before_update", 3), "AfterUpdate": ("after_update", 4),
                 "BeforeRemove": ("before_remove", 5), "AfterRemove": ("after_remove", 6),
                 "BeforeSoftRemove": ("before_soft_remove", 5), "AfterSoftRemove": ("after_soft_remove", 6),
                 "BeforeRecover": ("before_recover", 7), "AfterRecover": ("after_recover", 8),
                 "AfterLoad": ("after_load", 9)}
DRIZZLE_TABLES = {"pgTable": "drizzle-orm/pg-core", "mysqlTable": "drizzle-orm/mysql-core",
                  "sqliteTable": "drizzle-orm/sqlite-core"}
TRPC_KINDS = ("query", "mutation", "subscription")
# pass F09: Prisma model delegate operations -> read / write
_PRISMA_ACCESS = {**{k: "read" for k in ("findUnique", "findUniqueOrThrow", "findFirst", "findFirstOrThrow",
                                          "findMany", "count", "aggregate", "groupBy")},
                  **{k: "write" for k in ("create", "createMany", "createManyAndReturn", "update", "updateMany",
                                          "upsert", "delete", "deleteMany")}}


class _Ts:
    def __init__(self, *, detection: Any, scan_root: Optional[Path],
                 decorator_facts_by_file: Mapping[str, Mapping[str, Any]],
                 call_sites_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
                 raw_imports_by_file: Mapping[str, Sequence[Any]], graph_inputs: Mapping[str, Any]) -> None:
        from analyzer.framework.ts_values import TsValueResolver
        from analyzer.ts.ts_js_call_graph import _build_file_index

        self.detection = detection
        self.root = Path(scan_root) if scan_root else None
        self.decs = decorator_facts_by_file or {}
        self.sites = call_sites_by_file or {}
        self.gi = dict(graph_inputs or {})
        self.resolver = TsValueResolver(graph_inputs=self.gi, raw_imports_by_file=raw_imports_by_file or {})
        self.fi = _build_file_index(
            calls_by_file={}, decls_by_file=self.gi.get("decls_by_file") or {},
            classes_by_file=self.gi.get("classes_by_file") or {},
            resolved_imports_by_file=self.gi.get("resolved_imports_by_file") or {},
            class_records_by_file=self.gi.get("class_records_by_file"),
            lexical_bindings_by_file=self.gi.get("lexical_bindings_by_file"),
            export_evidence_by_file=self.gi.get("export_evidence_by_file"))
        self.orm = OrmFacts(language=LANG, adapter=ADAPTER)
        self.regs: List[Dict[str, Any]] = []
        self.rels: List[Dict[str, Any]] = []
        self.decls: List[Dict[str, Any]] = []
        self.diags: List[Dict[str, Any]] = []
        self.texts: Dict[str, bytes] = {}
        # pass F09: Prisma client delegate name -> model entity ids
        self.prisma_delegates: Dict[str, List[str]] = {}
        self.by_site: Dict[Tuple[str, int], Mapping[str, Any]] = {}
        for f, recs in self.sites.items():
            for r in recs or ():
                if isinstance(r, Mapping) and r.get("site") is not None:
                    self.by_site[(f, int(r["site"]))] = r

    # ------------------------------------------------------------------ helpers
    def detected(self, fw: str, f: str) -> bool:
        return bool(self.detection is not None and self.detection.detected_for_file(fw, f, "npm"))

    def data(self, f: str) -> bytes:
        if f not in self.texts:
            t = idl.read_text(self.root, f) if self.root is not None else None
            self.texts[f] = (t or "").encode("utf-8")
        return self.texts[f]

    def pkg(self, f: str, name: Optional[str], pos: int) -> Optional[Tuple[str, Optional[str], str]]:
        """(spec, imported, kind) of a module-scope package import binding."""
        if not name or self.resolver.scope(f).local(str(name), int(pos)):
            return None
        b = self.resolver.import_binding(f, str(name))
        if b is None or b[3]:
            return None
        spec, kind, imported, _dst = b
        return spec, (imported if kind == "named" else None), kind

    def from_pkg(self, f: str, name: Optional[str], pos: int, specs: Sequence[str]) -> Optional[str]:
        b = self.pkg(f, name, pos)
        if b is not None and b[2] == "named" and (b[0] in specs or any(b[0].startswith(s + "/") for s in specs)):
            return str(b[1] or name)
        return None

    def binding(self, f: str, name: str, pos: int) -> Optional[Tuple[str, str]]:
        """(file, exported/declared name) a module-scope identifier denotes:
        a same-file module declaration or a named import of an internal file."""
        if self.resolver.scope(f).local(name, pos):
            return None
        b = self.resolver.import_binding(f, name)
        if b is not None:
            spec, kind, imported, dst = b
            if dst and kind == "named":
                return str(dst), str(imported or name)
            return None
        return f, name

    def class_symbol(self, f: str, name: str, pos: int) -> Optional[str]:
        from analyzer.ts.ts_js_call_graph import _resolve_heritage_spec
        from analyzer_store.call_graph_types import make_symbol_id

        state, hit, _how = _resolve_heritage_spec(self.fi, f, {"kind": "identifier", "name": name}, pos,
                                                  type_position=False)
        return make_symbol_id(hit[0], name=hit[1]) if state == "resolved" and hit is not None else None

    def arrow_body(self, f: str, rng: Any) -> Optional[str]:
        if not isinstance(rng, (list, tuple)) or len(rng) != 2:
            return None
        txt = self.data(f)[int(rng[0]):int(rng[1])].decode("utf-8", errors="replace")
        _, sep, body = txt.partition("=>")
        return body.strip().strip("()").strip() if sep else None

    # ------------------------------------------------------------------ run
    def run(self) -> Dict[str, List[Any]]:
        self.prisma()
        self.prisma_access()
        self.typeorm()
        self.drizzle()
        self.trpc()
        self.tanstack()
        out = self.orm.finish()
        return {"registrations": self.regs + out["registrations"], "relations": self.rels + out["relations"],
                "declarations": self.decls + out["declarations"], "diagnostics": self.diags + out["diagnostics"]}

    # ------------------------------------------------------------------ Prisma
    def prisma(self) -> None:
        if self.root is None:
            return
        for rel in idl.find_files(self.root, (".prisma",)):
            if not self.detected("prisma", rel):
                continue
            parsed = idl.parse_prisma(idl.read_text(self.root, rel) or "")
            if parsed is None:
                self.diags.append({"framework": "prisma", "language": LANG, "kind": "ORM_ENTITY",
                                   "status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": "prisma_parse_error",
                                   "site": {"file": rel}, "rule": f"{ADAPTER}.prisma"})
                continue
            models = {m["name"]: m for m in parsed["models"]}
            for m in parsed["models"]:
                sym = f"{rel}#{m['name']}"
                self.prisma_delegates.setdefault(m["name"][:1].lower() + m["name"][1:], []).append(sym)
                if m.get("map"):
                    table, tst, src = m["map"], ff.EXACT, "@@map"
                elif m.get("map_status") == ff.UNRESOLVED:
                    table, tst, src = None, ff.UNRESOLVED, "@@map"
                else:
                    table, tst, src = m["name"], ff.EXACT, "model_name"
                self.orm.entity(framework="prisma", symbol=sym, file=rel, line=m["line"], marker="prisma:model",
                                rule="prisma.model", table=table, table_status=tst, table_source=src,
                                fields=[f["name"] for f in m["fields"]])
            for m in parsed["models"]:
                sym = f"{rel}#{m['name']}"
                for fld in m["fields"]:
                    other = models.get(str(fld.get("type") or ""))
                    if other is None or fld.get("scalar"):
                        continue
                    relf = fld.get("relation") or {}
                    extra: Dict[str, Any] = {}
                    if relf.get("name"):
                        extra["relation_name"] = relf["name"]
                    if fld["list"]:
                        back = [x for x in other["fields"] if x.get("type") == m["name"]]
                        if back and all(x["list"] for x in back) and not relf.get("fields"):
                            card, owning = "many_to_many", None
                            extra["join_table"] = "_" + "To".join(sorted([m["name"], other["name"]]))
                        else:
                            card, owning = "one_to_many", False
                    elif relf.get("fields"):
                        fks = list(relf.get("fields") or ())
                        unique = any(x["name"] in fks and "unique" in (x.get("attributes") or ()) for x in m["fields"])
                        card, owning = ("one_to_one" if unique else "many_to_one"), True
                        extra["fk"] = ",".join(fks)
                        if relf.get("references"):
                            extra["references"] = ",".join(relf["references"])
                    else:
                        card, owning = "one_to_one", False
                    self.orm.relation(framework="prisma", src=sym, field=fld["name"], file=rel, line=fld["line"],
                                      rule="prisma.relation_field", target={"status": ff.EXACT, "symbol": f"{rel}#{other['name']}"},
                                      cardinality=card, owning_side=owning, extra=extra)
            for g in parsed["generators"]:
                provider = g["entries"].get("provider")
                if provider not in ("prisma-client-js", "prisma-client"):
                    continue
                out = g["entries"].get("output")
                base = Path(rel).parent
                gen_dir = (base / out).as_posix() if isinstance(out, str) else "node_modules/.prisma/client"
                gen_dir = _norm(gen_dir)
                present = [] if gen_dir.startswith("node_modules") else sorted(
                    p for p in idl.find_files(self.root, (".d.ts", ".js", ".ts"))
                    if p.startswith(gen_dir + "/") and Path(p).name in ("index.d.ts", "index.js", "client.ts", "index.ts"))
                if not present:
                    self.diags.append(idl.generated_absent_row(
                        framework="prisma", language=LANG, kind="GENERATED_BINDING", raw=f"{rel}#generator:{g['name']}",
                        file=rel, line=g["line"], rule=f"{ADAPTER}.prisma_client", expected_output=gen_dir,
                        provider=provider))
                    continue
                gfile = present[0]
                for m in parsed["models"]:
                    self.orm.binding(framework="prisma", src=f"{rel}#{m['name']}", dst=gfile, generator=str(provider),
                                     attributes={"binding": "client_delegate", "delegate": m["name"][:1].lower() + m["name"][1:],
                                                 "generated_file": gfile})
                self.decls.append(idl.generated_file_decl(
                    framework="prisma", language=LANG, rel=gfile,
                    header={"generator": provider, "generator_family": "prisma", "marker": "prisma:generator_output"},
                    linked=[f"{rel}#{m['name']}" for m in parsed["models"]], adapter=ADAPTER))

    def prisma_access(self) -> None:
        """Pass F09: `client.<delegate>.<op>(..)` on a proven PrismaClient -> ORM_ACCESS."""
        from analyzer_store.call_graph_types import make_symbol_id

        if not self.prisma_delegates:
            return
        clients: Set[Tuple[str, str]] = set()
        for f in sorted(self.sites):
            for r in self.sites[f] or ():
                callee, asg = r.get("callee") or {}, r.get("assigned") or {}
                if not (r.get("new") and r.get("caller") is None and callee.get("kind") == "ident"
                        and asg.get("decl") in ("const", "let") and asg.get("name")):
                    continue
                if self.from_pkg(f, callee.get("name"), int(callee.get("pos") or 0), ("@prisma/client",)) == "PrismaClient":
                    clients.add((f, str(asg["name"])))
        if not clients:
            return
        for f in sorted(self.sites):
            if not self.detected("prisma", f):
                continue
            for r in self.sites[f] or ():
                callee, obj = r.get("callee") or {}, r.get("object") or {}
                head = obj.get("object") or {}
                if callee.get("kind") != "member" or obj.get("kind") != "member" or head.get("kind") != "ident":
                    continue
                b = self.binding(f, str(head.get("name")), int(head.get("pos") or 0))
                if b is None or b not in clients:
                    continue
                delegate, op = str(obj.get("name")), str(callee.get("name"))
                if delegate.startswith("$"):
                    continue
                caller = make_symbol_id(f, name=str(r.get("path") or "<module>"))
                raw = f"{head.get('name')}.{delegate}.{op}"
                models = sorted(self.prisma_delegates.get(delegate) or ())
                if len(models) != 1:
                    row = {"framework": "prisma", "language": LANG, "kind": "ORM_ACCESS",
                           "status": ff.AMBIGUOUS if models else ff.UNRESOLVED,
                           "reason": "string_target_ambiguous" if models else "string_target_unmatched",
                           "raw": raw, "site": {"file": f, "line": r.get("line"), "caller_symbol": caller},
                           "rule": f"{ADAPTER}.prisma_delegate"}
                    if models:
                        row["candidates"] = models
                    self.diags.append(row)
                    continue
                self.rels.append({"kind": "ORM_ACCESS", "src": caller, "dst": models[0], "status": ff.EXACT,
                                  "framework": "prisma", "language": LANG,
                                  "attributes": {"delegate": delegate, "operation": op,
                                                 "access": _PRISMA_ACCESS.get(op, "unknown"),
                                                 "client": f"{b[0]}#{b[1]}", "file": f, "line": r.get("line"),
                                                 "rule": "prisma.client_delegate"}})

    # ------------------------------------------------------------------ TypeORM
    def typeorm(self) -> None:
        from analyzer_store.call_graph_types import make_symbol_id, ts_js_member_name

        classes: List[Tuple[str, Mapping[str, Any]]] = []
        for f in sorted(self.decs):
            for c in (self.decs[f] or {}).get("classes") or ():
                if isinstance(c, Mapping) and c.get("name"):
                    classes.append((f, c))
        entities: Set[str] = set()
        for f, c in classes:
            if not self.detected("typeorm", f):
                continue
            ent = next((d for d in c.get("decorators") or () if self.from_pkg(f, d.get("name"), int(d.get("site") or 0),
                                                                                ("typeorm",)) == "Entity"), None)
            if ent is None:
                continue
            sym = make_symbol_id(f, name=str(c["name"]))
            entities.add(sym)
            a0 = next(iter(ent.get("args") or ()), None)
            table, tst, src = snake(str(c["name"])), ff.PARTIAL, "naming_convention"
            if isinstance(a0, Mapping) and a0.get("kind") == "string":
                table, tst, src = str(a0.get("value")), ff.EXACT, "@Entity(name)"
            elif isinstance(a0, Mapping) and a0.get("kind") == "object":
                nm = (a0.get("fields") or {}).get("name")
                if isinstance(nm, Mapping) and nm.get("kind") == "string":
                    table, tst, src = str(nm.get("value")), ff.EXACT, "@Entity({name})"
                elif nm is not None:
                    table, tst, src = None, ff.UNRESOLVED, "@Entity({name})"
            fields = [str(m.get("name")) for m in c.get("members") or () if m.get("kind") in ("field", "accessor")]
            self.orm.entity(framework="typeorm", symbol=sym, file=f, line=c.get("line"), marker="typeorm:Entity",
                            rule="typeorm.Entity", table=table, table_status=tst, table_source=src, fields=fields)
            for m in c.get("members") or ():
                decs = {self.from_pkg(f, d.get("name"), int(d.get("site") or 0), ("typeorm",)): d
                        for d in m.get("decorators") or ()}
                decs.pop(None, None)
                relk = next((k for k in decs if k in TYPEORM_REL), None)
                if relk is not None and m.get("kind") in ("field", "accessor"):
                    d = decs[relk]
                    args = list(d.get("args") or ())
                    body = self.arrow_body(f, (args[0] or {}).get("range")) if args and args[0].get("kind") == "arrow" else None
                    target: Dict[str, Any]
                    if body and re.fullmatch(r"[A-Za-z_$][\w$]*", body):
                        pos = int((args[0].get("range") or [0])[0]) + self.data(f)[int(args[0]["range"][0]):int(args[0]["range"][1])].decode(
                            "utf-8", errors="replace").find(body) if args[0].get("range") else 0
                        tsym = self.class_symbol(f, body, pos)
                        target = {"status": ff.EXACT, "symbol": tsym} if tsym else {"status": ff.UNRESOLVED,
                                                                                     "reason": "string_target_unmatched",
                                                                                     "raw": body}
                    elif args and args[0].get("kind") == "string":
                        target = {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": str(args[0].get("value"))}
                    else:
                        target = {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": str(body or "")}
                    extra: Dict[str, Any] = {}
                    if len(args) > 1 and args[1].get("kind") == "arrow":
                        inv = self.arrow_body(f, args[1].get("range"))
                        im = re.fullmatch(r"[A-Za-z_$][\w$]*\s*\.\s*([A-Za-z_$][\w$]*)", inv or "")
                        if im:
                            extra["mapped_by"] = im.group(1)
                    jc = decs.get("JoinColumn")
                    if jc is not None:
                        ja = next(iter(jc.get("args") or ()), None)
                        nm = ((ja or {}).get("fields") or {}).get("name") if isinstance(ja, Mapping) else None
                        if isinstance(nm, Mapping) and nm.get("kind") == "string":
                            extra["fk"] = str(nm.get("value"))
                    jt = decs.get("JoinTable")
                    if jt is not None:
                        ja = next(iter(jt.get("args") or ()), None)
                        nm = ((ja or {}).get("fields") or {}).get("name") if isinstance(ja, Mapping) else None
                        extra["join_table"] = str(nm.get("value")) if isinstance(nm, Mapping) and nm.get("kind") == "string" \
                            else "default"
                    card = TYPEORM_REL[relk]
                    owning = {"many_to_one": True, "one_to_many": False,
                              "one_to_one": jc is not None, "many_to_many": jt is not None}[card]
                    if card == "one_to_many":
                        extra.setdefault("inverse_required", True)
                    self.orm.relation(framework="typeorm", src=sym, field=str(m.get("name")), file=f, line=m.get("line"),
                                      rule=f"typeorm.{relk}", target=target, cardinality=card, owning_side=owning,
                                      extra={k: v for k, v in extra.items() if k != "inverse_required"})
                hook = next((k for k in decs if k in TYPEORM_HOOKS), None)
                if hook is not None and m.get("kind") == "method":
                    phase, rank = TYPEORM_HOOKS[hook]
                    self.orm.hook(framework="typeorm", owner=sym,
                                  symbol=make_symbol_id(f, name=ts_js_member_name(str(c["name"]), str(m.get("name")),
                                                                                bool(m.get("static")))),
                                  file=f, line=m.get("line"), phase=phase, rank=rank, registrar=f"typeorm.{hook}",
                                  mechanism="decorator", rule=f"typeorm.{hook}", inputs=_INPUTS)

    # ------------------------------------------------------------------ Drizzle
    def drizzle(self) -> None:
        from analyzer_store.call_graph_types import make_symbol_id

        tables: Dict[Tuple[str, str], str] = {}
        rel_calls: List[Tuple[str, Mapping[str, Any]]] = []
        for f in sorted(self.sites):
            if not self.detected("drizzle", f):
                continue
            for r in self.sites[f] or ():
                callee = r.get("callee") or {}
                if callee.get("kind") != "ident":
                    continue
                name = str(callee.get("name") or "")
                pos = int(callee.get("pos") or r.get("site") or 0)
                imported = self.from_pkg(f, name, pos, ("drizzle-orm",))
                if imported in DRIZZLE_TABLES:
                    asg = r.get("assigned") or {}
                    args = list(r.get("args") or ())
                    if r.get("caller") or not asg.get("name"):
                        self.orm.diag(framework="drizzle", kind="ORM_ENTITY", status=ff.UNRESOLVED,
                                      reason="unsupported_form", file=f, line=r.get("line"), raw=name,
                                      rule="drizzle.table_not_module_const")
                        continue
                    sym = make_symbol_id(f, name=str(asg["name"]))
                    tables[(f, str(asg["name"]))] = sym
                    a0 = args[0] if args else {}
                    lit = a0.get("kind") == "string"
                    cols = sorted(((args[1] if len(args) > 1 else {}).get("fields") or {}).keys())
                    self.orm.entity(framework="drizzle", symbol=sym, file=f, line=r.get("line"), marker=f"drizzle:{imported}",
                                    rule=f"drizzle.{imported}", table=str(a0.get("value")) if lit else None,
                                    table_status=ff.EXACT if lit else ff.UNRESOLVED,
                                    table_source=f"{imported}(name)", fields=cols,
                                    extra={"dialect": DRIZZLE_TABLES[imported].split("/", 1)[1].split("-", 1)[0]})
                elif imported == "relations":
                    rel_calls.append((f, r))
        for f, r in rel_calls:
            args = list(r.get("args") or ())
            if len(args) < 2 or args[0].get("kind") != "ident":
                continue
            b = self.binding(f, str(args[0].get("name")), int(args[0].get("pos") or 0))
            src = tables.get(b) if b else None
            if not src:
                self.orm.diag(framework="drizzle", kind="ORM_RELATION", status=ff.UNRESOLVED,
                              reason="string_target_unmatched", file=f, line=r.get("line"),
                              raw=str(args[0].get("name")), rule="drizzle.relations")
                continue
            anon = str(args[1].get("anon") or "")
            text = self.data(f)
            for inner in self.sites.get(f) or ():
                ic = inner.get("callee") or {}
                if str(inner.get("path") or "") != anon or ic.get("kind") != "ident" or ic.get("name") not in ("one", "many"):
                    continue
                iargs = list(inner.get("args") or ())
                if not iargs or iargs[0].get("kind") != "ident":
                    continue
                tb = self.binding(f, str(iargs[0].get("name")), int(iargs[0].get("pos") or 0))
                tsym = tables.get(tb) if tb else None
                before = text[max(0, int(inner.get("site") or 0) - 200):int(inner.get("site") or 0)].decode(
                    "utf-8", errors="replace")
                km = re.search(r"([A-Za-z_$][\w$]*)\s*:\s*$", before)
                key = km.group(1) if km else str(iargs[0].get("name"))
                card = "one_to_many" if ic.get("name") == "many" else "many_to_one"
                extra: Dict[str, Any] = {}
                if card == "many_to_one":
                    has_fields = len(iargs) > 1 and "fields" in ((iargs[1] or {}).get("fields") or {})
                    if not has_fields:
                        card = "one_to_one"
                    extra["config"] = "fields" if has_fields else "none"
                self.orm.relation(framework="drizzle", src=src, field=key, file=f, line=inner.get("line"),
                                  rule=f"drizzle.{ic.get('name')}", target={"status": ff.EXACT, "symbol": tsym} if tsym else
                                  {"status": ff.UNRESOLVED, "reason": "string_target_unmatched",
                                   "raw": str(iargs[0].get("name"))},
                                  cardinality=card, owning_side=card == "many_to_one", extra=extra)

    # ------------------------------------------------------------------ tRPC
    def trpc(self) -> None:
        from analyzer_store.call_graph_types import make_symbol_id

        builders: Set[Tuple[str, str]] = set()
        roles: Dict[Tuple[str, str], str] = {}        # (file, const) -> router | procedure
        for f in sorted(self.sites):
            if not self.detected("trpc", f):
                continue
            for r in self.sites[f] or ():
                callee, obj = r.get("callee") or {}, r.get("object") or {}
                asg = r.get("assigned") or {}
                if callee.get("kind") != "member" or callee.get("name") != "create" or r.get("caller") or not asg.get("name"):
                    continue
                base = obj
                if obj.get("kind") == "call":
                    base = (self.by_site.get((f, int(obj.get("site") or 0))) or {}).get("object") or {}
                if base.get("kind") == "ident" and self.from_pkg(f, base.get("name"), int(base.get("pos") or 0),
                                                                 ("@trpc/server",)) == "initTRPC":
                    builders.add((f, str(asg["name"])))
        if not builders:
            return
        files_with_builder = sorted({f for f, _ in builders})
        for f in files_with_builder:
            text = self.data(f).decode("utf-8", errors="replace")
            for m in re.finditer(r"(?m)^\s*(?:export\s+)?const\s+([A-Za-z_$][\w$]*)\s*=\s*([A-Za-z_$][\w$]*)\s*\.\s*"
                                 r"(router|procedure|mergeRouters)\s*;?\s*$", text):
                if (f, m.group(2)) in builders:
                    roles[(f, m.group(1))] = "router" if m.group(3) in ("router", "mergeRouters") else "procedure"
        for f in sorted(self.sites):
            for r in self.sites[f] or ():
                asg = r.get("assigned") or {}
                if r.get("caller") or not asg.get("name"):
                    continue
                if self._procedure_base(f, r, builders, roles):
                    roles.setdefault((f, str(asg["name"])), "procedure")

        def role_of(f: str, name: str, pos: int) -> Optional[str]:
            b = self.binding(f, name, pos)
            if b is None:
                return None
            if b in builders:
                return "builder"
            return roles.get(b)

        routers: Dict[str, Dict[str, Any]] = {}       # router symbol -> {file, rec, entries}
        nested: Set[str] = set()
        for f in sorted(self.sites):
            if not self.detected("trpc", f):
                continue
            for r in self.sites[f] or ():
                callee, obj = r.get("callee") or {}, r.get("object") or {}
                is_router = False
                if callee.get("kind") == "ident" and role_of(f, str(callee.get("name") or ""),
                                                              int(callee.get("pos") or r.get("site") or 0)) == "router":
                    is_router = True
                elif callee.get("kind") == "member" and callee.get("name") in ("router", "mergeRouters") and \
                        obj.get("kind") == "ident" and role_of(f, str(obj.get("name") or ""), int(obj.get("pos") or 0)) == "builder":
                    is_router = True
                if not is_router:
                    continue
                asg = r.get("assigned") or {}
                rsym = make_symbol_id(f, name=str(asg.get("name"))) if asg.get("name") and not r.get("caller") else \
                    make_symbol_id(f, name=f"<router@{r.get('line')}:{r.get('col')}>")
                a0 = next(iter(r.get("args") or ()), None)
                routers[rsym] = {"file": f, "rec": r, "fields": dict((a0 or {}).get("fields") or {}) if
                                 isinstance(a0, Mapping) and a0.get("kind") == "object" else None}
        # nested routers
        children: Dict[str, List[Tuple[str, Any]]] = {}
        for rsym, info in routers.items():
            f = info["file"]
            if info["fields"] is None:
                self.diags.append({"framework": "trpc", "language": LANG, "kind": "RPC_IMPLEMENTATION",
                                   "status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": rsym,
                                   "site": {"file": f, "line": info["rec"].get("line")}, "rule": f"{ADAPTER}.trpc.router"})
                continue
            for key, v in sorted(info["fields"].items()):
                if v.get("kind") == "ident":
                    b = self.binding(f, str(v.get("name")), int(v.get("pos") or 0))
                    sub = make_symbol_id(b[0], name=b[1]) if b else None
                    if sub in routers:
                        nested.add(sub)
                        children.setdefault(rsym, []).append((key, ("router", sub)))
                        continue
                    children.setdefault(rsym, []).append((key, ("unknown", v)))
                elif v.get("kind") == "call" and v.get("name") in TRPC_KINDS:
                    children.setdefault(rsym, []).append((key, ("procedure", v)))
                else:
                    children.setdefault(rsym, []).append((key, ("unknown", v)))
        pending: List[Tuple[str, str, str, Mapping[str, Any], Optional[int], str]] = []

        def walk(rsym: str, prefix: List[str], root: str, seen: Tuple[str, ...]) -> None:
            if rsym in seen or len(seen) > 8:
                return
            f = routers[rsym]["file"]
            for key, (kind, v) in children.get(rsym, []):
                path = prefix + [key]
                if kind == "router":
                    walk(v, path, root, seen + (rsym,))
                elif kind == "procedure":
                    rec = self.by_site.get((f, int(v.get("site") or 0))) or {}
                    if not self._procedure_base(f, rec, builders, roles):
                        self.diags.append(ff.registrar_unproven_row(
                            framework="trpc", language=LANG, kind="RPC_IMPLEMENTATION",
                            site={"file": f, "line": rec.get("line")}, raw=".".join(path), rule=f"{ADAPTER}.trpc.procedure"))
                        continue
                    h = next(iter(rec.get("args") or ()), None)
                    ticket = None
                    if isinstance(h, Mapping) and h.get("kind") == "ident":
                        ticket = self.resolver.request(f, str(h["name"]), pos=int(h.get("pos") or 0), line=rec.get("line"))
                    pending.append((rsym, ".".join(path), root, rec, ticket, str(v.get("name"))))
                else:
                    self.diags.append({"framework": "trpc", "language": LANG, "kind": "RPC_IMPLEMENTATION",
                                       "status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": ".".join(path),
                                       "site": {"file": f}, "rule": f"{ADAPTER}.trpc.router_entry"})

        for rsym in sorted(routers):
            if rsym not in nested:
                walk(rsym, [], rsym, ())
        for rsym, path, root, rec, ticket, pkind in pending:
            f = routers[rsym]["file"]
            h = next(iter(rec.get("args") or ()), None)
            if isinstance(h, Mapping) and h.get("kind") in ("arrow", "function") and h.get("anon"):
                target = {"status": ff.EXACT, "symbol": make_symbol_id(f, name=str(h["anon"])),
                          "reason": "ts_js_inline_callback"}
            elif ticket is not None:
                target = dict(self.resolver.outcome(ticket))
            else:
                target = {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": str((h or {}).get("kind"))}
            self.regs.append(ff.make_registration(
                framework="trpc", language=LANG, kind="RPC_IMPLEMENTATION", mechanism="dsl_call",
                site={"file": f, "line": rec.get("line"), "col": rec.get("col"), "caller_symbol": rsym,
                      "registrar": f"@trpc/server:procedure.{pkind}"},
                target={k: v for k, v in target.items() if k != "anonymous"}, adapter=ADAPTER, rule=f"trpc.{pkind}",
                inputs=_INPUTS,
                attributes={"rpc": {"protocol": "trpc", "procedure_kind": pkind, "method": path, "path_status": ff.EXACT,
                                    "router": rsym, "root_router": root, "join": f"trpc:{path}"}},
                registrar_leaf=f"{root.split('#', 1)[-1]}:{path}"))

    def _procedure_base(self, f: str, rec: Mapping[str, Any], builders: Set[Tuple[str, str]],
                        roles: Mapping[Tuple[str, str], str]) -> bool:
        """True when the call chain of `rec` starts at a proven procedure
        builder (`t.procedure`, an alias `publicProcedure`)."""
        cur = rec.get("object") or {}
        for _ in range(12):
            k = cur.get("kind")
            if k == "ident":
                b = self.binding(f, str(cur.get("name") or ""), int(cur.get("pos") or 0))
                return b is not None and roles.get(b) == "procedure"
            if k == "member":
                o = cur.get("object") or {}
                if cur.get("name") == "procedure" and o.get("kind") == "ident":
                    b = self.binding(f, str(o.get("name") or ""), int(o.get("pos") or 0))
                    return b is not None and b in builders
                return False
            if k == "call":
                nxt = self.by_site.get((f, int(cur.get("site") or 0)))
                if nxt is None:
                    return False
                cur = nxt.get("object") or {}
                continue
            return False
        return False

    # ------------------------------------------------------------------ TanStack Router
    def tanstack(self) -> None:
        resolved = self.gi.get("resolved_imports_by_file") or {}
        manifests = getattr(self.detection, "manifests", None)

        def scope(f: str) -> str:
            return (manifests.scope_for("npm", f) if manifests is not None else None) or "."
        trees = set()        # npm scopes that have a generated route tree
        for f in sorted(set(self.sites) | set(resolved)):
            if not f.endswith((".gen.ts", ".gen.js", ".gen.tsx")) or not self.detected("tanstack_router", f):
                continue
            h = idl.generated_header(self.data(f).decode("utf-8", errors="replace"))
            if h is None or h.get("generator_family") != "tanstack_router":
                continue
            trees.add(scope(f))
            linked = sorted({str(getattr(ri, "dst_node_id", "") or "") for ri in resolved.get(f) or ()
                             if getattr(ri, "dst_node_id", None)})
            for route_file in linked:
                self.rels.append({"kind": "GENERATED_BINDING", "src": route_file, "dst": f, "status": ff.EXACT,
                                  "framework": "tanstack_router", "language": LANG,
                                  "attributes": {"generator": h.get("generator"), "generated_file": f,
                                                 "binding": "route_tree_entry", "binding_status": ff.EXACT,
                                                 "endpoint_kind": "file"}})
            self.decls.append(idl.generated_file_decl(framework="tanstack_router", language=LANG, rel=f, header=h,
                                                      linked=linked, adapter=ADAPTER))
        # file-based TanStack routes without a generated tree: one row per npm scope (a tree in one package of
        # a monorepo says nothing about another package)
        reported = set()
        for f in sorted(self.sites):
            if not self.detected("tanstack_router", f) or scope(f) in trees or scope(f) in reported:
                continue
            for r in self.sites[f] or ():
                c = r.get("callee") or {}
                if c.get("kind") == "ident" and self.from_pkg(f, c.get("name"), int(c.get("pos") or 0),
                                                              ("@tanstack/react-router", "@tanstack/router",
                                                               "@tanstack/solid-router")) == "createFileRoute":
                    self.diags.append(idl.generated_absent_row(
                        framework="tanstack_router", language=LANG, kind="GENERATED_BINDING", raw=f, file=f,
                        line=r.get("line"), rule=f"{ADAPTER}.tanstack_route_tree", expected_output="routeTree.gen.ts"))
                    reported.add(scope(f))
                    break


def _norm(p: str) -> str:
    parts: List[str] = []
    for seg in p.replace("\\", "/").split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    return "/".join(parts)


def ts_persistence(*, detection: Any = None, scan_root: Optional[Path] = None,
                   decorator_facts_by_file: Optional[Mapping[str, Mapping[str, Any]]] = None,
                   call_sites_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
                   raw_imports_by_file: Optional[Mapping[str, Sequence[Any]]] = None,
                   graph_inputs: Optional[Mapping[str, Any]] = None, **_unused: Any) -> Dict[str, List[Any]]:
    return _Ts(detection=detection, scan_root=scan_root, decorator_facts_by_file=decorator_facts_by_file or {},
               call_sites_by_file=call_sites_by_file or {}, raw_imports_by_file=raw_imports_by_file or {},
               graph_inputs=graph_inputs or {}).run()
