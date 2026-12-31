# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/structural/model.py
"""Normalized structural facts and conservative call resolution (fork patch 0043).

`StructuralModel.from_facts` validates a `pviz.lang_facts@v1` document (malformed rows are
dropped and counted, never guessed), builds the repository symbol tables, and resolves every
call site to RESOLVED_INTERNAL / EXTERNAL / AMBIGUOUS / UNRESOLVED:

  1. a helper-resolved `target` that names a repository method        -> RESOLVED_INTERNAL
     (several helper `candidates` that all name repository methods    -> AMBIGUOUS)
  2. a helper `external` name                                          -> EXTERNAL
  3. receiver this/self/static: the caller's owner and its declared bases (own, then bases in
     declaration order, breadth-first)                                 -> RESOLVED_INTERNAL
     receiver parent: the owner's bases only
  4. receiver class / typed / new with a `receiver_type`: that type and its bases; a type that
     is not declared in the repository                                 -> EXTERNAL
  5. function calls: the qualified candidates the helper supplied (namespace, then global)
  6. anything else (unknown variable receivers, dynamic names)         -> UNRESOLVED

More than one equally ranked candidate (e.g. C# overloads in syntax mode) is AMBIGUOUS.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from analyzer_store.call_graph_types import DYNAMIC_KINDS  # accuracy overhaul: the `dynamic_kind` vocabulary

TYPE_KINDS = ("class", "interface", "struct", "enum", "record", "trait")
METHOD_KINDS = ("method", "constructor", "function")
BASE_RELATIONS = ("extends", "implements", "uses")
PARSE_STATUSES = ("ok", "recovered", "error")
# fork patch 0044: why a helper could not resolve a call (it only refines an UNRESOLVED reason)
CALL_HINTS = ("missing_dependency", "dynamic", "local_function",
              # accuracy overhaul (C / C++, 2026-12-11): one of several platform definitions chosen by directory / all of
              # them when none is nearer / a call of a repository `#define`
              "platform_variant", "platform_variants", "repository_macro", "repository_macro_calls")
# fork patch 0049: constructor method names of the structural languages (PHP __construct, C# <init>)
CONSTRUCTOR_NAMES = ("__construct", "<init>")
# Fork patch 0103: a class declaring one of these can answer a call for ANY method name at runtime.
MAGIC_CALL_NAMES = ("__call", "__callStatic")


# packages whose presence in the repository's manifests / lock makes the pack's framework the repository's own
_TEST_PACK_REQUIRES = {"php": ("phpunit/phpunit", "pestphp/pest", "symfony/phpunit-bridge", "orchestra/testbench")}


@lru_cache(maxsize=None)
def _test_pack_names(language: str) -> frozenset:
    """Public API names of the test framework a language's tests call into (accuracy overhaul L2; packs/phpunit_api.json,
    built by dev/overhaul/build_php_test_pack.py from PHPUnit 9 to 12). Empty for a language without a pack."""
    fname = {"php": "phpunit_api.json"}.get(language)
    if not fname:
        return frozenset()
    from diagnostics.logging import load_pack

    data = load_pack(Path(__file__).parent / "packs" / fname, fname[:-5], language=language)
    return frozenset(str(n) for n in data.get("names") or ()) if data is not None else frozenset()


@lru_cache(maxsize=None)
def _test_library_names(language: str) -> Mapping[str, frozenset]:
    """Per test library of the pack (`mockery/mockery`), the public API names a test calls into; each applies only in a repository that
    declares the library."""
    fname = {"php": "phpunit_api.json"}.get(language)
    if not fname:
        return {}
    from diagnostics.logging import load_pack

    data = load_pack(Path(__file__).parent / "packs" / fname, fname[:-5], language=language)
    libs = (data or {}).get("libraries") or {}
    return {str(k): frozenset(str(n) for n in v) for k, v in libs.items() if isinstance(v, list)}


_LARAVEL_REQUIRES = ("laravel/framework", "illuminate/database", "illuminate/routing", "illuminate/console", "illuminate/support")
_MODEL_ROOT = "Illuminate\\Database\\Eloquent\\Model"
# accuracy overhaul (Laravel): where a typed chain leaves the repository onto the Eloquent objects, and the factory classes
_ELOQUENT_PREFIXES = ("Illuminate\\Database\\Eloquent\\", "Illuminate\\Database\\Query\\Builder", "Illuminate\\Support\\Collection")
_HAS_FACTORY = "Illuminate\\Database\\Eloquent\\Factories\\HasFactory"
_FACTORY_ROOT = "Illuminate\\Database\\Eloquent\\Factories\\Factory"


@lru_cache(maxsize=None)
def _laravel_pack() -> Mapping[str, Any]:
    """The names the Laravel framework answers (accuracy overhaul L2; packs/laravel_api.json, built by dev/overhaul/build_laravel_pack.py):
    per framework class / trait a repository class names in extends / uses, the chain names an Eloquent model's builder, collections and
    relations answer, and the DB / Schema facades'. Empty without the file."""
    from diagnostics.logging import load_pack

    data = load_pack(Path(__file__).parent / "packs" / "laravel_api.json", "laravel_api", language="php")
    if data is None:
        return {}
    return {
        "classes": {k: frozenset(v) for k, v in (data.get("classes") or {}).items()},
        "model_chain": frozenset(data.get("model_chain") or ()),
        "factory": frozenset(data.get("factory") or ()),
        "facades": {k: frozenset(v) for k, v in (data.get("facades") or {}).items()},
        "prefixes": tuple(data.get("dynamic_prefixes") or ()),
        "families": [
            {"names": frozenset(f.get("names") or ()), "types": frozenset(f.get("types") or ()), "facades": frozenset(f.get("facades") or ()),
             "functions": frozenset(f.get("functions") or ()), "roots": frozenset(f.get("roots") or ()),
             "self_names": frozenset(f.get("self_names") or ()), "terminal": frozenset(f.get("terminal") or ())}
            for f in (data.get("families") or {}).values()
        ],
        "aliases": {k: v for k, v in (data.get("aliases") or {}).items() if isinstance(v, str)},
        "self_api": {k: frozenset(v) for k, v in (data.get("self_api") or {}).items()},
    }


def _start_label(call: Mapping[str, Any]) -> str:
    """A chain start as text for an EXTERNAL target, without the zero-argument marker of a function start (`func:setting|#0`)."""
    return str(call.get("chain_start") or "").replace("|#0", "")


def _s(v: Any) -> Optional[str]:
    return v if isinstance(v, str) and v else None


def _i(v: Any) -> int:
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def _attrs(rows: Any) -> List[Dict[str, Any]]:
    out = []
    for a in rows if isinstance(rows, list) else ():
        if isinstance(a, Mapping) and _s(a.get("name")):
            out.append({"name": a["name"], "args": [str(x) for x in (a.get("args") or [])][:16],
                        "line": _i(a.get("line"))})
    return out


@dataclass
class FileFacts:
    rel: str
    parse_status: str
    error: Optional[str]
    namespace: Optional[str]
    imports: List[Dict[str, Any]] = field(default_factory=list)
    types: List[Dict[str, Any]] = field(default_factory=list)
    methods: List[Dict[str, Any]] = field(default_factory=list)
    calls: List[Dict[str, Any]] = field(default_factory=list)
    references: List[Dict[str, Any]] = field(default_factory=list)
    top_level_statements: bool = False      # 0054: the helper saw top-level statements (C#)
    inactive_names: List[str] = field(default_factory=list)  # 0111: identifiers in preprocessor-disabled text (C#)
    # Phase 7 (2026-12-02, PHP): constants whose value the helper read as URL text: [{name, text}] (text None: not
    # a URL text); names are fully qualified (`App\\Urls::BASE`, `App\\ORDERS`, `GLOBAL_NAME`)
    string_consts: List[Dict[str, Any]] = field(default_factory=list)
    # 2026-12-02 (C#): `x.BaseAddress = <url>` assignments: [{owner, target, value, typed_client, line}]
    base_addresses: List[Dict[str, Any]] = field(default_factory=list)
    # 2026-12-02 (PHP): `$this->x = new Client(['base_uri' => ..])`: [{owner, caller, class, target, value, line}]
    base_uris: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class StructuralModel:
    language: str
    files: Dict[str, FileFacts]
    mode: str
    helper: Dict[str, Any]
    analysis: Dict[str, Any]
    dropped_rows: int = 0
    # symbol tables
    type_files: Dict[str, List[str]] = field(default_factory=dict)        # type id -> declaring files
    type_kind: Dict[str, str] = field(default_factory=dict)
    type_bases: Dict[str, List[Tuple[str, str]]] = field(default_factory=dict)  # id -> [(base id, relation)]
    method_file: Dict[str, str] = field(default_factory=dict)             # method id -> file
    method_owner: Dict[str, Optional[str]] = field(default_factory=dict)
    methods_by_owner: Dict[str, Dict[str, List[str]]] = field(default_factory=dict)
    functions: Dict[str, str] = field(default_factory=dict)               # function id -> method id
    method_return: Dict[str, str] = field(default_factory=dict)           # method / function id -> declared return class ("static": own class)
    external_bases: Dict[str, List[str]] = field(default_factory=dict)   # type id -> non-repository base names
    return_chain: Dict[str, Tuple[str, Tuple[str, ...]]] = field(default_factory=dict)
    return_noargs: Dict[str, Tuple[str, Tuple[str, ...]]] = field(default_factory=dict)  # PHP: function id -> what it returns without arguments  # PHP: method id -> its one `return <chain>`
    prop_types: Dict[str, Dict[str, str]] = field(default_factory=dict)  # PHP: type id -> {typed property -> class}
    method_names: Set[str] = field(default_factory=set)                   # 0103: every method/function name the repository declares
    type_names: Set[str] = field(default_factory=set)                     # 0110: simple name of every type the repository declares
    inactive_names: Set[str] = field(default_factory=set)                 # 0111: names that occur in preprocessor-disabled text

    # ------------------------------------------------------------------ build
    @classmethod
    def from_facts(cls, facts: Mapping[str, Any], *, language: str, in_scope: Iterable[str]) -> "StructuralModel":
        scope = set(in_scope)
        dropped = 0
        files: Dict[str, FileFacts] = {}
        raw_files = facts.get("files") if isinstance(facts.get("files"), Mapping) else {}
        for rel, rec in raw_files.items():
            if not isinstance(rec, Mapping) or rel not in scope:
                dropped += 1
                continue
            status = rec.get("parse_status") if rec.get("parse_status") in PARSE_STATUSES else "error"
            ff = FileFacts(rel=rel, parse_status=status, error=_s(rec.get("error")),
                           namespace=_s(rec.get("namespace")),
                           top_level_statements=rec.get("top_level_statements") is True)
            ff.inactive_names = [str(x) for x in (rec.get("inactive_names") or ()) if isinstance(x, str)][:20000]
            for imp in rec.get("imports") or ():
                if isinstance(imp, Mapping) and _s(imp.get("name")):
                    ff.imports.append({"name": imp["name"], "alias": _s(imp.get("alias")),
                                       "kind": _s(imp.get("kind")) or "import", "line": _i(imp.get("line")),
                                       "target": _s(imp.get("target")),
                                       # 2026-12-02: a file the import names directly (C / C++ `#include "x.h"`)
                                       "file": _s(imp.get("file"))})
                else:
                    dropped += 1
            for t in rec.get("types") or ():
                if not (isinstance(t, Mapping) and _s(t.get("id")) and t.get("kind") in TYPE_KINDS):
                    dropped += 1
                    continue
                bases = []
                for b in t.get("bases") or ():
                    if isinstance(b, Mapping) and _s(b.get("name")) and b.get("relation") in BASE_RELATIONS:
                        bases.append({"name": b["name"], "id": _s(b.get("id")), "relation": b["relation"],
                                      "status": b.get("status") if b.get("status") in
                                      ("RESOLVED", "EXTERNAL", "UNRESOLVED") else "UNRESOLVED"})
                ff.types.append({"id": t["id"], "name": _s(t.get("name")) or t["id"], "kind": t["kind"],
                                 "line": _i(t.get("line")), "end_line": _i(t.get("end_line")),
                                 "partial": bool(t.get("partial")), "bases": bases,
                                 "attributes": _attrs(t.get("attributes")),
                                 # accuracy overhaul (PHP): typed properties, name -> class
                                 "props": {str(k): v for k, v in (t.get("props") or {}).items() if _s(v)}
                                 if isinstance(t.get("props"), Mapping) else {}})
            for m in rec.get("methods") or ():
                if not (isinstance(m, Mapping) and _s(m.get("id")) and _s(m.get("name"))
                        and m.get("kind") in METHOD_KINDS):
                    dropped += 1
                    continue
                ff.methods.append({"id": m["id"], "name": m["name"], "owner": _s(m.get("owner")),
                                   "kind": m["kind"], "line": _i(m.get("line")), "end_line": _i(m.get("end_line")),
                                   "static": bool(m.get("static")), "visibility": _s(m.get("visibility")),
                                   "return_type": _s(m.get("return_type")),
                                   "return_chain": m.get("return_chain") if isinstance(m.get("return_chain"), Mapping) else None,
                                   "return_noargs": m.get("return_noargs") if isinstance(m.get("return_noargs"), Mapping) else None,
                                   "attributes": _attrs(m.get("attributes"))})
            for c in rec.get("calls") or ():
                if not (isinstance(c, Mapping) and _s(c.get("name"))):
                    dropped += 1
                    continue
                ff.calls.append({"caller": _s(c.get("caller")), "name": c["name"], "line": _i(c.get("line")),
                                 "receiver": _s(c.get("receiver")),
                                 "receiver_kind": _s(c.get("receiver_kind")) or "expression",
                                 "receiver_type": _s(c.get("receiver_type")), "target": _s(c.get("target")),
                                 "external": _s(c.get("external")),
                                 "hint": c.get("hint") if c.get("hint") in CALL_HINTS else None,
                                 # accuracy overhaul: where a `dynamic` call's function value comes from
                                 "dynamic_kind": c.get("dynamic_kind") if c.get("dynamic_kind") in DYNAMIC_KINDS else None,
                                 # fork patch 0045: argument texts / generic type arguments of framework-relevant
                                 # calls (route templates, DI registrations), for framework adapters only
                                 "args": [str(a)[:200] for a in (c.get("args") or [])][:8],
                                 # Phase 7: the URL text of each argument of an HTTP client call, when the helper
                                 # could read it (`{?}` for a piece that is not a constant); None otherwise
                                 "arg_values": [a if isinstance(a, str) else None for a in (c.get("arg_values") or [])][:8],
                                 # Phase 7 (PHP): the class a call chain starts on and the calls before this one
                                 # (`Http::withToken($t)->get($url)`: root Http, chain ["withToken"])
                                 "chain_root": _s(c.get("chain_root")),
                                 "chain": [str(a)[:80] for a in (c.get("chain") or []) if isinstance(a, str)][:8],
                                 # accuracy overhaul (PHP): where any call chain starts (`static:<class>`) and the calls up to this one
                                 "chain_start": _s(c.get("chain_start")),
                                 "chain_links": [str(a)[:80] for a in (c.get("chain_links") or []) if isinstance(a, str)][:16],
                                 # 2026-12-02 (C#, Flurl): the URL a call's receiver chain builds
                                 "receiver_url": c.get("receiver_url") if isinstance(c.get("receiver_url"), str) else None,
                                 "type_args": [str(a)[:200] for a in (c.get("type_args") or [])][:4],
                                 # fork patch 0048: enclosing framework scopes of the call site (e.g. a route group's
                                 # "prefix:/admin", "middleware:auth"), outermost first; for framework adapters only
                                 "context": [str(a)[:200] for a in (c.get("context") or [])][:8],
                                 "candidates": [x for x in (c.get("candidates") or []) if _s(x)][:16]})
            for r in rec.get("references") or ():
                if isinstance(r, Mapping) and _s(r.get("id")):
                    ff.references.append({"id": r["id"], "line": _i(r.get("line"))})
            for k in rec.get("base_addresses") or ():
                if isinstance(k, Mapping) and _s(k.get("target")):
                    ff.base_addresses.append({"owner": _s(k.get("owner")), "target": k["target"],
                                              "value": k.get("value") if isinstance(k.get("value"), str) else None,
                                              "typed_client": _s(k.get("typed_client")), "line": _i(k.get("line"))})
            for k in rec.get("base_uris") or ():
                if isinstance(k, Mapping) and _s(k.get("target")):
                    ff.base_uris.append({"owner": _s(k.get("owner")), "caller": _s(k.get("caller")),
                                         "class": _s(k.get("class")), "target": k["target"],
                                         "value": k.get("value") if isinstance(k.get("value"), str) else None,
                                         "line": _i(k.get("line"))})
            for k in rec.get("string_consts") or ():
                if isinstance(k, Mapping) and _s(k.get("name")):
                    ff.string_consts.append({"name": k["name"], "text": k.get("text") if isinstance(k.get("text"), str) else None})
            files[rel] = ff
        analysis = facts.get("analysis") if isinstance(facts.get("analysis"), Mapping) else {}
        model = cls(language=language, files=files,
                    mode=str(analysis.get("mode") or "syntax"),
                    helper=dict(facts.get("helper") or {}) if isinstance(facts.get("helper"), Mapping) else {},
                    analysis=dict(analysis), dropped_rows=dropped)
        model._index()
        return model

    def _index(self) -> None:
        for rel in sorted(self.files):
            ff = self.files[rel]
            self.inactive_names.update(ff.inactive_names)
            for t in ff.types:
                self.type_files.setdefault(t["id"], [])
                if rel not in self.type_files[t["id"]]:
                    self.type_files[t["id"]].append(rel)
                self.type_kind.setdefault(t["id"], t["kind"])
                if t.get("props"):
                    self.prop_types.setdefault(t["id"], {}).update(t["props"])
                self.type_names.add(str(t.get("name") or t["id"]).replace("\\", ".").replace("::", ".").rsplit(".", 1)[-1])
                bases =self.type_bases.setdefault(t["id"], [])
                for b in t["bases"]:
                    if b["id"] and b["status"] == "RESOLVED" and (b["id"], b["relation"]) not in bases:
                        bases.append((b["id"], b["relation"]))
                    elif b["status"] != "RESOLVED":
                        self.external_bases.setdefault(t["id"], []).append(b["id"] or b["name"])
            for m in ff.methods:
                self.method_names.add(m["name"])
                self.method_file.setdefault(m["id"], rel)
                self.method_owner.setdefault(m["id"], m["owner"])
                if m.get("return_type"):
                    self.method_return.setdefault(m["id"], m["return_type"])
                na = m.get("return_noargs")
                if na and _s(na.get("start")) and isinstance(na.get("links"), list):
                    self.return_noargs.setdefault(m["id"], (na["start"], tuple(str(x) for x in na["links"][:16])))
                rc = m.get("return_chain")
                if rc and _s(rc.get("start")) and isinstance(rc.get("links"), list):
                    self.return_chain.setdefault(m["id"], (rc["start"], tuple(str(x) for x in rc["links"][:16])))
                if m["owner"]:
                    by_name = self.methods_by_owner.setdefault(m["owner"], {})
                    ids = by_name.setdefault(m["name"], [])
                    if m["id"] not in ids:
                        ids.append(m["id"])
                elif m["kind"] == "function":
                    self.functions.setdefault(m["id"], m["id"])

    # ------------------------------------------------------------------ resolution
    def lineage(self, owner: str, *, include_self: bool = True) -> List[str]:
        """owner and its declared repository bases, breadth-first in declaration order."""
        out: List[str] = []
        queue = [owner] if include_self else [b for b, _r in self.type_bases.get(owner, [])]
        seen = set()
        while queue:
            t = queue.pop(0)
            if t in seen:
                continue
            seen.add(t)
            out.append(t)
            queue.extend(b for b, _r in self.type_bases.get(t, []))
        return out

    def _lookup(self, owner: str, name: str, *, include_self: bool = True) -> Tuple[List[str], bool]:
        """(candidate method ids at the first lineage level that declares `name`, inherited?).

        Fork patch 0125: a type that can hold the method's BODY (class, trait, struct, record, enum) is
        asked before any interface of the lineage. The lineage is breadth-first, so an interface the
        class lists directly used to answer before the trait it uses or a base class further up, and a
        call on a concrete class was bound to the interface's declaration instead of the implementation
        (Monolog: `$handler->setFormatter(..)` -> FormattableHandlerInterface, defined in
        FormattableHandlerTrait). An interface answers only when nothing in the lineage defines the
        method: the receiver is itself an interface, or the class is abstract."""
        lineage = list(enumerate(self.lineage(owner, include_self=include_self)))
        for want_interface in (False, True):
            for depth, t in lineage:
                if (self.type_kind.get(t) == "interface") != want_interface:
                    continue
                ids = self.methods_by_owner.get(t, {}).get(name)
                if ids:
                    return list(ids), (depth > 0 or not include_self)
        return [], False

    def _name_undeclared(self, call: Mapping[str, Any]) -> bool:
        name = str(call["name"])
        if name in CONSTRUCTOR_NAMES or any(m in self.method_names for m in MAGIC_CALL_NAMES):
            return False
        if call["receiver_kind"] == "new":
            simple = name.split("<", 1)[0].replace("\\", ".").replace("::", ".").rsplit(".", 1)[-1]
            return simple not in self.type_names and simple not in self.inactive_names
        # an unqualified `Foo(x)` may be a local function or a delegate variable, which the facts do not declare
        return bool(call.get("receiver")) and name not in self.method_names and name not in self.inactive_names

    def _test_framework_call(self, call: Mapping[str, Any], caller_owner: Optional[str]) -> bool:
        name = str(call["name"])
        if call["receiver_kind"] in ("new", "function") or name in CONSTRUCTOR_NAMES or not caller_owner:
            return False
        framework, libraries = _test_pack_names(self.language), _test_library_names(self.language)   # loaded first: a broken pack is reported
        if name in self.method_names or (name not in framework and not any(name in n for n in libraries.values())):
            return False
        if not any(self.external_bases.get(t) for t in self.lineage(caller_owner)):
            return False
        from analyzer.dependency_gate import declares
        # the pack speaks only for a repository that uses PHPUnit (directly, through Pest, or through a bridge / testbench); a test
        # library's names (Mockery's `shouldReceive()->once()->andReturn()`) only for one that declares the library
        if name in framework and declares("composer", _TEST_PACK_REQUIRES.get(self.language, ())):
            return True
        return any(name in names and declares("composer", (pkg,)) for pkg, names in libraries.items())

    def _function_names(self) -> Set[str]:
        """Simple names of the functions (not methods) the repository declares."""
        cached = self.__dict__.get("_fn_names")
        if cached is None:
            cached = {fid.replace("::", ".").replace("\\", ".").rsplit(".", 1)[-1] for fid in self.functions}
            self.__dict__["_fn_names"] = cached
        return cached

    def _chain_type(self, call: Mapping[str, Any]) -> Optional[str]:
        """The class a call chain's receiver has (accuracy overhaul, PHP): the chain starts on a class (`Foo::make()`), a typed value
        (`$this`, a typed variable / property, `new Foo`) or a repository function (`user()`), and each link is a method whose declared
        return type (PHP 8 states them) gives the next class. None as soon as a link is not one repository method with a declared class
        (`static` keeps the class). The result may be a class outside the repository: the call on it is that library's."""
        cur = self._start_class(call.get("chain_start") or "")
        if cur is None:
            return None
        walked = self._walk_links(cur, list(call.get("chain_links") or ()))
        return walked[0] if walked is not None and not walked[1] else None

    def _start_class(self, start: str) -> Optional[str]:
        """The class a chain start names: `static:` / `type:` directly, `func:` a repository function's return class, `prop:` the typed
        property's class (the nearest declaration in the lineage: a repository base or trait may declare it; `prop:C->a->b` goes through
        the class of `a`), `container:` the class the framework's container is asked for (`app()->make(X::class)`, `app(X::class)`)."""
        if start.startswith("static:") or start.startswith("type:"):
            return start.split(":", 1)[1] or None
        if start.startswith("container:"):
            fns, _sep, cls = start[10:].partition("=")
            if not cls or any(f in self.functions for f in fns.split("|")) or not self._laravel_on():
                return None
            return cls
        if start.startswith("func:"):
            cands = start[5:].split("|")
            for cand in cands:
                if cand in self.functions:
                    fid = self.functions[cand]
                    rt = self._return_of(fid)
                    if rt is None and "#0" in cands and fid in self.return_noargs:
                        # called without arguments: the helper's `if (is_null($key)) return $service;` branch
                        nstart, nlinks = self.return_noargs[fid]
                        ncur = self._start_class(nstart) if not nstart.startswith("func:") else None
                        walked = self._walk_links(ncur, list(nlinks)) if ncur else None
                        rt = walked[0] if walked is not None and not walked[1] else None
                    return None if rt == "static" else rt
            return None                # a function the repository does not declare (a framework helper)
        if start.startswith("prop:"):
            owner, *path = start[5:].split("->")
            cur: Optional[str] = owner
            for prop in path:
                if cur is None or cur not in self.type_kind:
                    return None
                cur = next((self.prop_types[t][prop] for t in self.lineage(cur) if prop in self.prop_types.get(t, {})), None)
            return cur if path else None
        return None

    def _return_of(self, mid: str) -> Optional[str]:
        """A method's return class: the declared one, else (accuracy overhaul, PHP) the class its one `return <chain>` reaches (`return
        $this->actingAs($u)` of a test helper: the test case itself, "static"). None when neither tells."""
        rt = self.method_return.get(mid)
        if rt is not None or mid not in self.return_chain:
            return rt
        cache = self.__dict__.setdefault("_inferred_return", {})
        if mid in cache:
            return cache[mid]
        cache[mid] = None                                    # a chain that returns through itself stays unknown
        start, links = self.return_chain[mid]
        cur = self._start_class(start)
        walked = self._walk_links(cur, list(links)) if cur else None
        res = walked[0] if walked is not None and not walked[1] else None
        owner = self.method_owner.get(mid)
        if res is not None and owner and res == owner and start == f"type:{owner}":
            res = "static"                                   # `$this` through calls that return `$this`
        cache[mid] = res
        return res

    def _self_returning(self, cls: str, name: str) -> bool:
        """`name` is a framework method that returns the object itself (Laravel's TestCase `actingAs`, `withHeaders`: `@return $this`), and
        `cls`'s lineage ends in that framework class and declares no method of the name."""
        for fam in _laravel_pack().get("families", ()):
            if name in fam["self_names"] and fam["roots"]:
                roots = {str(b).lstrip("\\") for t in self.lineage(cls) for b in self.external_bases.get(t, ())}
                if roots & fam["roots"]:
                    return self._laravel_on()
        return False

    def _walk_links(self, cur: Optional[str], links: List[str]) -> Optional[Tuple[str, List[str]]]:
        """Follow the links through repository methods with a declared (or inferred) return class: (the class reached, the links left once
        the chain leaves the repository); None when a link is not one repository method with a known class. A framework method that returns
        the object itself keeps the class."""
        for i, link in enumerate(links):
            if cur is None or cur == "static":
                return None
            if cur not in self.type_kind:
                if link in _laravel_pack().get("self_api", {}).get(cur.lstrip("\\"), ()) and self._self_api_on(cur):
                    continue           # `MailMessage::line`: `@return $this`
                return cur, links[i:]
            ids, _inherited = self._lookup(cur, link, include_self=True)
            if not ids and self._self_returning(cur, link):
                continue
            if len(ids) != 1:
                return None
            rt = self._return_of(ids[0])
            if rt is None:
                return None
            if rt != "static":
                cur = rt
        return None if cur in (None, "static") else (cur, [])

    def _eloquent_tail(self, call: Mapping[str, Any]) -> bool:
        """A typed chain that leaves the repository on an Eloquent relation / builder / collection (`$book->pages()` declared `: HasMany`) and
        then goes only through names those objects answer (`->orderBy(..)->first()`): the calls after it stay inside the framework."""
        start = call.get("chain_start") or ""
        links = list(call.get("chain_links") or ())
        if not links:
            return False
        cur = self._start_class(start)
        if cur is None or cur not in self.type_kind:
            return False           # the chain has to start in the repository (a framework start is the families' / facades' job)
        walked = self._walk_links(cur, links)
        if walked is None or not walked[1]:
            return False
        ext, rest = walked
        if not ext.lstrip("\\").startswith(_ELOQUENT_PREFIXES):
            return False
        names = _laravel_pack().get("model_chain", frozenset())
        return all(x in names for x in [*rest, str(call["name"])]) and self._laravel_on()

    def _factory_chain(self, call: Mapping[str, Any]) -> bool:
        """`Page::factory()->count(3)->create()`: a model whose lineage uses the framework's HasFactory, then names the framework's Factory
        answers that no factory class of the repository declares (a repository factory's own state methods break the chain)."""
        start = call.get("chain_start") or ""
        links = list(call.get("chain_links") or ())
        if not start.startswith("static:") or not links or links[0] != "factory":
            return False
        cls = start[7:]
        if cls not in self.type_kind or self._lookup(cls, "factory", include_self=True)[0]:
            return False
        roots = {str(b).lstrip("\\") for t in self.lineage(cls) for b in self.external_bases.get(t, ())}
        if _HAS_FACTORY not in roots:
            return False
        names = _laravel_pack().get("factory", frozenset())
        rest = [*links[1:], str(call["name"])]
        if not all(x in names for x in rest):
            return False
        repo_factories = self.__dict__.get("_repo_factories")
        if repo_factories is None:
            repo_factories = [t for t in self.type_kind
                              if _FACTORY_ROOT in {str(b).lstrip("\\") for u in self.lineage(t) for b in self.external_bases.get(u, ())}]
            self.__dict__["_repo_factories"] = repo_factories
        if any(self._lookup(f, x, include_self=True)[0] for f in repo_factories for x in rest):
            return False
        return self._laravel_on()

    def _family_chain(self, call: Mapping[str, Any]) -> bool:
        """A chain that starts on a Laravel framework object (a typed Blueprint / Request, a helper `redirect()` / `session()`, a facade) and
        goes only through names that object family answers (the schema builder and its fluent columns; the request, session, redirect,
        response and view objects; the auth manager and guards; the application). A `terminal` name (`->user()`, `app()->make(..)`: they
        return the application's own classes, or anything) is the framework's call only as the chain's last."""
        start = call.get("chain_start") or ""
        links = list(call.get("chain_links") or ())
        name = str(call["name"])
        pack = _laravel_pack()
        for fam in pack.get("families", ()):
            if start.startswith("type:") and start[5:] in self.type_kind:
                if fam["roots"] and self._rooted_family_chain(fam, start[5:], links, name):
                    return self._laravel_on()
                continue
            if start.startswith("type:"):
                ok = start[5:] in fam["types"] and start[5:] not in self.type_kind
            elif start.startswith("static:"):
                ok = self._facade(start[7:]) in fam["facades"]
            elif start.startswith("func:"):
                cands = start[5:].split("|")
                ok = not any(c in self.functions for c in cands) and any(c.rsplit("\\", 1)[-1] in fam["functions"] for c in cands)
            else:
                ok = False
            if ok and (name in fam["names"] or name in fam["terminal"]) and all(x in fam["names"] for x in links):
                return self._laravel_on()
        return False

    def _facade(self, cls: str) -> Optional[str]:
        """A static call's class as a framework facade: its own name, or the class a global alias names (`use DB;`, an unimported `DB::`:
        Facade::defaultAliases()). None for a class of the repository."""
        if cls in self.type_kind:
            return None
        if "\\" not in cls:
            return _laravel_pack().get("aliases", {}).get(cls, cls)
        return cls

    def _rooted_family_chain(self, fam: Mapping[str, Any], cls: str, links: List[str], name: str) -> bool:
        """A chain that starts on a repository class whose lineage ends in a framework root of the family (a test class of the framework's
        TestCase): the links the repository declares (with a declared return type) are followed; from the first link the repository does not
        declare, every call is a name of the family (`get`, `actingAs`, the response's `assert*`), and the repository's lineage declares none."""
        cur: Optional[str] = cls
        i = 0
        while i < len(links) and cur is not None and cur != "static" and cur in self.type_kind:
            ids, _inh = self._lookup(cur, links[i], include_self=True)
            if not ids:
                break
            rt = self._return_of(ids[0]) if len(ids) == 1 else None
            if rt is None:
                return False
            if rt != "static":
                cur = rt
            i += 1
        rest = [*links[i:], name]
        if cur is None or cur == "static" or not all(x in fam["names"] for x in rest):
            return False
        if cur in self.type_kind:
            roots = {str(b).lstrip("\\") for t in self.lineage(cur) for b in self.external_bases.get(t, ())}
            return bool(roots & fam["roots"]) and not any(self._lookup(cur, x, include_self=True)[0] for x in rest)
        return cur in fam["types"]

    def _self_api_on(self, cls: str) -> bool:
        """The fluent framework API applies: a Laravel repository, or (for Carbon's own classes) one that declares nesbot/carbon."""
        if self._laravel_on():
            return True
        if cls.lstrip("\\").startswith("Carbon\\") and self.language == "php":
            from analyzer.dependency_gate import declares
            return declares("composer", ("nesbot/carbon",))
        return False

    def _laravel_on(self) -> bool:
        if self.language != "php" or not _laravel_pack():
            return False
        from analyzer.dependency_gate import declares
        return declares("composer", _LARAVEL_REQUIRES)

    def _laravel_inherited(self, owner: str, name: str) -> bool:
        """`name` is answered by a Laravel class (or trait) the owner's lineage extends / uses, and no class of the lineage declares it."""
        pack = _laravel_pack()
        for t in self.lineage(owner):
            for b in self.external_bases.get(t, ()):
                if name in pack["classes"].get(str(b).lstrip("\\"), ()):
                    return self._laravel_on()
        return False

    def _laravel_chain(self, call: Mapping[str, Any]) -> bool:
        """A call chain that starts on a static call of an Eloquent model (or the DB / Schema facade) and goes through names the framework's
        builder / collection / relation objects answer, and none of which the model's lineage declares."""
        start = call.get("chain_start") or ""
        links = list(call.get("chain_links") or ())
        name = str(call["name"])
        if not start.startswith("static:") or not links:
            return False
        cls = start[7:]
        pack = _laravel_pack()
        if cls in self.type_kind:
            roots = {str(b).lstrip("\\") for t in self.lineage(cls) for b in self.external_bases.get(t, ())}
            if _MODEL_ROOT not in roots:
                return False
            names = pack["model_chain"]
            if any(self._lookup(cls, x, include_self=True)[0] for x in [*links, name]):
                return False
        elif self._facade(cls) in pack["facades"]:
            names = pack["facades"][self._facade(cls)]
        else:
            return False

        def known(n: str) -> bool:
            return n in names or any(n.startswith(p) and len(n) > len(p) for p in pack["prefixes"])

        return all(known(x) for x in links) and known(name) and self._laravel_on()

    def resolve(self, call: Mapping[str, Any], caller_owner: Optional[str]) -> Dict[str, Any]:
        lang = self.language
        if call["target"]:
            if call["target"] in self.method_file:
                return {"status": "RESOLVED_INTERNAL", "callee": call["target"], "reason": f"{lang}_semantic_target",
                        "confidence": 0.95}
            # fork patch 0051: `target` always names a repository declaration (external ones are `external`);
            # one the facts do not declare as a method is not an external call
            return {"status": "UNRESOLVED", "reason": f"{lang}_target_without_declaration", "confidence": 0.3}
        cands = [c for c in call["candidates"] if c in self.method_file]
        if len(cands) > 1:
            reason = f"{lang}_platform_variant_definitions" if call.get("hint") == "platform_variants" else f"{lang}_semantic_ambiguous"
            return {"status": "AMBIGUOUS", "candidates": sorted(cands), "reason": reason, "confidence": 0.3}
        if call["external"]:
            return {"status": "EXTERNAL", "external": call["external"], "reason": f"{lang}_external_symbol",
                    "confidence": 0.85}
        kind, name = call["receiver_kind"], call["name"]
        if call.get("hint") == "local_function" and call["caller"] in self.method_file:
            # accuracy overhaul: the compiler bound the call to a local function declared inside the caller. It has no member
            # symbol of its own; the call is to that function within the caller's own body (its identity is the caller's).
            cfile = self.method_file[call["caller"]]
            return {"status": "RESOLVED_INTERNAL", "callee": None, "callee_file": cfile,
                    "callee_symbol": f"{cfile}#{call['caller']}.{name}", "reason": f"{lang}_local_function_call",
                    "confidence": 0.85}
        owner: Optional[str] = None
        include_self = True
        if kind in ("this", "self", "static"):
            owner = caller_owner
        elif kind == "parent":
            owner, include_self = caller_owner, False
        elif kind in ("class", "typed", "new") and call["receiver_type"]:
            owner = call["receiver_type"]
            if owner not in self.type_kind:
                return {"status": "EXTERNAL", "external": f"{owner}::{name}", "reason": f"{lang}_{kind}_external_type",
                        "confidence": 0.7}
        elif kind == "function":
            if call.get("hint") == "dynamic":
                # accuracy overhaul (2026-12-11): `completion()` / `handler(1)` / `cb(x)` with that name a parameter of the
                # enclosing function or closure -- whatever the caller passed runs (DYNAMIC), not "not in the repository"
                return {"status": "DYNAMIC", "reason": f"{lang}_dynamic_call", "confidence": 0.8,
                        "dynamic_kind": call.get("dynamic_kind") or "value"}
            for fid in [call["receiver_type"], *call["candidates"]] if call["receiver_type"] else call["candidates"]:
                if fid in self.functions:
                    if call.get("hint") == "platform_variant":
                        # accuracy overhaul (C / C++): the platform definition nearest the caller; which one a build
                        # compiles is a build choice, so the edge is an assumption (lower confidence)
                        return {"status": "RESOLVED_INTERNAL", "callee": self.functions[fid],
                                "reason": f"{lang}_platform_variant_function_call", "confidence": 0.75}
                    return {"status": "RESOLVED_INTERNAL", "callee": self.functions[fid],
                            "reason": f"{lang}_function_call", "confidence": 0.85}
            if call.get("hint") in ("repository_macro", "repository_macro_calls"):
                # a function-like `#define` of the repository: its expansion is repository code, but there is no
                # function to point an edge at. Owner decision 2026-12-12: its own status (MACRO), counted against
                # coverage and left out of the resolution rate; `macro_kind` says whether the body calls functions
                hides = call.get("hint") == "repository_macro_calls"
                return {"status": "MACRO", "reason": f"{lang}_repository_macro_call", "confidence": 0.9,
                        "macro_kind": "hides_calls" if hides else "plain"}
            simple = str(name).rsplit("\\", 1)[-1]
            if (lang == "php" and call.get("hint") != "dynamic" and simple and simple not in self._function_names()
                    and simple not in self.inactive_names):
                # accuracy overhaul: a bare function no file of the repository declares (`trans`, `env`, `redirect`, `view`: Laravel's helpers;
                # PHP's own and extension functions) can only be a library's or the runtime's. Not for a dynamic call.
                return {"status": "EXTERNAL", "external": str(name), "reason": f"{lang}_function_not_declared_in_repository",
                        "confidence": 0.6}
            return {"status": "UNRESOLVED", "reason": f"{lang}_function_not_in_repository", "confidence": 0.2}
        if owner is None and lang == "php" and call.get("chain_start") and call.get("hint") != "dynamic":
            # accuracy overhaul (PHP): the receiver is the result of a chain of calls; follow the declared return types to its class
            chain_t = self._chain_type(call)
            if chain_t:
                if chain_t not in self.type_kind:
                    return {"status": "EXTERNAL", "external": f"{chain_t}::{name}", "reason": f"{lang}_chain_external_type",
                            "confidence": 0.65}
                owner, kind = chain_t, "chain"
        if owner is None:
            if call.get("hint") != "dynamic" and call.get("chain_start") and self._family_chain(call):
                return {"status": "EXTERNAL", "external": f"{_start_label(call)}.{name}", "reason": f"{lang}_framework_family_call",
                        "confidence": 0.6}
            if call.get("hint") != "dynamic" and call.get("chain_start") and self._laravel_chain(call):
                # accuracy overhaul L2: the chain starts on an Eloquent model's static call (or the DB facade) and every call of it is a
                # name the framework's builder / collection / relation objects answer: the call stays inside the framework
                return {"status": "EXTERNAL", "external": f"{_start_label(call)}.{name}", "reason": f"{lang}_framework_chain_call",
                        "confidence": 0.6}
            if call.get("hint") != "dynamic" and call.get("chain_start") and (self._factory_chain(call) or self._eloquent_tail(call)):
                # accuracy overhaul L2: a model factory chain, or a typed chain that left the repository on an Eloquent relation / builder
                # and goes on through names those objects answer
                return {"status": "EXTERNAL", "external": f"{_start_label(call)}.{name}", "reason": f"{lang}_framework_chain_call",
                        "confidence": 0.6}
            if call.get("hint") != "dynamic" and self._test_framework_call(call, caller_owner):
                # accuracy overhaul L2: a test class (it has a base outside the repository) calling a name its test
                # framework's API declares and no class of the repository does. A `__call` somewhere in the repository
                # (which switches the undeclared-name rule off) cannot be what answers `expects` / `willReturn`.
                return {"status": "EXTERNAL", "external": f"{call.get('receiver') or ''}.{name}".lstrip("."),
                        "reason": f"{lang}_test_framework_api_call", "confidence": 0.6}
            if call.get("hint") != "dynamic" and self._name_undeclared(call):
                # fork patch 0110 (CALLGRAPH-02): the receiver's type is unknown (a missing package, an expression the
                # facts cannot type), but no class of the repository declares a method of this name (or, for `new X`,
                # a type X) and no class can answer arbitrary names (`__call`): the call can only reach code outside it.
                return {"status": "EXTERNAL", "external": f"{call.get('receiver') or ''}.{name}".lstrip("."),
                        "reason": f"{lang}_name_not_declared_in_repository", "confidence": 0.6}
            if call.get("hint") == "missing_dependency":
                return {"status": "UNRESOLVED", "reason": f"{lang}_missing_dependency", "confidence": 0.1}
            if call.get("hint") == "dynamic":
                # accuracy overhaul (owner decision 2026-12-10): a call through a function value or a computed name is
                # decided at run time -- DYNAMIC, not an analysis gap
                return {"status": "DYNAMIC", "reason": f"{lang}_dynamic_call", "confidence": 0.8,
                        "dynamic_kind": call.get("dynamic_kind") or "value"}
            return {"status": "UNRESOLVED", "reason": f"{lang}_unknown_receiver_{kind}", "confidence": 0.1}
        ids, inherited = self._lookup(owner, name, include_self=include_self)
        if not ids and lang == "csharp" and name in CONSTRUCTOR_NAMES and owner in self.type_kind and kind == "new":
            # accuracy overhaul: `new T(..)` where the Roslyn helper bound the call to T's implicit default constructor (it flags
            # only a repository type; C# constructors are not inherited, so a base class outside the repository does not matter).
            # The constructor has no declaration; the call is to the type's own, one declaring file.
            tfiles = self.type_files.get(owner) or []
            if len(tfiles) == 1:
                return {"status": "RESOLVED_INTERNAL", "callee": None, "callee_file": tfiles[0],
                        "callee_symbol": f"{tfiles[0]}#{owner}.<init>", "reason": f"{lang}_implicit_constructor_call",
                        "confidence": 0.85}
        if len(ids) == 1:
            reason = {"this": "self_method_call", "self": "self_method_call", "static": "late_static_call",
                      "parent": "parent_method_call", "class": "class_qualified_call", "typed": "typed_receiver_call",
                      "new": "constructed_receiver_call", "chain": "typed_chain_call"}.get(kind, f"{kind}_call")
            if inherited and kind != "parent":
                reason = "inherited_" + reason
            conf = 0.85 if kind in ("this", "self", "static", "parent", "class") else 0.7
            return {"status": "RESOLVED_INTERNAL", "callee": ids[0], "reason": f"{lang}_{reason}", "confidence": conf}
        if len(ids) > 1:
            return {"status": "AMBIGUOUS", "candidates": sorted(ids), "reason": f"{lang}_overloaded_or_duplicate_method",
                    "confidence": 0.3}
        lineage_external = any(self.external_bases.get(t) for t in self.lineage(owner))
        if name in CONSTRUCTOR_NAMES and owner in self.type_kind and not lineage_external:
            # fork patch 0049: a repository class (and its repository bases) declares no constructor: the
            # language's implicit default constructor runs; there is no declaration to point to
            return {"status": "UNRESOLVED", "reason": f"{lang}_implicit_constructor", "confidence": 0.0}
        if not lineage_external and name not in CONSTRUCTOR_NAMES:
            # accuracy overhaul L4: the receiver's type is known and none of its repository lineage declares the method, but
            # one declares `__call` (`__callStatic` for a class-qualified call): PHP runs that magic method. The call
            # reaches it; the name is its argument.
            mids, _inh = self._lookup(owner, "__callStatic" if kind in ("class", "static") else "__call",
                                      include_self=include_self)
            if len(mids) == 1 and mids[0] in self.method_file:
                return {"status": "RESOLVED_INTERNAL", "callee": mids[0], "reason": f"{lang}_magic_call_dispatch",
                        "confidence": 0.6}
        if lineage_external:
            if lang == "php" and name in CONSTRUCTOR_NAMES:
                # accuracy overhaul: no class of the lineage declares a constructor, so the one that runs is the external base's own
                return {"status": "EXTERNAL", "external": f"{owner}::{name}", "reason": f"{lang}_inherited_constructor_of_external_base",
                        "confidence": 0.6}
            if lang == "php" and self._laravel_inherited(owner, name):
                # accuracy overhaul L2: a name a Laravel class of the lineage answers (a controller's `validate`, a model's `save`)
                return {"status": "EXTERNAL", "external": f"{owner}::{name}", "reason": f"{lang}_framework_inherited_call",
                        "confidence": 0.6}
            if name not in self.method_names and not any(
                magic in self.methods_by_owner.get(t, {}) for t in self.lineage(owner) for magic in MAGIC_CALL_NAMES
            ):
                # fork patch 0103 (CALLGRAPH-01): no class of the repository declares a method of this name and none of the
                # lineage can answer arbitrary names (`__call`), so the method can only be declared on the external base
                # (a PHPUnit `$this->assertSame(..)`): EXTERNAL, not "unresolved".
                return {"status": "EXTERNAL", "external": f"{owner}::{name}", "reason": f"{lang}_method_of_external_base",
                        "confidence": 0.6}
            # declared on a base outside the repository (framework / library) or magic: not provable here
            return {"status": "UNRESOLVED", "reason": f"{lang}_method_not_declared_possibly_inherited_from_external_base",
                    "confidence": 0.15}
        return {"status": "UNRESOLVED", "reason": f"{lang}_method_not_found_on_{kind}_receiver", "confidence": 0.15}
