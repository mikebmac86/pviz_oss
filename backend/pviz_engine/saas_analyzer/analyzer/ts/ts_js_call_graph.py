# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ts/ts_js_call_graph.py
"""
TypeScript/JavaScript function-level call resolver (PVIZ-005 PASS-9 /
PVIZ-039).

Consumes the caller-identified call evidence from `extract_calls.py`
(`calls`/`decls`/`classes` per file) together with each file's resolved
imports (`ResolvedImport.bindings`, carrying local-alias/original-name/kind
per ESM binding) to classify every call site at function/method
granularity.

TS/JS has no package system: the only resolution scopes are "same file"
(lexically scoped, see below) and explicit imports, followed through
parser-backed re-export / default-export evidence. This is a structurally
smaller search space than Java/Kotlin/Go (no package-level grouping is
needed at all), but the dynamic-language false-edge risks are larger --
see module docstring sections below and RESOLUTION_AND_FALSE_EDGE_SAFETY.md.

Resolution scope (conservative, mirrors the Python/Ruby/Rust/Go/Kotlin/Java
PASS-7/8/9 resolvers):
  - same-file named function calls, including recursion, resolved to the
    innermost lexically visible declaration (PVIZ-049, see "Lexical scope")
  - `this.method(...)` -- own class first, then the proven superclass chain
    (PVIZ-048, PASS-34; see "Inheritance and static/instance identity")
  - `super.method(...)` -- the proven superclass chain (PVIZ-048)
  - same-file `ClassName.staticMethod(...)` -- static members only, own class
    then inherited statics (PVIZ-064, PASS-34)
  - imported named functions, including aliases (`import { f as g }`)
  - namespace-qualified calls (`import * as ns from './m'; ns.f()`)
  - imported class static calls when the import unambiguously names a class
    declared in the target file (static members only, PVIZ-064)
  - default imports and re-export barrels (PVIZ-117, see "Exports")
  - `x.method(...)` where `x` is a local bound to a proven producer call
    (PVIZ-071) or a direct `new C(...)` (PVIZ-064) -- instance members only

Lexical scope (PVIZ-049, PASS-64):
  Every owner-less declaration below module scope carries the byte range
  its name is bound in, every call its byte offset, and non-callable local
  bindings (parameters, `let`/`const`/`var` values, catch / for-of
  variables) are recorded too. A bare name resolves against the INNERMOST
  scope that binds it at the call site: a function there resolves (arity
  permitting); a non-callable binding there shadows every outer function
  and import (UNRESOLVED, never an edge). A same-named function that is
  not visible at the call site is never a candidate. Class names (`C.m()`,
  `extends C`, `new C()` receivers) are looked up the same way, and a
  class declared inside a callable has the scope-qualified owner
  `outer.Local`. Nested declarations carry qualified identities
  (`file#outer.helper`).

Inheritance and static/instance identity (PVIZ-048 / PVIZ-064, PASS-34;
PVIZ-113, PASS-64):
  A class's identity is the exact `(declaring_file, owner)` pair. Its
  `extends` target is resolved ONLY through the declaring file's own
  evidence: a lexically visible same-file class (declared exactly once), an
  ESM import (named, default, or namespace-qualified `ns.Base`) whose
  export chain proves a class declared in the target file. Anything else --
  an external package, a global (`Error`, `HTMLElement`), a mixin call, a
  class declared twice in one scope -- stops inference; there is never a
  repository-wide bare-name join. Member lookup walks child -> parent ->
  ..., and the NEAREST class declaring the member name (method, field, or
  abstract/overload signature) decides: a concrete callable there
  resolves, anything else stops (shadowing / overload collisions fail
  safe). Static and instance members are separate namespaces:
  `ClassName.m()`, and `this.m()`/`super.m()` inside a static member,
  consult static members only; `this.m()`/`super.m()` in an instance
  member and a proven-instance local consult instance members only.
  Private `#names` never walk the chain. Cycles and chains deeper than
  _MAX_INHERITANCE_DEPTH stop inference. Since PASS-64 the namespaces are
  also distinct in durable identity: a static member is
  `file#Class.<static>.m` (call_graph_types.ts_js_member_name), an
  instance member `file#Class.m` -- callers, callees, producers and
  method_ownership use the same spelling.

Exports (PVIZ-117, PASS-64):
  `extract_imports.extract_export_evidence` reports each module's
  `export default <class|function|local>` and `export { a as b }`
  evidence; `export ... from` statements carry re-export bindings
  (named / namespace / star). An import binding is followed through that
  chain (bounded by _MAX_REEXPORT_DEPTH, cycle-safe) to the module-scope
  declaration that is exported. A star re-export only provides a name
  when exactly one star source proves it and no star source is external
  or unknown. Nothing is ever inferred from a file name or the local
  alias spelling.

JavaScript's dynamic nature is the dominant false-edge risk. Any call whose
receiver is an arbitrary local variable/parameter/field (an identifier that
does not match a known same-file class name or import binding), a chained/
computed/complex expression, a CommonJS `require(...)`-bound name, or a
reassignable import whose binding could not be matched is left UNRESOLVED
-- never guessed. A default export whose target is not a named module-scope
class/function (anonymous or an arbitrary expression) is never resolved.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer_store.call_graph_types import CallStatus, ResolvedCall, make_symbol_id, ts_js_member_name
from analyzer_store.producer_chaining import (
    PRODUCER_CHAIN_CONFIDENCE, PRODUCER_CHAIN_EVIDENCE_KIND, UNKNOWN_LEAF, ProvenChain, producer_leaf,
    resolve_producer_chains, type_leaf,
)

# A declaration candidate: (param_count, is_vararg, is_static, path,
# scope, required_count) -- `path` is the decl's qualified identity, `scope`
# the (start, end) byte range its name is bound in (None = module scope or a
# class member), `required_count` the parameters without default / `?` /
# rest (CR01-A).
_Decl = Tuple[int, bool, bool, str, Optional[Tuple[int, int]], int]
_Scope = Optional[Tuple[int, int]]

# PVIZ-048 (PASS-34): hard bound on superclass-chain walks (cycle safety is
# provided separately by a visited set; this only bounds pathological depth).
_MAX_INHERITANCE_DEPTH = 32
# PVIZ-117 (PASS-64): hard bound on re-export chains (cycles: visited set).
_MAX_REEXPORT_DEPTH = 16

# Lexical entry kinds.
_LEX_FUNCTION = "function"
_LEX_CLASS = "class"
_LEX_BINDING = "binding"

# Accuracy overhaul (DYNAMIC): reasons that name a call of a function VALUE chosen at run time -> its dynamic_kind.
_TS_DYNAMIC_REASONS = {
    "ts_js_parameter_value_call": "parameter",   # `next()`, `cb(err)`: a function parameter
    "ts_js_function_field_call": "field",        # `c.rand()` with `rand: () => number` a property of c's interface
}
# PVIZ-221 (PASS-83): type-namespace record kinds (extract_calls).
_TYPE_INTERFACE = "interface"
_TYPE_ALIAS = "type_alias"


# CR01-J: JavaScript / Node.js globals. A call to one of these names that no
# declaration, lexical binding or import binds in the file cannot reach
# repository code: it is EXTERNAL (never an edge, so a mislabel cannot add a
# false relationship). Curated, not inferred from naming.
_JS_GLOBAL_FUNCTIONS = frozenset({
    "setTimeout", "setInterval", "setImmediate", "clearTimeout", "clearInterval", "clearImmediate",
    "queueMicrotask", "structuredClone", "parseInt", "parseFloat", "isNaN", "isFinite",
    "encodeURIComponent", "decodeURIComponent", "encodeURI", "decodeURI", "fetch", "atob", "btoa",
    "Symbol", "BigInt", "Number", "String", "Boolean", "Array", "Object", "Date", "RegExp", "Error",
    "TypeError", "RangeError", "Promise",
})
_JS_GLOBAL_OBJECTS = frozenset({
    "Array", "Object", "JSON", "Math", "Promise", "Number", "String", "Symbol", "Reflect", "Date",
    "console", "process", "Buffer", "Intl", "BigInt", "Error", "URL", "URLSearchParams", "globalThis",
    "Atomics", "Proxy", "WeakMap", "WeakSet", "Map", "Set",
})


VALUE_REFERENCE_ARG_COUNT = -1
# Fork patch 0141: `kind` of the lexical-binding payload of an untyped `const x = <call chain>` (never a type spec:
# `_resolve_heritage_spec` answers "unresolved" for it).
_SPEC_INIT = "init"
_MAX_RETURN_STEPS = 12


def _same_return(a: Any, b: Any) -> bool:
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return all(a.get(k) == b.get(k) for k in ("kind", "name", "qualifier"))
    return a == b


def _note_return(table: Dict[Any, Any], key: Any, ret: Any) -> None:
    """Record one declaration's declared return type ("this" | spec | absent). Two declarations of one key (overload
    signatures, an accessor pair, a merged interface) must agree; otherwise the key proves nothing (None)."""
    ret = ret if ret == "this" or isinstance(ret, Mapping) else None
    if key not in table:
        table[key] = ret
    elif not _same_return(table[key], ret):
        table[key] = None


def _arg_count_matches(decl: _Decl, arg_count: int) -> bool:
    # FW-08 (pass F02): a function VALUE reference (`app.get('/x', h)`) has
    # no arity; framework adapters classify it with arg_count -1. Parsed
    # calls never carry a negative count.
    if arg_count == VALUE_REFERENCE_ARG_COUNT:
        return True
    # CR01-A: optional / defaulted / rest parameters make the accepted range
    # [required, declared] (unbounded above with a rest parameter).
    param_count, is_vararg, required = decl[0], decl[1], decl[5]
    if arg_count < required:
        return False
    return is_vararg or arg_count <= param_count


def _arity_filter(candidates: Sequence[_Decl], arg_count: int) -> List[_Decl]:
    """CR01-A: JS and TS bind a call by NAME; argument count never selects a
    different declaration at runtime (missing arguments are `undefined`,
    extra ones are ignored, TS overload signatures share ONE implementation).
    So a lone candidate is the callee whatever the arity. Only when several
    declarations of the name are in scope (accessor pairs, redeclarations)
    does arity act as a tie-breaker, and two survivors stay AMBIGUOUS.
    Several declarations with the SAME qualified path (a redeclared function,
    an accessor pair) are one symbol: the edge target is identical whichever
    declaration wins, so they count as one candidate."""
    if len({c[3] for c in candidates}) == 1:
        return [candidates[-1]]
    return [c for c in candidates if _arg_count_matches(c, arg_count)]


def _int_or_none(v: Any) -> Optional[int]:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _scope_of(rec: Mapping[str, Any]) -> _Scope:
    s, e = _int_or_none(rec.get("scope_start")), _int_or_none(rec.get("scope_end"))
    return (s, e) if s is not None and e is not None else None


class _FileIndex:
    __slots__ = (
        "decls", "classes", "import_bindings", "class_counts", "class_extends", "members",
        "lexical", "module_classes", "class_pos", "export_default", "local_exports",
        "declared_exports", "reexports", "star_reexports", "has_export_evidence",
        "class_implements", "class_order",
        "type_lexical", "interface_counts", "module_interfaces", "interface_extends",
        "interface_pos", "interface_order", "interface_members",
        "alias_targets", "module_aliases", "cjs_state", "cjs_named", "cjs_unresolvable",
        "cjs_reexport", "require_dst", "const_aliases", "const_calls", "closure_factories", "closure_returns",
        "member_fns", "fn_object", "returns", "iface_returns", "module_const_inits",
        "companions", "companion_of", "returns_via", "object_factories", "cjs_export_object", "ns_paths",
        "callback_params", "factory_members", "constructed_locals", "lib_roots", "callback_slots", "this_returning", "augments",
        "destructured", "fn_type_params", "object_consts", "state_setters", "params", "interface_fn_fields",
        "package_calls",
    )

    def __init__(self) -> None:
        # accuracy overhaul (DYNAMIC): (scope, name) of every function parameter the file never reassigns
        self.params: set = set()
        # accuracy overhaul (DYNAMIC): (interface, member) of every property typed by a function type (`rand: () => number`)
        self.interface_fn_fields: set = set()
        # accuracy overhaul (TS, 2026-12-11): module name -> package spec for `var debug = require('debug')('x')` (None: twice)
        self.package_calls: Dict[str, Optional[str]] = {}
        # (binding scope, name) -> (object name, key, declaration pos) for `const { key: name } = object`
        self.destructured: Dict[Tuple[Tuple[int, int], str], Tuple[str, str, int]] = {}
        # (binding scope, name) -> (type name, param index): a parameter of a function held by a typed constant
        self.fn_type_params: Dict[Tuple[Tuple[int, int], str], Tuple[str, int]] = {}
        # module `const X = { .. }` -> member -> value spec (extract_decorators `_literal_factory_members`)
        self.object_consts: Dict[str, Optional[Dict[str, Any]]] = {}
        # (package, interface) -> member -> the name its `typeof` names in this file ("" when two disagree)
        self.augments: Dict[Tuple[str, str], Dict[str, str]] = {}
        # (binding scope, name) -> (param index, param count, argument index, argument count, first string argument)
        self.callback_slots: Dict[Tuple[Tuple[int, int], str], Tuple[int, int, int, int, str]] = {}
        # stored functions (patch 0138 facts) whose every return is `return this`
        self.this_returning: set = set()
        # (binding scope, name) -> constructor name, for `const x = new C(..)`
        self.constructed_locals: Dict[Tuple[Tuple[int, int], str], str] = {}
        # (binding scope, name) -> (hook, qualifier): `const [x, setX] = useState(..)` (accuracy overhaul, TS)
        self.state_setters: Dict[Tuple[Tuple[int, int], str], Tuple[str, Optional[str]]] = {}
        self.lib_roots: Dict[Tuple[Tuple[int, int], str], Tuple[int, str]] = {}  # (scope, name) -> root call (pos, name)
        # (parameter scope, name) -> (pos, name) of the call the parameter's function is passed to directly
        self.callback_params: Dict[Tuple[Tuple[int, int], str], Tuple[int, str]] = {}
        # (name, owner_class_or_None) -> [_Decl, ...]
        self.decls: Dict[Tuple[str, Optional[str]], List[_Decl]] = {}
        # paths of functions declared directly in a `namespace` body (2026-12-03, review)
        self.ns_paths: set = set()
        # every named class owner declared in this file
        self.classes: set = set()
        # local binding name -> {"dst_file": Optional[str], "imported": Optional[str], "kind": str}
        self.import_bindings: Dict[str, Dict[str, Any]] = {}
        # PVIZ-048 (PASS-34): class owner -> number of named class
        # declarations in this file (>1 means the name is not an exact
        # identity and the chain must not be walked from/through it).
        self.class_counts: Dict[str, int] = {}
        # class owner -> extends spec (see extract_calls._class_extends_spec)
        self.class_extends: Dict[str, Optional[Mapping[str, Any]]] = {}
        # (class owner, is_static) -> every declared member name of that kind
        self.members: Dict[Tuple[str, bool], set] = {}
        # PVIZ-049 (PASS-64): bare name -> [(scope, kind, payload)] for
        # owner-less functions (payload _Decl), classes (payload owner) and
        # non-callable bindings (payload None); scope None = module scope.
        self.lexical: Dict[str, List[Tuple[_Scope, str, Any]]] = {}
        # bare names of module-scope classes (owner == bare name)
        self.module_classes: set = set()
        # class owner -> byte offset of its declaration (lexical lookups
        # for its `extends` clause)
        self.class_pos: Dict[str, Optional[int]] = {}
        # PVIZ-205 (PASS-75): class owner -> own `implements` specs, and
        # every class record's owner in source order.
        self.class_implements: Dict[str, List[Mapping[str, Any]]] = {}
        self.class_order: List[str] = []
        # PVIZ-221 (PASS-83): the TS type namespace beside the classes --
        # bare name -> [(scope, "interface" | "type_alias", owner)], and per
        # interface owner its declaration count, own `extends` specs,
        # position and member names; module-scope interfaces by bare name.
        self.type_lexical: Dict[str, List[Tuple[_Scope, str, str]]] = {}
        self.interface_counts: Dict[str, int] = {}
        self.module_interfaces: set = set()
        self.interface_extends: Dict[str, List[Mapping[str, Any]]] = {}
        self.interface_pos: Dict[str, Optional[int]] = {}
        self.interface_order: List[str] = []
        self.interface_members: Dict[str, List[str]] = {}
        # PVIZ-241 (PASS-92): type alias owner -> [(reference target spec |
        # None, declaration pos)] per declaration; module-scope aliases.
        self.alias_targets: Dict[str, List[Tuple[Optional[Mapping[str, Any]], Optional[int]]]] = {}
        self.module_aliases: set = set()
        # PVIZ-117 (PASS-64): own export evidence + re-export bindings.
        self.export_default: Optional[Mapping[str, Any]] = None
        self.local_exports: Dict[str, str] = {}
        self.declared_exports: set = set()
        # exported name -> (dst_file_or_None, imported_name_or_None, kind)
        self.reexports: Dict[str, Tuple[Optional[str], Optional[str], str]] = {}
        self.star_reexports: List[Optional[str]] = []
        self.has_export_evidence = False
        # CR01-H: CommonJS export evidence: None (no module-scope write),
        # "opaque" (a write that proves nothing) or "ok"; the named members
        # and the named members that name no declaration.
        self.cjs_state: Optional[str] = None
        self.cjs_named: Dict[str, str] = {}
        self.cjs_unresolvable: set = set()
        # `module.exports = require("s")`: s's repository file (None: none / external)
        self.cjs_reexport: Optional[str] = None
        # require spec -> resolved repository file (None = external / unresolved)
        self.require_dst: Dict[str, Optional[str]] = {}
        # Fork patch 0132: module-scope `const x = y` / `const x = Owner.member` -> ("y",) / ("Owner", "member");
        # None when the file declares the name twice. Filled by build_ts_js_call_graph from the declared-type facts.
        self.const_aliases: Dict[str, Optional[Tuple[str, ...]]] = {}
        # Fork patch 0136: module-scope `const x = f(..)` / `const x = ns.f(..)` -> the callee path (None when the
        # name is declared twice), and the module-scope functions of this file that return a function they create.
        self.const_calls: Dict[str, Optional[Tuple[str, ...]]] = {}
        self.closure_factories: set = set()
        # Fork patch 0137: factory name -> the local function name all its returns return
        self.closure_returns: Dict[str, str] = {}
        # Fork patch 0138: module-scope `X.m = function name() {..}`: ("X", "m") -> "name" (None when `X.m` is
        # assigned two different functions), and "name" -> "X" (None when the function is stored on two objects).
        self.member_fns: Dict[Tuple[str, str], Optional[str]] = {}
        self.fn_object: Dict[str, Optional[str]] = {}
        # Fork patch 0141: declared return types. Declaration path (`f`, `C.m`, `C.<static>.m`) -> "this" | type
        # spec | None (declared twice with different types); the same per (interface owner, member); and the call
        # chain an untyped module-scope `const` is bound to (None when the name is declared twice).
        self.returns: Dict[str, Any] = {}
        self.iface_returns: Dict[Tuple[str, str], Any] = {}
        self.module_const_inits: Dict[str, Optional[Mapping[str, Any]]] = {}
        # Fork patch 0142: module constant X -> {member -> symbol path of the function its object literal stores
        # under that key (None when two are stored)}, and symbol path -> X (None when stored for two constants).
        # Fork patch 0143: method path -> ("this" | member name, ..): every return of the unannotated body returns
        # `this` or `this.member(..)` (None when two declarations of the path disagree).
        self.returns_via: Dict[str, Optional[Tuple[str, ...]]] = {}
        self.companions: Dict[str, Dict[str, Optional[str]]] = {}
        # Fork patch 0145: module function -> the names whose properties it copies onto the local object it
        # returns (None when declared twice); the object variable the file's `module.exports` is.
        self.object_factories: Dict[str, Optional[Tuple[str, ...]]] = {}
        # factory -> {member: {"fn", "pos"} | {"ref", "at"}} of the object literal it returns (None: declared twice)
        self.factory_members: Dict[str, Optional[Dict[str, Mapping[str, Any]]]] = {}
        self.cjs_export_object: Optional[str] = None
        self.companion_of: Dict[str, Optional[str]] = {}


def _build_file_index(
    *,
    calls_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    decls_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    classes_by_file: Mapping[str, Sequence[str]],
    resolved_imports_by_file: Mapping[str, Sequence[Any]],
    class_records_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    lexical_bindings_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    export_evidence_by_file: Optional[Mapping[str, Mapping[str, Any]]] = None,
) -> Dict[str, _FileIndex]:
    out: Dict[str, _FileIndex] = {}
    class_records_by_file = class_records_by_file or {}
    lexical_bindings_by_file = lexical_bindings_by_file or {}
    export_evidence_by_file = export_evidence_by_file or {}

    for file_id in calls_by_file.keys() | decls_by_file.keys():
        idx = _FileIndex()

        for decl in decls_by_file.get(file_id, ()):
            if not isinstance(decl, Mapping):
                continue
            name = str(decl.get("name") or "")
            if not name:
                continue
            owner_class = decl.get("owner_class")
            owner_class = str(owner_class) if owner_class else None
            param_count = decl.get("param_count")
            param_count = int(param_count) if isinstance(param_count, (int, float)) else 0
            is_vararg = bool(decl.get("is_vararg"))
            required = decl.get("required_param_count")
            # evidence without the CR01-A field: every declared parameter is required (pre-CR01 rule)
            required = int(required) if isinstance(required, (int, float)) else max(0, param_count - (1 if is_vararg else 0))
            is_static = bool(decl.get("is_static")) if owner_class else False
            if owner_class:
                path = ts_js_member_name(owner_class, name, is_static)
                scope: _Scope = None
            else:
                path = str(decl.get("path") or name)
                scope = _scope_of(decl)
                if decl.get("namespace_member"):
                    idx.ns_paths.add(path)

            entry: _Decl = (param_count, is_vararg, is_static, path, scope, required)
            idx.decls.setdefault((name, owner_class), []).append(entry)
            _note_return(idx.returns, path, decl.get("returns"))  # fork patch 0141
            _via = decl.get("returns_via")  # fork patch 0143
            _via = tuple(str(x) for x in _via) if isinstance(_via, (list, tuple)) and _via else None
            idx.returns_via[path] = _via if idx.returns_via.get(path, _via) == _via else None
            if owner_class is None:
                idx.lexical.setdefault(name, []).append((scope, _LEX_FUNCTION, entry))

        records = [r for r in class_records_by_file.get(file_id, ()) if isinstance(r, Mapping)]
        for cname in classes_by_file.get(file_id, ()):
            if cname:
                idx.classes.add(str(cname))
        if not records:
            # Pre-PASS-64 evidence (no class records): every listed class is
            # a module-scope class named by its owner.
            for cname in sorted(idx.classes):
                idx.module_classes.add(cname)
                idx.lexical.setdefault(cname, []).append((None, _LEX_CLASS, cname))

        for crec in records:
            cname = str(crec.get("name") or "")
            if not cname:
                continue
            tkind = crec.get("kind")
            if tkind in (_TYPE_INTERFACE, _TYPE_ALIAS):
                # PVIZ-221 (PASS-83): type namespace only (never a class).
                tbare = str(crec.get("bare_name") or cname)
                tscope = _scope_of(crec)
                idx.type_lexical.setdefault(tbare, []).append((tscope, str(tkind), cname))
                if tkind == _TYPE_INTERFACE:
                    if cname not in idx.interface_counts:
                        idx.interface_order.append(cname)
                    idx.interface_counts[cname] = idx.interface_counts.get(cname, 0) + 1
                    idx.interface_extends.setdefault(cname, []).extend(
                        x for x in (crec.get("extends") or ()) if isinstance(x, Mapping)
                    )
                    idx.interface_pos.setdefault(cname, _int_or_none(crec.get("pos")))
                    if crec.get("augments"):
                        # `declare module 'fastify' { interface FastifyInstance { login: typeof login } }`
                        aug = idx.augments.setdefault((str(crec["augments"]), str(crec.get("bare_name") or cname)), {})
                        for m in crec.get("members") or ():
                            if isinstance(m, Mapping) and m.get("name") and (
                                    m.get("typeof") or m.get("type_name") or m.get("returns_of")):
                                # "typeof:<value>" | "returns:<function>" | "type:<type name>"
                                _an = str(m["name"])
                                _tv = f"typeof:{m['typeof']}" if m.get("typeof") else (
                                    f"returns:{m['returns_of']}" if m.get("returns_of") else f"type:{m['type_name']}")
                                aug[_an] = _tv if aug.get(_an, _tv) == _tv else ""
                    members = idx.interface_members.setdefault(cname, [])
                    for m in crec.get("members") or ():
                        if isinstance(m, Mapping) and m.get("name"):
                            _note_return(idx.iface_returns, (cname, str(m["name"])), m.get("returns"))  # patch 0141
                        if isinstance(m, Mapping) and m.get("name") and str(m["name"]) not in members:
                            members.append(str(m["name"]))
                        if isinstance(m, Mapping) and m.get("name") and m.get("fn_valued"):
                            idx.interface_fn_fields.add((cname, str(m["name"])))
                    if tscope is None and tbare == cname:
                        idx.module_interfaces.add(cname)
                else:
                    tgt = crec.get("target")
                    idx.alias_targets.setdefault(cname, []).append(
                        (tgt if isinstance(tgt, Mapping) else None, _int_or_none(crec.get("pos"))),
                    )
                    if tscope is None and tbare == cname:
                        idx.module_aliases.add(cname)
                continue
            idx.classes.add(cname)
            idx.class_counts[cname] = idx.class_counts.get(cname, 0) + 1
            ext = crec.get("extends")
            idx.class_extends[cname] = ext if isinstance(ext, Mapping) else None
            idx.class_pos[cname] = _int_or_none(crec.get("pos"))
            idx.class_implements[cname] = [x for x in (crec.get("implements") or ()) if isinstance(x, Mapping)]
            idx.class_order.append(cname)
            bare = str(crec.get("bare_name") or cname)
            scope = _scope_of(crec)
            idx.lexical.setdefault(bare, []).append((scope, _LEX_CLASS, cname))
            if scope is None and bare == cname:
                idx.module_classes.add(cname)
            for m in crec.get("members") or ():
                if isinstance(m, Mapping) and m.get("name"):
                    idx.members.setdefault((cname, bool(m.get("is_static"))), set()).add(str(m["name"]))

        for b in lexical_bindings_by_file.get(file_id, ()):
            if not isinstance(b, Mapping) or not b.get("name"):
                continue
            scope = _scope_of(b)
            if scope is not None:
                # PVIZ-241 (PASS-92): payload = declared type spec (or None).
                btype = b.get("type")
                if not isinstance(btype, Mapping) and isinstance(b.get("init"), Mapping):
                    btype = {"kind": _SPEC_INIT, "init": b["init"]}  # fork patch 0141: no type, a call-chain value
                if not isinstance(btype, Mapping) and b.get("lib_type"):
                    # accuracy overhaul (TS): `x: string`, `x: T[]`, `const x = [..]` / `"..."` -- never a heritage spec
                    btype = {"kind": "lib", "name": str(b["lib_type"])}
                idx.lexical.setdefault(str(b["name"]), []).append(
                    (scope, _LEX_BINDING, btype if isinstance(btype, Mapping) else None),
                )
                if b.get("param") and not b.get("reassigned"):
                    idx.params.add((tuple(scope), str(b["name"])))
                host = b.get("callback_of")
                if isinstance(host, Mapping) and isinstance(host.get("pos"), int) and host.get("name"):
                    idx.callback_params[(tuple(scope), str(b["name"]))] = (int(host["pos"]), str(host["name"]))
                    if all(isinstance(host.get(k), int) for k in ("param", "nparams", "arg", "nargs")):
                        idx.callback_slots[(tuple(scope), str(b["name"]))] = (
                            int(host["param"]), int(host["nparams"]), int(host["arg"]), int(host["nargs"]),
                            str(host.get("first") or ""),
                        )
                lroot = b.get("lib_root")
                if isinstance(lroot, Mapping) and isinstance(lroot.get("pos"), int) and lroot.get("name"):
                    idx.lib_roots[(tuple(scope), str(b["name"]))] = (int(lroot["pos"]), str(lroot["name"]))
                hook = b.get("state_setter")
                if isinstance(hook, Mapping) and hook.get("hook"):
                    idx.state_setters[(tuple(scope), str(b["name"]))] = (str(hook["hook"]), hook.get("qualifier") or None)
                made = b.get("constructed")
                if isinstance(made, Mapping) and made.get("name"):
                    idx.constructed_locals[(tuple(scope), str(b["name"]))] = str(made["name"])
                took = b.get("destructured")
                if isinstance(took, Mapping) and took.get("from") and took.get("key") and isinstance(took.get("pos"), int):
                    idx.destructured[(tuple(scope), str(b["name"]))] = (str(took["from"]), str(took["key"]), int(took["pos"]))
                ftype = b.get("fn_type")
                if isinstance(ftype, Mapping) and ftype.get("type") and isinstance(ftype.get("param"), int):
                    idx.fn_type_params[(tuple(scope), str(b["name"]))] = (str(ftype["type"]), int(ftype["param"]))

        for ri in resolved_imports_by_file.get(file_id, ()):
            if str(getattr(ri, "kind", "") or "") == "require":
                idx.require_dst.setdefault(str(getattr(ri, "spec", "") or ""), getattr(ri, "dst_node_id", None))
            bindings = getattr(ri, "bindings", None)
            if not bindings:
                continue
            dst_file = getattr(ri, "dst_node_id", None)
            if str(getattr(ri, "kind", "") or "") == "reexport":
                for b in bindings:
                    if not isinstance(b, Mapping):
                        continue
                    kind = str(b.get("kind") or "")
                    if kind == "star":
                        idx.star_reexports.append(str(dst_file) if dst_file else None)
                        continue
                    exported = str(b.get("exported") or "")
                    if exported and kind in ("named", "namespace") and exported not in idx.reexports:
                        imported = b.get("imported")
                        idx.reexports[exported] = (
                            str(dst_file) if dst_file else None, str(imported) if imported else None, kind,
                        )
                continue
            for b in bindings:
                if not isinstance(b, Mapping):
                    continue
                local = str(b.get("local") or "")
                if not local:
                    continue
                idx.import_bindings[local] = {
                    "dst_file": dst_file,
                    "imported": b.get("imported"),
                    "kind": str(b.get("kind") or ""),
                    "spec": str(getattr(ri, "spec", "") or ""),  # the module as written: 'node:test', '../lib'
                }

        ev = export_evidence_by_file.get(file_id)
        if isinstance(ev, Mapping):
            idx.has_export_evidence = True
            dflt = ev.get("default")
            idx.export_default = dflt if isinstance(dflt, Mapping) else None
            le = ev.get("local_exports")
            if isinstance(le, Mapping):
                idx.local_exports = {str(k): str(v) for k, v in le.items() if k and v}
            idx.declared_exports = {str(x) for x in (ev.get("declared_exports") or ()) if x}
            cjs = ev.get("cjs")
            if isinstance(cjs, Mapping):
                if cjs.get("opaque") or idx.export_default is not None or idx.local_exports or idx.declared_exports:
                    idx.cjs_state = "opaque"   # CR01-H: a hybrid ESM / CommonJS module proves nothing
                else:
                    idx.cjs_state = "ok"
                    cd = cjs.get("default")
                    if isinstance(cd, Mapping) and cd.get("name"):
                        idx.export_default = {"kind": "local", "name": str(cd["name"])}
                    named = cjs.get("named")
                    if isinstance(named, Mapping):
                        idx.cjs_named = {str(k): str(v) for k, v in named.items() if k and v}
                        idx.local_exports = dict(idx.cjs_named)
                    idx.cjs_unresolvable = {str(x) for x in (cjs.get("unresolvable") or ()) if x}
                    if cjs.get("reexport"):
                        tgt = idx.require_dst.get(str(cjs["reexport"]))
                        if tgt:
                            idx.cjs_reexport = str(tgt)
                        else:
                            idx.cjs_state = "opaque"   # re-export of an external / unresolved module

        out[file_id] = idx

    _normalize_cjs_bindings(out)
    return out


def _normalize_cjs_bindings(file_index: Dict[str, "_FileIndex"]) -> None:
    """CR01-H: give each CommonJS `require` binding (extract_imports
    `cjs_module` / `cjs_named`) the meaning its TARGET's evidence proves, as
    one of the existing binding kinds, or `cjs_unknown` (never resolved):
      - external module (no repository target): `default` / `named` with no
        target file -> the existing EXTERNAL import outcomes;
      - target with CommonJS evidence "ok":
          cjs_module: `module.exports = N` -> `default` (N's declaration);
                      only named members   -> `cjs_namespace` (strict member
                                              lookup, see the receiver branch);
          cjs_named:  a proven named member -> `named`;
      - anything else (no / opaque evidence, unknown member) -> `cjs_unknown`.
    A binding that got a meaning replaces its own module-scope lexical entry
    (the `const` declarator), so `x()` / `x.m()` reach the import branches
    instead of stopping at "shadowed by local binding"."""
    for idx in file_index.values():
        for local, b in idx.import_bindings.items():
            kind = b.get("kind")
            if kind not in ("cjs_module", "cjs_named"):
                continue
            dst = b.get("dst_file")
            b["cjs"] = True
            # `module.exports = require("s")` chains (bounded, cycle-safe)
            seen: set = set()
            while dst is not None and str(dst) not in seen and len(seen) < _MAX_REEXPORT_DEPTH:
                t0 = file_index.get(str(dst))
                if t0 is None or t0.cjs_state != "ok" or not t0.cjs_reexport:
                    break
                seen.add(str(dst))
                dst = t0.cjs_reexport
            b["dst_file"] = dst
            if dst is None:
                b["kind"] = "default" if kind == "cjs_module" else "named"
            else:
                t = file_index.get(str(dst))
                if t is None or t.cjs_state != "ok":
                    b["kind"] = "cjs_unknown"
                elif kind == "cjs_module":
                    b["kind"] = "default" if t.export_default is not None else (
                        "cjs_namespace" if (t.cjs_named or t.cjs_unresolvable) else "cjs_unknown")
                else:
                    b["kind"] = "named" if str(b.get("imported") or "") in t.cjs_named else "cjs_unknown"
            if b["kind"] != "cjs_unknown" and local in idx.lexical:
                idx.lexical[local] = [e for e in idx.lexical[local] if not (e[0] is None and e[1] == _LEX_BINDING)]
                if not idx.lexical[local]:
                    del idx.lexical[local]


def _lexical_lookup(idx: _FileIndex, name: str, pos: Optional[int]) -> List[Tuple[str, Any]]:
    """PVIZ-049 (PASS-64): (kind, payload) of every entry binding `name` in
    the INNERMOST scope visible at byte offset `pos` (module scope is the
    outermost; an unknown `pos` sees module scope only)."""
    best: Optional[Tuple[int, int]] = None
    out: List[Tuple[str, Any]] = []
    for scope, kind, payload in idx.lexical.get(name, ()):
        if scope is None:
            key = (-1, 0)
        elif pos is None or not (scope[0] <= pos < scope[1]):
            continue
        else:
            key = (scope[0], -scope[1])
        if best is None or key > best:
            best, out = key, [(kind, payload)]
        elif key == best:
            out.append((kind, payload))
    return out


def _callback_param_host(idx: _FileIndex, name: str, pos: Optional[int]) -> Optional[Tuple[int, str]]:
    """(pos, name) of the call whose directly passed function binds `name` as a parameter, when that parameter is
    the innermost binding of `name` at `pos` (nothing in between rebinds it); None otherwise."""
    scope = _innermost_binding_scope(idx, name, pos)
    return idx.callback_params.get((scope, name)) if scope is not None else None


def _constructed_local_member(
    file_index: Mapping[str, _FileIndex], file_id: str, idx: _FileIndex, name: str, pos: Optional[int],
    member: str, arg_count: int,
) -> Optional[Tuple[str, float, str, str, str]]:
    """`const x = new C(..)` in ANY scope (test callbacks included), then `x.member(..)`: x holds exactly a C. A
    class goes through the class lookup (instance members, PVIZ-064's rule); a constructor function through its
    `C.prototype.member` (patch 0138's facts). None when the innermost binding of `name` is anything else."""
    scope = _innermost_binding_scope(idx, name, pos)
    ctor = idx.constructed_locals.get((scope, name)) if scope is not None else None
    if not ctor:
        return None
    resolved_type = _resolve_ts_js_producer_type(
        index=file_index, file_id=file_id, hint={"type_simple": ctor, "qualifier": None, "pos": pos},
    )
    if resolved_type is not None:
        outcome, hit_file, hit_owner, _depth, _why = _lookup_class_member(
            file_index, resolved_type[0], resolved_type[1], member, arg_count, False,
        )
        if outcome == "resolved" and hit_file is not None and hit_owner is not None:
            return (CallStatus.RESOLVED_INTERNAL.value, 0.8, "ts_js_constructed_receiver_call", hit_file,
                    make_symbol_id(hit_file, name=ts_js_member_name(hit_owner, member, False)))
        return None
    hit = _constructor_prototype_member(file_index, file_id, ctor, pos, member)
    if hit is None:
        return None
    return (CallStatus.RESOLVED_INTERNAL.value, 0.75, "ts_js_constructed_prototype_member_call", hit[0],
            make_symbol_id(hit[0], name=hit[1]))


def _apply_loop_element_types(
    file_index: Mapping[str, _FileIndex],
    lexical_bindings_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    declared_types_by_file: Optional[Mapping[str, Mapping[str, Any]]],
) -> None:
    """Accuracy overhaul (TS, 2026-12-11): `for (const e of entries)` with `entries: Entry[]` (or `Array<Entry>`) --
    e holds an Entry. The element type comes from the ONE innermost local binding of the iterated name visible at the
    loop, else, when no local binds it, from the module-scope declarator of that name (extract_decorators'
    `module_elem_typed`, a name declared there once). Two bindings in that scope, or no element type, give nothing."""
    for file_id, idx in file_index.items():
        bs = [b for b in lexical_bindings_by_file.get(file_id, ()) if isinstance(b, Mapping) and b.get("name")]
        module_elems: Dict[str, Optional[Mapping[str, Any]]] = {}
        for m in ((declared_types_by_file or {}).get(file_id) or {}).get("module_elem_typed") or ():
            if isinstance(m, Mapping) and m.get("name") and isinstance(m.get("elem_type"), Mapping):
                nm = str(m["name"])
                module_elems[nm] = None if nm in module_elems else m["elem_type"]
        for b in bs:
            src = b.get("elem_of")
            scope = _scope_of(b)
            if not isinstance(src, Mapping) or scope is None or not isinstance(src.get("pos"), int) or b.get("type"):
                continue
            pos, src_name = int(src["pos"]), str(src.get("name") or "")
            seen = [(_scope_of(s), s) for s in bs if s.get("name") == src_name]
            seen = [(sc, s) for sc, s in seen if sc is not None and sc[0] <= pos < sc[1]]
            if seen:
                inner = max((sc[0], -sc[1]) for sc, _s in seen)
                best = [s for sc, s in seen if (sc[0], -sc[1]) == inner]
                et = best[0].get("elem_type") if len(best) == 1 else None
            elif src_name in idx.import_bindings:
                et = None
            else:
                et = module_elems.get(src_name)
            if not isinstance(et, Mapping):
                continue
            entries = idx.lexical.get(str(b["name"]), [])
            for i, (esc, ekind, _pl) in enumerate(entries):
                if esc == scope and ekind == _LEX_BINDING:
                    entries[i] = (esc, ekind, dict(et))


def _innermost_binding_scope(idx: _FileIndex, name: str, pos: Optional[int]) -> Optional[Tuple[int, int]]:
    """The scope of the ONE innermost binding of `name` visible at `pos`; None when that is module scope, when two
    entries share the innermost scope (`var t` beside a parameter `t`), or when nothing binds it."""
    if pos is None:
        return None
    best: Optional[Tuple[int, int]] = None
    scopes: List[Optional[Tuple[int, int]]] = []
    for scope, _kind, _payload in idx.lexical.get(name, ()):
        if scope is None:
            key = (-1, 0)
        elif not (scope[0] <= pos < scope[1]):
            continue
        else:
            key = (scope[0], -scope[1])
        if best is None or key > best:
            best, scopes = key, [scope]
        elif key == best:
            scopes.append(scope)
    if len(scopes) != 1 or scopes[0] is None:
        return None  # a second binding in the same scope (`var t` beside the parameter) or none
    return tuple(scopes[0])


def _innermost(entries: Sequence[Tuple[_Scope, str, Any]], pos: Optional[int]) -> List[Tuple[str, Any]]:
    """(kind, payload) of the entries in the INNERMOST scope visible at
    `pos` (the `_lexical_lookup` rule over an explicit entry list)."""
    best: Optional[Tuple[int, int]] = None
    out: List[Tuple[str, Any]] = []
    for scope, kind, payload in entries:
        if scope is None:
            key = (-1, 0)
        elif pos is None or not (scope[0] <= pos < scope[1]):
            continue
        else:
            key = (scope[0], -scope[1])
        if best is None or key > best:
            best, out = key, [(kind, payload)]
        elif key == best:
            out.append((kind, payload))
    return out


def _visible_type(idx: _FileIndex, name: str, pos: Optional[int]) -> Tuple[str, Optional[str]]:
    """PVIZ-221 (PASS-83): `name` in a TS TYPE position at `pos` -- only
    classes, interfaces and type aliases bind there (functions and other
    value bindings never shadow a type). ("class", owner) |
    ("interface", owner) | ("none", None) | ("shadowed", None) -- a type
    alias is innermost | ("ambiguous", None) -- several owners in the
    innermost scope. A class merged with a same-named interface
    (declaration merging, one identity) is the class."""
    entries = [e for e in idx.lexical.get(name, ()) if e[1] == _LEX_CLASS]
    entries += idx.type_lexical.get(name, ())
    hits = _innermost(entries, pos)
    if not hits:
        return "none", None
    if any(kind == _TYPE_ALIAS for kind, _ in hits):
        # PVIZ-241 (PASS-92): exactly one alias declaration and nothing else
        # in that scope -> ("alias", owner), followed by the caller.
        owners = {payload for _, payload in hits}
        if len(hits) == 1 and len(owners) == 1 and len(idx.alias_targets.get(next(iter(owners)), ())) == 1:
            return "alias", next(iter(owners))
        return "shadowed", None
    owners = {payload for _, payload in hits}
    if len(owners) != 1:
        return "ambiguous", None
    return ("class" if any(kind == _LEX_CLASS for kind, _ in hits) else "interface"), next(iter(owners))


def _module_interface(idx: Optional[_FileIndex], name: str) -> bool:
    """PVIZ-221 (PASS-83): `name` is a module-scope interface of the file
    (all its declarations merge into one identity) and not also a class."""
    return idx is not None and name in idx.module_interfaces and name not in idx.classes


def _visible_class(idx: _FileIndex, name: str, pos: Optional[int]) -> Tuple[str, Optional[str]]:
    """("class", owner) | ("none", None) -- no visible binding of `name` |
    ("shadowed", None) -- a function / non-callable binding is innermost |
    ("ambiguous", None) -- several classes in the innermost scope."""
    entries = _lexical_lookup(idx, name, pos)
    if not entries:
        return "none", None
    if any(kind != _LEX_CLASS for kind, _ in entries):
        return "shadowed", None
    owners = {payload for _, payload in entries}
    if len(owners) != 1:
        return "ambiguous", None
    return "class", next(iter(owners))


def _module_alias(idx: Optional[_FileIndex], name: str) -> bool:
    """PVIZ-241 (PASS-92): `name` is exactly one module-scope type alias of
    the file (and no class / interface of that name)."""
    return (
        idx is not None and name in idx.module_aliases and len(idx.alias_targets.get(name, ())) == 1
        and name not in idx.classes and name not in idx.interface_counts
    )


def _module_class(idx: Optional[_FileIndex], name: str) -> bool:
    """`name` is exactly one module-scope class of the file (an exact
    importable class identity)."""
    return idx is not None and name in idx.module_classes and idx.class_counts.get(name, 1) == 1


def _module_function_decls(idx: _FileIndex, name: str) -> List[_Decl]:
    return [d for d in idx.decls.get((name, None), ()) if d[4] is None]


def _resolve_in_file(
    idx: _FileIndex, name: str, owner_class: Optional[str], arg_count: int,
    is_static: Optional[bool] = None,
) -> Tuple[str, bool]:
    """Returns (outcome, found_but_arity_mismatch) where outcome is
    "resolved" | "ambiguous" | "not_found". `is_static` (PVIZ-064) restricts
    class-member candidates to static (True) or instance (False) members;
    None keeps every candidate. Owner-less lookups (namespace members,
    imported functions) only see MODULE-scope declarations (PVIZ-049)."""
    if owner_class is None:
        candidates = _module_function_decls(idx, name)
    else:
        candidates = idx.decls.get((name, owner_class))
    if candidates and is_static is not None:
        candidates = [c for c in candidates if c[2] == is_static]
    if not candidates:
        return "not_found", False

    filtered = _arity_filter(candidates, arg_count)
    if len(filtered) == 1:
        return "resolved", False
    return "ambiguous", True


# ---------------------------------------------------------------------------
# PVIZ-117 (PASS-64): export / re-export following.
# ---------------------------------------------------------------------------

# Export lookup result: (state, file, name) with state one of
#   "decl"      -- `name` is a module-scope function/class of `file`
#   "namespace" -- the module namespace object of `file`
#   "external"  -- re-exported from an external / unresolved module
#   "closure_of" -- fork patch 0136: a module-scope `const x = f(..)` whose callee is the function `name` of
#                  `file`, which returns a function it creates; call lookups only
#   "static_member" -- fork patch 0132: `name` is "Owner.member", a static member of class Owner of `file`
#                  (a module-scope `const x = Owner.member` that is exported); call lookups only
#   "absent"    -- the module provably does not export it
#   "unknown"   -- cannot be proven either way
_ExportHit = Tuple[str, Optional[str], Optional[str]]
# Fork patch 0136: the function that runs is a closure the target created; a closure's own calls are attributed to the
# function that creates it, so the edge to that function keeps the path connected. Lower confidence, own reason.
_CLOSURE_CALL = ("RESOLVED_INTERNAL", 0.7, "ts_js_closure_factory_result_call")
_UNKNOWN: _ExportHit = ("unknown", None, None)
# Test-runner context: modules whose test functions hand their callbacks a runner context or `done`, the runner's
# own function names, and the modifiers it hangs off them (`test.only`, `describe.skip`).
_TEST_RUNNER_MODULES = frozenset({
    "node:test", "test", "tap", "tape", "ava", "uvu", "zora", "brittle", "vitest", "@jest/globals", "mocha",
    "bun:test", "@japa/runner",
})
_TEST_RUNNER_NAMES = frozenset({
    "test", "it", "describe", "suite", "context", "specify", "before", "after", "beforeEach", "afterEach",
    "beforeAll", "afterAll", "setup", "teardown", "suiteSetup", "suiteTeardown",
})
_TEST_RUNNER_MODIFIERS = frozenset({"only", "skip", "todo", "concurrent", "serial", "failing", "sequential"})
# Fork patch 0139: the callee is a function of an imported library (not a global, not a repository file).
def _library_pack() -> Tuple[Mapping[str, frozenset], Mapping[str, frozenset]]:
    """(import specifier -> member names, global root name -> member names) of the libraries whose call chains test code
    builds (js_library_api.json, built by dev/overhaul/build_js_library_pack.py from the packages' sources)."""
    from diagnostics.logging import load_pack

    data = load_pack(Path(__file__).parent / "js_library_api.json", "js_library_api", language="typescript_javascript")
    if data is None:
        return {}, {}
    from analyzer.dependency_gate import declares

    by_spec: Dict[str, frozenset] = {}
    by_global: Dict[str, frozenset] = {}
    for lib in data.get("libraries") or ():
        req = lib.get("requires") or {}
        if req and not declares(str(req.get("ecosystem") or "npm"), req.get("any") or ()):
            continue  # the repository's packages do not include this library
        for spec in lib.get("specs") or ():
            by_spec[str(spec)] = frozenset(str(n) for n in lib.get("names") or ())
    for g in data.get("globals") or ():
        for root in g.get("roots") or ():
            by_global[str(root)] = frozenset(str(n) for n in g.get("names") or ())
    return by_spec, by_global


_LIB_TYPES_CACHE: List[Optional[Mapping[str, Tuple[frozenset, Tuple[str, ...]]]]] = [None]


def _lib_types() -> Mapping[str, Tuple[frozenset, Tuple[str, ...]]]:
    """TypeScript's own lib types (js_library_api.json `lib_types`, from typescript's lib.*.d.ts): interface name -> (own member
    names, the interfaces it extends). Empty without the pack."""
    if _LIB_TYPES_CACHE[0] is None:
        from diagnostics.logging import load_pack

        data = load_pack(Path(__file__).parent / "js_library_api.json", "js_library_api", language="typescript_javascript")
        _LIB_TYPES_CACHE[0] = {
            str(k): (frozenset(str(n) for n in v.get("members") or ()), tuple(str(e) for e in v.get("extends") or ()))
            for k, v in ((data or {}).get("lib_types") or {}).items() if isinstance(v, Mapping)
        }
    return _LIB_TYPES_CACHE[0]


def _lib_type_has(lib: str, member: str) -> bool:
    """`member` is declared by the lib interface `lib` or one it extends (CanvasRenderingContext2D -> CanvasPath -> lineTo)."""
    types = _lib_types()
    todo, seen = [lib], set()
    while todo:
        t = todo.pop()
        if t in seen or t not in types:
            continue
        seen.add(t)
        own, ext = types[t]
        if member in own:
            return True
        todo.extend(ext)
    return False


_REACT_SPECS = frozenset({"react", "preact/compat", "preact/hooks"})


def _react_state_setter(idx: "_FileIndex", name: str, pos: Optional[int]) -> bool:
    """Accuracy overhaul (TS): the innermost binding of `name` is the setter of `const [x, setX] = useState(..)` (or
    `React.useState`, `useReducer`'s dispatch) with the hook imported from React: calling it calls React's dispatcher."""
    scope = _innermost_binding_scope(idx, name, pos)
    got = idx.state_setters.get((scope, name)) if scope is not None else None
    if got is None:
        return False
    hook, qual = got
    binding = idx.import_bindings.get(qual or hook) or {}
    if binding.get("dst_file") is not None or str(binding.get("spec") or "") not in _REACT_SPECS:
        return False
    if qual is None:
        return str(binding.get("imported") or hook) == hook          # `import { useState } from "react"`
    return binding.get("kind") in ("namespace", "default")           # `import * as React` / `import React`


def _global_lib_type(idx: "_FileIndex", name: str, pos: Optional[int]) -> Optional[str]:
    """`window`, `document`, `localStorage`: the lib type TypeScript declares for a global variable, when nothing in the file
    binds the name (no import, declaration or local)."""
    globals_ = _LIB_GLOBALS_CACHE[0]
    if globals_ is None:
        from diagnostics.logging import load_pack

        data = load_pack(Path(__file__).parent / "js_library_api.json", "js_library_api", language="typescript_javascript")
        globals_ = _LIB_GLOBALS_CACHE[0] = {str(k): str(v) for k, v in ((data or {}).get("lib_globals") or {}).items()}
    lib = globals_.get(name)
    if lib is None or _lexical_lookup(idx, name, pos) or name in idx.import_bindings or name in idx.classes \
            or any(n == name for n, _o in idx.decls):
        return None
    return lib


_LIB_GLOBALS_CACHE: List[Optional[Mapping[str, str]]] = [None]


def _binding_lib_type(file_index: Mapping[str, "_FileIndex"], file_id: str, idx: "_FileIndex", name: str,
                      pos: Optional[int]) -> Optional[str]:
    """Accuracy overhaul (TS): the TypeScript lib type of the innermost binding of `name` at `pos` -- a parameter / local declared
    `string`, `T[]`, `Map<K, V>`, `CanvasRenderingContext2D`, a local initialised with an array or string literal, or `new Map()`
    -- when that type name has no binding in the file (no import, no declaration in scope: a global) and is one of the lib's
    interfaces. None otherwise."""
    entries = _lexical_lookup(idx, name, pos)
    if len(entries) != 1 or entries[0][0] != _LEX_BINDING:
        return None
    payload = entries[0][1]
    cand: Optional[str] = None
    spec: Optional[Mapping[str, Any]] = None
    if isinstance(payload, Mapping) and payload.get("kind") == "lib":
        # the type name still has to be a global here (a class `Array` of the repository in scope wins)
        cand, spec = str(payload.get("name") or ""), {"kind": "identifier", "name": str(payload.get("name") or ""), "pos": pos}
    elif isinstance(payload, Mapping) and payload.get("kind") == "identifier":
        cand, spec = str(payload.get("name") or ""), payload
    elif payload is None:
        scope = _innermost_binding_scope(idx, name, pos)
        ctor = idx.constructed_locals.get((scope, name)) if scope is not None else None
        if ctor:
            cand, spec = str(ctor), {"kind": "identifier", "name": str(ctor), "pos": pos}
    if not cand or cand not in _lib_types() or spec is None:
        return None
    state, _hit, how = _resolve_heritage_spec(file_index, file_id, spec, _int_or_none(spec.get("pos")), type_position=True)
    return cand if state == "external" and how == "external_global" else None


_EXTERNAL_IMPORT_CALL_REASONS = frozenset({
    "ts_js_external_named_import_call", "ts_js_external_default_import_call", "ts_js_external_namespace_import_call",
    "ts_js_external_import_qualified_call", "ts_js_external_reexport_call", "ts_js_external_namespace_path_call",
    "ts_js_external_import_member_alias_call",
})


# Framework handler model (owner request 2026-12-08, superseding finding M18 for these frameworks). A function passed
# directly to a handler-registering method of a PROVEN framework instance receives the framework's objects:
# `app.get('/', (req, res, next) => ..)`, `fastify.get('/', (request, reply) => ..)`,
# `fastify.register((instance, opts, done) => ..)`. An instance is proven by its value: the local or module constant
# holding what the framework's factory returned (`const app = express()` -- the package import; or, analyzing the
# framework's own repository, the call that resolved to its factory), or a plugin's `instance` parameter.
#   "package": the package name; "factory": the factory's symbol in the framework's own repository;
#   "objects": role -> (file, stored-object path) of the role's object in that repository (patch 0138 member facts);
#   "api": role -> the documented methods of the role's object (an app's own decorations are not among them);
#   "chain": methods that return their receiver.
_FRAMEWORKS: Dict[str, Dict[str, Any]] = {
    "express": {
        "package": "express",
        "factory": "lib/express.js#createApplication",
        "objects": {"req": ("lib/request.js", "req"), "res": ("lib/response.js", "res")},
        # the objects are `Object.create(http.ServerResponse.prototype)` / `(http.IncomingMessage.prototype)`:
        # a member they do not store is Node's
        "base": {
            "res": frozenset({"end", "setHeader", "getHeader", "removeHeader", "write", "writeHead", "on", "once",
                              "flushHeaders", "hasHeader", "getHeaders", "getHeaderNames", "destroy", "emit"}),
            "req": frozenset({"on", "once", "pipe", "setEncoding", "resume", "pause", "destroy", "emit"}),
        },
        "api": {
            "res": frozenset({
                "send", "json", "jsonp", "status", "sendStatus", "sendFile", "download", "redirect", "render", "set",
                "get", "header", "type", "contentType", "cookie", "clearCookie", "location", "links", "vary",
                "append", "attachment", "format", "end", "setHeader", "getHeader", "removeHeader", "write",
                "writeHead", "on", "once", "flushHeaders", "hasHeader", "getHeaders",
            }),
            "req": frozenset({
                "get", "header", "is", "accepts", "acceptsCharsets", "acceptsEncodings", "acceptsLanguages", "range",
                "on", "once", "pipe", "setEncoding", "resume", "pause",
            }),
        },
        "chain": frozenset({
            "status", "set", "header", "type", "contentType", "cookie", "clearCookie", "location", "links", "vary",
            "append", "attachment",
        }),
    },
    "fastify": {
        "package": "fastify",
        "factory": "fastify.js#fastify",
        "objects": {"reply": ("lib/reply.js", "Reply.prototype"), "request": ("lib/request.js", "Request.prototype")},
        # an app's view: the package's interfaces for the roles (what `declare module 'fastify'` augments), the
        # plugin wrapper whose function's first parameter is an instance, and the plugin types whose function's
        # first parameter is one (`const p: FastifyPluginAsync = async (fastify) => ..`)
        "interfaces": {"instance": "FastifyInstance", "request": "FastifyRequest", "reply": "FastifyReply"},
        "plugin_wrapper": "fastify-plugin",
        "plugin_type_prefix": "FastifyPlugin",
        "api": {
            "reply": frozenset({
                "send", "code", "status", "header", "headers", "getHeader", "getHeaders", "hasHeader",
                "removeHeader", "type", "serializer", "serialize", "redirect", "callNotFound", "hijack", "trailer",
                "hasTrailer", "removeTrailer", "then", "getSerializationFunction", "compileSerializationSchema",
                "serializeInput", "writeEarlyHints",
            }),
            "request": frozenset({"getValidationFunction", "compileValidationSchema", "validateInput"}),
            "instance": frozenset({
                "get", "head", "post", "put", "delete", "options", "patch", "all", "route", "register", "addHook",
                "decorate", "decorateRequest", "decorateReply", "hasDecorator", "hasRequestDecorator",
                "hasReplyDecorator", "setErrorHandler", "setNotFoundHandler", "listen", "close", "ready", "after",
                "inject", "addSchema", "getSchema", "getSchemas", "setValidatorCompiler", "setSerializerCompiler",
                "withTypeProvider", "printRoutes", "printPlugins", "hasRoute", "findRoute", "addContentTypeParser",
                "hasContentTypeParser", "removeContentTypeParser", "setReplySerializer", "setSchemaErrorFormatter",
                "setGenReqId", "addHttpMethod",
            }),
        },
        "chain": frozenset({"code", "status", "header", "headers", "type", "serializer", "removeHeader", "trailer",
                           "removeTrailer"}),
    },
}
_EXPRESS_HANDLER_METHODS = frozenset({"get", "post", "put", "delete", "patch", "all", "use", "options", "head"})
_FASTIFY_ROUTE_METHODS = frozenset({"get", "head", "post", "put", "delete", "options", "patch", "all"})
_FASTIFY_REQUEST_HOOKS = frozenset({
    "onRequest", "preParsing", "preValidation", "preHandler", "preSerialization", "onSend", "onResponse", "onTimeout",
    "onError",
})


def _handler_param_role(fw: str, method: str, slot: Tuple[int, int, int, int, str]) -> Optional[str]:
    """The role of parameter `slot` of a function passed to `instance.method(..)` of framework `fw`: "req", "res",
    "next" (express), "request", "reply", "done", "instance" (fastify), or None when the model does not say."""
    param, nparams, arg, nargs, first = slot
    roles: Tuple[Optional[str], ...] = ()
    if fw == "express":
        if method in _EXPRESS_HANDLER_METHODS and not (method == "get" and nargs < 2):
            roles = (None, "req", "res", "next") if nparams == 4 else ("req", "res", "next")
        elif method == "param" and arg == 1:
            roles = ("req", "res", "next")
    elif fw == "fastify":
        last = arg == nargs - 1
        if method in _FASTIFY_ROUTE_METHODS and last and nargs >= 2:
            roles = ("request", "reply")
        elif method == "addHook" and arg == 1 and first in _FASTIFY_REQUEST_HOOKS:
            roles = ("request", "reply") + ((None, "done") if first in ("onSend", "onError", "preSerialization", "preParsing") else ("done",))
        elif method == "addHook" and arg == 1 and first == "onRequestAbort":
            roles = ("request", "done")
        elif method == "setErrorHandler" and arg == 0:
            roles = (None, "request", "reply")
        elif method == "setNotFoundHandler" and last:
            roles = ("request", "reply")
        elif method == "register" and arg == 0:
            roles = ("instance", None, "done")
    return roles[param] if param < len(roles) else None


def _external_member_alias_spec(idx: "_FileIndex", name: str) -> str:
    """For a module `const name = pkg.member` (one member of an import binding the repository does not provide):
    the package spec ("node:test"); "" otherwise."""
    alias = idx.const_aliases.get(name)
    if not alias or len(alias) != 2:
        return ""
    binding = idx.import_bindings.get(alias[0])
    if not binding or binding.get("dst_file") is not None or binding.get("kind") not in ("default", "namespace"):
        return ""
    return str(binding.get("spec") or "")


def _external_call_value_spec(idx: "_FileIndex", name: str) -> str:
    """For a module binding `name` whose value is a CALL of a package's export -- `require('pkg')(..)` /
    `require('pkg').f(..)` (package_calls), or `f(..)` / `ns.f(..)` with `f` / `ns` an import the repository does not
    provide (const_calls) -- the package spec; "" otherwise (a repository function, a local, anything unproven)."""
    spec = idx.package_calls.get(name)
    if spec:
        return spec
    path = idx.const_calls.get(name)
    if not path:
        return ""
    binding = idx.import_bindings.get(path[0])
    if not binding or binding.get("dst_file") is not None or (len(path) > 1 and binding.get("kind") == "named"):
        return ""
    return str(binding.get("spec") or "")


def _resolve_local_export(
    file_index: Mapping[str, _FileIndex], file_id: str, local: str, seen: set, depth: int,
    *, types: bool = False,
) -> _ExportHit:
    """A module-scope `local` name of `file_id` that is exported."""
    idx = file_index.get(file_id)
    if idx is None:
        return _UNKNOWN
    if _module_function_decls(idx, local) or _module_class(idx, local) or (
        types and (_module_interface(idx, local) or _module_alias(idx, local))
    ):
        return "decl", file_id, local
    binding = idx.import_bindings.get(local)
    if binding is not None:
        return _binding_target(file_index, binding, seen=seen, depth=depth + 1, types=types)
    alias = None if types else idx.const_aliases.get(local)
    if alias and depth <= _MAX_REEXPORT_DEPTH:
        # Fork patch 0132: `const stringType = ZodString.create; export { stringType as string }`.
        if len(alias) == 1 and alias[0] != local:
            return _resolve_local_export(file_index, file_id, alias[0], seen, depth + 1)
        if len(alias) == 2:
            owner: Optional[Tuple[str, str]] = None
            if _module_class(idx, alias[0]):
                owner = (file_id, alias[0])
            elif alias[0] in idx.import_bindings:
                owner = _imported_class(file_index, idx.import_bindings[alias[0]])
            if owner is not None:
                # "static_member": the static member `Owner.member` of the class `Owner` declared in the file
                return "static_member", owner[0], f"{owner[1]}.{alias[1]}"
    call = None if types else idx.const_calls.get(local)
    if call and depth <= _MAX_REEXPORT_DEPTH:
        # Fork patch 0136: `export const parse = core._parse(Err)` where `_parse` returns a function it creates.
        hit: _ExportHit = _UNKNOWN
        if len(call) == 1:
            if call[0] != local:
                hit = _resolve_local_export(file_index, file_id, call[0], seen, depth + 1)
        elif call[0] in idx.import_bindings:
            state, ns_file, _n = _binding_target(file_index, idx.import_bindings[call[0]], seen=seen, depth=depth + 1)
            for seg in call[1:-1]:
                if state != "namespace" or not ns_file:
                    break
                state, ns_file, _n = _lookup_export(file_index, ns_file, seg, strict=True, seen=seen, depth=depth + 1)
            if state == "namespace" and ns_file:
                hit = _lookup_export(file_index, ns_file, call[-1], strict=False, seen=seen, depth=depth + 1)
        if hit[0] == "decl" and hit[1] and hit[2]:
            tidx = file_index.get(hit[1])
            if tidx is not None and hit[2] in tidx.closure_factories and len(_module_function_decls(tidx, hit[2])) == 1:
                # "closure_of": the value is a function created by (and attributed to) the function `name` of `file`
                inner = tidx.closure_returns.get(hit[2])
                if inner:
                    # Fork patch 0137: the factory returns ONE named local function (`const fn = ..; return fn;`),
                    # which is a declaration of its own (`_parse.fn`) that its calls are attributed to.
                    nested = [d for d in tidx.decls.get((inner, None), ()) if d[3] == f"{hit[2]}.{inner}"]
                    if len(nested) == 1:
                        return "closure_of", hit[1], f"{hit[2]}.{inner}"
                return "closure_of", hit[1], hit[2]
    return _UNKNOWN


def _lookup_export(
    file_index: Mapping[str, _FileIndex], file_id: str, exported: str, *,
    strict: bool, seen: Optional[set] = None, depth: int = 0, types: bool = False,
) -> _ExportHit:
    """Follow `exported` of module `file_id` to its declaration. `strict`
    requires a module-scope declaration to be explicitly exported; the
    first hop of a plain named import keeps the pre-PASS-64 rule (any
    module-scope declaration of that name). PVIZ-221 (PASS-83): `types`
    (type positions only) also accepts a module-scope interface."""
    idx = file_index.get(file_id)
    if idx is None or not exported:
        return _UNKNOWN
    seen = set() if seen is None else seen
    key = (file_id, exported)
    if key in seen or depth > _MAX_REEXPORT_DEPTH:
        return _UNKNOWN
    seen.add(key)

    if exported == "default":
        ev = idx.export_default
        if ev is not None:
            kind = str(ev.get("kind") or "")
            name = str(ev.get("name") or "")
            if kind in ("class", "function") and name:
                return "decl", file_id, name
            if kind == "interface" and name:
                # PVIZ-241 (PASS-92): `export default interface I` -- type
                # positions only.
                return ("decl", file_id, name) if types and _module_interface(idx, name) else _UNKNOWN
            if kind == "local" and name:
                return _resolve_local_export(file_index, file_id, name, seen, depth, types=types)
            return _UNKNOWN
    else:
        local = idx.local_exports.get(exported)
        if local:
            return _resolve_local_export(file_index, file_id, local, seen, depth, types=types)
        if _module_function_decls(idx, exported) or _module_class(idx, exported) or (
            types and (_module_interface(idx, exported) or _module_alias(idx, exported))
        ):
            if not strict or exported in idx.declared_exports:
                return "decl", file_id, exported
        if (exported in idx.const_calls or exported in idx.const_aliases) and not types and (
            not strict or exported in idx.declared_exports
        ):
            # Fork patch 0136: `export const parse = core._parse(Err)` / `export const make = Factory.create`:
            # the exported const itself is the alias or the closure (patches 0132 / 0136).
            hit = _resolve_local_export(file_index, file_id, exported, seen, depth)
            if hit[0] != "unknown":
                return hit

    re = idx.reexports.get(exported)
    if re is not None:
        dst, imported, kind = re
        if dst is None:
            return "external", None, None
        if kind == "namespace":
            return "namespace", dst, None
        return _lookup_export(file_index, dst, imported or exported, strict=True, seen=seen, depth=depth + 1, types=types)

    if exported != "default" and idx.star_reexports:
        hits = set()
        unknown = False
        for dst in idx.star_reexports:
            if dst is None:
                unknown = True
                continue
            hit = _lookup_export(file_index, dst, exported, strict=True, seen=set(seen), depth=depth + 1, types=types)
            if hit[0] in ("decl", "namespace", "external", "static_member", "closure_of"):
                hits.add(hit)
            elif hit[0] == "unknown":
                unknown = True
        if len(hits) == 1 and not unknown:
            return next(iter(hits))
        if hits or unknown:
            return _UNKNOWN
    return ("absent", None, None) if idx.has_export_evidence else _UNKNOWN


def _binding_target(
    file_index: Mapping[str, _FileIndex], binding: Mapping[str, Any], *,
    seen: Optional[set] = None, depth: int = 0, types: bool = False,
) -> _ExportHit:
    """Where an import binding points, through default/re-export evidence."""
    dst = binding.get("dst_file")
    kind = str(binding.get("kind") or "")
    if dst is None:
        return "external", None, None
    if kind == "namespace":
        return "namespace", str(dst), None
    if kind == "default":
        return _lookup_export(file_index, str(dst), "default", strict=True, seen=seen, depth=depth, types=types)
    if kind == "named":
        imported = str(binding.get("imported") or "")
        return _lookup_export(file_index, str(dst), imported, strict=False, seen=seen, depth=depth, types=types)
    return _UNKNOWN


def _imported_class(
    file_index: Mapping[str, _FileIndex], binding: Mapping[str, Any],
) -> Optional[Tuple[str, str]]:
    """The exact (file, class) an import binding denotes, or None."""
    state, tf, tn = _binding_target(file_index, binding)
    if state == "decl" and tf and tn and _module_class(file_index.get(tf), tn):
        return tf, tn
    return None


_MAX_ALIAS_DEPTH = 16


def _resolve_heritage_spec(
    file_index: Mapping[str, _FileIndex], file_id: str, spec: Mapping[str, Any], pos: Optional[int],
    *, type_position: bool = False, _depth: int = 0,
) -> Tuple[str, Optional[Tuple[str, str]], str]:
    """PVIZ-048 / PVIZ-205 (PASS-75): resolve one heritage spec (an
    `extends` target or an `implements` entry, see extract_calls) written at
    byte offset `pos` of `file_id` to an exact internal class identity,
    using ONLY that file's own evidence. Returns (state, hit, how):
      ("resolved", (file, class), how) with how one of "same_file" (a
            module-scope class of this file), "lexical_scope" (a class of
            an enclosing callable scope), "explicit_import" (a named or
            namespace import of the declaring module), "default_import"
            (a default import of a `export default class`), "reexport"
            (followed through a re-export barrel);
      ("external", None, how) with how "external_import" (an import of an
            external / unresolved module) or "external_global" (no
            binding: a global such as Error / HTMLElement, or undeclared);
      ("unresolved", None, how) with how "ambiguous" (several classes in
            the innermost scope), "dynamic_expression" (a mixin call or any
            other expression -- never an inheritance proof, PVIZ-206) or
            "unresolved" (shadowed name, namespace binding used as a class,
            anonymous default export, missing target).
    PVIZ-049/117 (PASS-64): names are looked up lexically at `pos`; imports
    are followed through default / re-export evidence.
    PVIZ-221 (PASS-83): `type_position` (an `implements` entry or an
    interface's own `extends` entry) resolves in the TS type namespace
    (`_visible_type`): an exact internal INTERFACE is a proven target too
    (same file, enclosing scope, or a module-scope interface reached through
    a named / namespace import or re-export chain); a class merged with an
    interface in one scope stays unresolved.
    PVIZ-241 (PASS-92): a default-exported interface is followed, and so is
    a type alias whose value is a type reference (`type A = I`, also
    imported / re-exported, alias of alias ...): its target is resolved at
    the alias declaration (how "type_alias"; bounded by _MAX_ALIAS_DEPTH).
    An alias of any other type (object / union / mapped ...) is still
    unresolved."""
    idx = file_index.get(file_id)
    if idx is None or _depth > _MAX_ALIAS_DEPTH:
        return "unresolved", None, "unresolved"
    kind = spec.get("kind")
    base = str(spec.get("name") or "")

    def _follow_alias(alias_file: str, owner: str) -> Tuple[str, Optional[Tuple[str, str]], str]:
        aidx = file_index.get(alias_file)
        decls = aidx.alias_targets.get(owner, ()) if aidx is not None else ()
        if len(decls) != 1 or decls[0][0] is None:
            return "unresolved", None, "unresolved"
        state, hit, how = _resolve_heritage_spec(
            file_index, alias_file, decls[0][0], decls[0][1], type_position=True, _depth=_depth + 1,
        )
        return (state, hit, "type_alias") if state == "resolved" else (state, hit, how)

    def _remote_class(dst_file: Any, cls: str, how: str) -> Tuple[str, Optional[Tuple[str, str]], str]:
        dst_idx = file_index.get(str(dst_file))
        if type_position and _module_alias(dst_idx, cls):
            return _follow_alias(str(dst_file), cls)
        if not _module_class(dst_idx, cls) and not (type_position and _module_interface(dst_idx, cls)):
            return "unresolved", None, "unresolved"
        return "resolved", (str(dst_file), cls), how

    def _from_hit(hit: _ExportHit, direct_file: str, direct_name: Optional[str], direct_how: str):
        state, tf, tn = hit
        if state == "decl" and tf and tn:
            how = direct_how if (tf, tn) == (direct_file, direct_name) or direct_name is None and tf == direct_file else "reexport"
            return _remote_class(tf, tn, how)
        if state == "external":
            return "external", None, "external_import"
        return None

    if kind == "identifier" and base:
        state, cls_owner = _visible_type(idx, base, pos) if type_position else _visible_class(idx, base, pos)
        if state == "alias" and cls_owner:
            return _follow_alias(file_id, cls_owner)
        if state == "interface" and cls_owner:
            return "resolved", (file_id, cls_owner), (
                "same_file" if cls_owner in idx.module_interfaces else "lexical_scope"
            )
        if state == "class" and cls_owner:
            if idx.class_counts.get(cls_owner, 0) != 1:
                return "unresolved", None, "ambiguous"
            return "resolved", (file_id, cls_owner), (
                "same_file" if cls_owner in idx.module_classes else "lexical_scope"
            )
        if state != "none":
            return "unresolved", None, "ambiguous" if state == "ambiguous" else "unresolved"
        binding = idx.import_bindings.get(base)
        if binding is None:
            return "external", None, "external_global"  # global (Error, HTMLElement, ...) or undeclared
        if binding.get("dst_file") is None:
            return "external", None, "external_import"
        bkind = binding.get("kind")
        if bkind not in ("named", "default"):
            return "unresolved", None, "unresolved"  # namespace binding: no exact class identity
        dst = str(binding["dst_file"])
        imported = str(binding.get("imported") or base)
        if bkind == "default":
            got = _from_hit(_binding_target(file_index, binding, types=type_position), dst, None, "default_import")
        else:
            got = _from_hit(_binding_target(file_index, binding, types=type_position), dst, imported, "explicit_import")
        if got is not None:
            return got
        if bkind == "named":
            return _remote_class(dst, imported, "explicit_import")
        return "unresolved", None, "unresolved"

    if kind == "member" and base:
        qualifier = str(spec.get("qualifier") or "")
        if _lexical_lookup(idx, qualifier, pos):
            return "unresolved", None, "unresolved"  # a local / same-file name, not an import
        binding = idx.import_bindings.get(qualifier)
        if binding is None:
            return "external", None, "external_global"
        if binding.get("dst_file") is None:
            return "external", None, "external_import"
        state, ns_file, _ = _binding_target(file_index, binding)
        if state != "namespace" or not ns_file:
            if state == "external":
                return "external", None, "external_import"
            return "unresolved", None, "unresolved"
        got = _from_hit(_lookup_export(file_index, ns_file, base, strict=False, types=type_position), ns_file, base, "explicit_import")
        if got is not None:
            return got
        return "unresolved", None, "unresolved"

    return "unresolved", None, "dynamic_expression"


class _InterfaceDispatch:
    """PVIZ-241 (PASS-92): interface-typed receivers (`x: I` parameters /
    declarators, `x.m()`). TS typing is structural, so an interface type
    never proves the runtime class: a call on it is at best AMBIGUOUS
    `ts_js_interface_receiver_dispatch`, naming as possible callees the
    applicable instance member `m` of every internal class that NOMINALLY
    implements the interface (its own or an inherited `implements`,
    through interface `extends`), never an edge. Built lazily, once per
    call graph, from the same heritage resolution as the ownership
    relations."""

    def __init__(self, file_index: Mapping[str, _FileIndex]) -> None:
        self.file_index = file_index
        self._impl: Optional[Dict[Tuple[str, str], set]] = None
        self._closure: Dict[Tuple[str, str], Tuple[frozenset, bool]] = {}
        self._subs: Optional[Dict[Tuple[str, str], List[Tuple[str, str]]]] = None

    def subinterfaces(self, iface: Tuple[str, str]) -> List[Tuple[str, str]]:
        """Fork patch 0142: every module-scope interface that extends `iface`, directly or not."""
        if self._subs is None:
            subs: Dict[Tuple[str, str], set] = {}
            for file_id in sorted(self.file_index):
                idx = self.file_index[file_id]
                for name in sorted(idx.module_interfaces):
                    if idx.interface_counts.get(name, 0) == 0 or name in idx.classes:
                        continue
                    for parent in self.closure((file_id, name))[0]:
                        if parent != (file_id, name):
                            subs.setdefault(parent, set()).add((file_id, name))
            self._subs = {k: sorted(v) for k, v in subs.items()}
        return self._subs.get(iface, [])

    def companion_symbols(self, iface: Tuple[str, str], name: str) -> Optional[List[str]]:
        """Fork patch 0142: the functions that implement member `name` of `iface` through COMPANION constants. A
        module-scope `const X` beside `interface X` in one file is the value the type describes; a function its
        object literal stores under `name` implements `X.name`. The interface's own companion wins over the ones
        of the interfaces it extends (an override); companions of interfaces that extend it are further candidates
        (what a subclass override is to a class). None when a companion stores two functions under the name."""
        def one(i: Tuple[str, str]) -> Tuple[bool, Optional[str]]:
            idx = self.file_index.get(i[0])
            if idx is None or i[1] not in idx.module_interfaces:
                return False, None
            slot = idx.companions.get(i[1])
            if slot is None or name not in slot:
                return False, None
            return True, (make_symbol_id(i[0], name=slot[name]) if slot[name] else None)

        out: set = set()
        has, sym = one(iface)
        if has:
            out.add(sym)
        else:
            for parent in self.closure(iface)[0]:
                has, sym = one(parent)
                if has:
                    out.add(sym)
        for child in self.subinterfaces(iface):
            has, sym = one(child)
            if has:
                out.add(sym)
        if None in out:
            return None
        return sorted(out)

    def is_interface(self, hit: Tuple[str, str]) -> bool:
        idx = self.file_index.get(hit[0])
        return idx is not None and hit[1] in idx.interface_counts and hit[1] not in idx.classes

    def closure(self, iface: Tuple[str, str]) -> Tuple[frozenset, bool]:
        """(the interface and every interface it extends, complete?)."""
        got = self._closure.get(iface)
        if got is not None:
            return got
        out: set = set()
        complete = True
        stack = [iface]
        while stack and len(out) < 256:
            cur = stack.pop()
            if cur in out:
                continue
            out.add(cur)
            idx = self.file_index.get(cur[0])
            if idx is None or idx.interface_counts.get(cur[1], 0) == 0:
                complete = False
                continue
            for spec in idx.interface_extends.get(cur[1], ()):
                state, hit, _how = _resolve_heritage_spec(
                    self.file_index, cur[0], spec, idx.interface_pos.get(cur[1]), type_position=True,
                )
                if state == "resolved" and hit is not None and self.is_interface(hit):
                    stack.append(hit)
                else:
                    complete = False
        got = (frozenset(out), complete)
        self._closure[iface] = got
        return got

    def members(self, iface: Tuple[str, str]) -> Tuple[set, bool]:
        closure, complete = self.closure(iface)
        names: set = set()
        for f, owner in closure:
            idx = self.file_index.get(f)
            if idx is not None:
                names.update(idx.interface_members.get(owner, ()))
        return names, complete

    def implementers(self, iface: Tuple[str, str]) -> List[Tuple[str, str]]:
        if self._impl is None:
            fi = self.file_index
            direct: Dict[Tuple[str, str], set] = {}
            parent: Dict[Tuple[str, str], Tuple[str, str]] = {}
            for file_id in sorted(fi):
                idx = fi[file_id]
                for cname in dict.fromkeys(idx.class_order):
                    if idx.class_counts.get(cname, 0) != 1:
                        continue
                    hits = set()
                    for spec in idx.class_implements.get(cname, ()):
                        state, hit, _how = _resolve_heritage_spec(
                            fi, file_id, spec, idx.class_pos.get(cname), type_position=True,
                        )
                        if state == "resolved" and hit is not None and self.is_interface(hit):
                            hits.add(hit)
                    direct[(file_id, cname)] = hits
                    state, sup = _resolve_superclass(fi, file_id, cname)
                    if state == "resolved" and sup is not None:
                        parent[(file_id, cname)] = sup
            impl: Dict[Tuple[str, str], set] = {}
            for cls in direct:
                cur: Optional[Tuple[str, str]] = cls
                seen: set = set()
                while cur is not None and cur not in seen and len(seen) < _MAX_INHERITANCE_DEPTH:
                    seen.add(cur)
                    for i in direct.get(cur, ()):
                        for j in self.closure(i)[0]:
                            impl.setdefault(j, set()).add(cls)
                    cur = parent.get(cur)
            self._impl = impl
        return sorted(self._impl.get(iface, ()))

    def outcome(
        self, file_id: str, spec: Mapping[str, Any], name: str, arg_count: int,
    ) -> Optional[Tuple[Tuple[str, float, str, Optional[str], Optional[str]], Optional[List[str]]]]:
        """(outcome, possible) for `x.name()` with `x` declared as `spec`,
        or None (not a proven internal interface type)."""
        pos = _int_or_none(spec.get("pos"))
        state, hit, _how = _resolve_heritage_spec(self.file_index, file_id, spec, pos, type_position=True)
        if state != "resolved" or hit is None or not self.is_interface(hit):
            return None
        return self.outcome_hit(hit, name, arg_count)

    def outcome_hit(
        self, hit: Tuple[str, str], name: str, arg_count: int,
    ) -> Optional[Tuple[Tuple[str, float, str, Optional[str], Optional[str]], Optional[List[str]]]]:
        """`outcome` for an already resolved internal interface (fork patch 0141)."""
        names, complete = self.members(hit)
        if name not in names:
            if complete:
                return (CallStatus.UNRESOLVED.value, 0.15, "ts_js_interface_receiver_member_not_declared", None, None), None
            return None
        possible = set()
        for cf, cn in self.implementers(hit):
            outcome, hf, ho, _d, _w = _lookup_class_member(self.file_index, cf, cn, name, arg_count, False)
            if outcome == "resolved" and hf is not None and ho is not None:
                possible.add(make_symbol_id(hf, name=ts_js_member_name(ho, name, False)))
        # Fork patch 0142: companion constants. With no implementing class and ONE such function, that function is
        # the declared target (an edge, 0.7); otherwise they join the possibles.
        companions = self.companion_symbols(hit, name)
        if companions and len(companions) == 1 and not possible and not self.implementers(hit):
            sym = companions[0]
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.7, "ts_js_interface_companion_member_call",
                sym.split("#", 1)[0], sym,
            ), None
        possible.update(companions or ())
        if not possible and self.fn_field(hit, name):
            # accuracy overhaul (owner decision 2026-12-10): `c.rand()` with `rand: () => number` a property of the
            # interface and no class implementing it: the function stored in the object runs -- DYNAMIC
            return (CallStatus.DYNAMIC.value, 0.8, "ts_js_function_field_call", None, None), None
        return (
            CallStatus.AMBIGUOUS.value, 0.3, "ts_js_interface_receiver_dispatch", None, None,
        ), (sorted(possible) or None)

    def fn_field(self, iface: Tuple[str, str], name: str) -> bool:
        """`name` is a function-typed property (not a method) of `iface` or an interface it extends."""
        closure, _complete = self.closure(iface)
        return any(
            (owner, name) in getattr(self.file_index.get(f), "interface_fn_fields", ())
            for f, owner in closure
        )


class _DeclaredTypes:
    """PVIZ-259 (campaign PVIZ-FRAMEWORK-20261020, pass F03): receivers
    typed by their DECLARED class type -- a parameter / declarator
    (`(r: Repo) => r.save()`), a class field or constructor parameter
    property (`this.repo.save()`), a module-scope typed declarator
    (`const repo: Repo = ..`; module-scope declarators carry no lexical
    record, so they come from extract_decorators' `module_typed`).

    TS typing is structural: a declared type never proves the runtime class.
    The candidate set is the declared class and its INTERNAL subclasses
    (nominal `extends` chains, the same heritage resolution as ownership):
    the declared class's applicable member `m` and every subclass override.
    One distinct declaration -> RESOLVED_INTERNAL
    `ts_js_declared_type_receiver_call` (no internal subclass overrides the
    member, so every nominal instance runs it); several -> AMBIGUOUS
    `ts_js_declared_type_receiver_dispatch` with them as possibles, never an
    edge. A structurally compatible but unrelated class is never a
    candidate. An interface-typed field / module binding uses the PVIZ-241
    interface dispatch (always AMBIGUOUS; reason
    `ts_js_declared_type_interface_dispatch`). External / unresolved types
    leave the call unchanged."""

    def __init__(self, file_index: Mapping[str, _FileIndex], iface: "_InterfaceDispatch",
                 facts: Mapping[str, Mapping[str, Any]]) -> None:
        self.file_index = file_index
        self.iface = iface
        self.members: Dict[Tuple[str, str], Dict[str, Optional[Mapping[str, Any]]]] = {}
        self.module: Dict[str, Dict[str, Optional[Mapping[str, Any]]]] = {}
        for file_id in sorted(facts):
            payload = facts[file_id] or {}
            for cls in payload.get("classes") or ():
                if not isinstance(cls, Mapping) or not cls.get("name"):
                    continue
                slot = self.members.setdefault((file_id, str(cls["name"])), {})
                entries: List[Tuple[str, Optional[Mapping[str, Any]]]] = []
                for m in cls.get("members") or ():
                    if isinstance(m, Mapping) and m.get("kind") == "field" and not m.get("static") and m.get("name"):
                        entries.append((str(m["name"]), m.get("type") if isinstance(m.get("type"), Mapping) else None))
                    elif isinstance(m, Mapping) and m.get("name"):
                        entries.append((str(m["name"]), None))
                for p in cls.get("ctor_params") or ():
                    if isinstance(p, Mapping) and p.get("property") and p.get("name"):
                        entries.append((str(p["name"]), p.get("type") if isinstance(p.get("type"), Mapping) else None))
                for nm, spec in entries:
                    # a name declared twice (or also a method) proves nothing
                    slot[nm] = None if nm in slot else spec
            mod = self.module.setdefault(file_id, {})
            for b in payload.get("module_typed") or ():
                if isinstance(b, Mapping) and b.get("name") and isinstance(b.get("type"), Mapping):
                    nm = str(b["name"])
                    mod[nm] = None if nm in mod else b["type"]
        self._subs: Optional[Dict[Tuple[str, str], List[Tuple[str, str]]]] = None

    def member_type(self, file_id: str, owner: str, member: str) -> Optional[Mapping[str, Any]]:
        return (self.members.get((file_id, owner)) or {}).get(member)

    def module_binding(self, file_id: str, name: str) -> Optional[Mapping[str, Any]]:
        idx = self.file_index.get(file_id)
        if idx is not None and (name in idx.import_bindings or name in idx.module_classes):
            return None
        return (self.module.get(file_id) or {}).get(name)

    def subclasses(self, cls: Tuple[str, str]) -> List[Tuple[str, str]]:
        if self._subs is None:
            subs: Dict[Tuple[str, str], set] = {}
            fi = self.file_index
            for file_id in sorted(fi):
                idx = fi[file_id]
                for cname in dict.fromkeys(idx.class_order):
                    if idx.class_counts.get(cname, 0) != 1:
                        continue
                    cur: Tuple[str, str] = (file_id, cname)
                    seen: set = set()
                    while len(seen) < _MAX_INHERITANCE_DEPTH:
                        seen.add(cur)
                        state, sup = _resolve_superclass(fi, cur[0], cur[1])
                        if state != "resolved" or sup is None or sup in seen:
                            break
                        subs.setdefault(sup, set()).add((file_id, cname))
                        cur = sup
            self._subs = {k: sorted(v) for k, v in subs.items()}
        return self._subs.get(cls, [])

    def outcome(
        self, file_id: str, spec: Mapping[str, Any], name: str, arg_count: int, *, interfaces: bool,
        member: bool = False, module_scope: bool = False,
    ) -> Optional[Tuple[Tuple[str, float, str, Optional[str], Optional[str]], Optional[List[str]]]]:
        pos = _int_or_none(spec.get("pos"))
        state, hit, _how = _resolve_heritage_spec(self.file_index, file_id, spec, pos, type_position=True)
        if state != "resolved" or hit is None:
            return None
        if self.iface.is_interface(hit):
            if not interfaces:
                return None
            got = self.iface.outcome(file_id, spec, name, arg_count)
            if got is not None and got[0][2] == "ts_js_interface_receiver_dispatch":
                # same dispatch semantics as PVIZ-241, own provenance label
                got = ((got[0][0], got[0][1], "ts_js_declared_type_interface_dispatch", got[0][3], got[0][4]), got[1])
            return got
        return self.class_outcome_hit(hit, name, arg_count)

    def class_outcome_hit(
        self, hit: Tuple[str, str], name: str, arg_count: int,
    ) -> Optional[Tuple[Tuple[str, float, str, Optional[str], Optional[str]], Optional[List[str]]]]:
        """The class half of `outcome` for an already resolved internal class (fork patch 0141)."""
        outcome, hf, ho, _d, _w = _lookup_class_member(self.file_index, hit[0], hit[1], name, arg_count, False)
        if outcome != "resolved" or hf is None or ho is None:
            return None
        syms = {make_symbol_id(hf, name=ts_js_member_name(ho, name, False))}
        for sf, sc in self.subclasses(hit):
            o2, f2, h2, _d2, _w2 = _lookup_class_member(self.file_index, sf, sc, name, arg_count, False)
            if o2 == "resolved" and f2 is not None and h2 is not None:
                syms.add(make_symbol_id(f2, name=ts_js_member_name(h2, name, False)))
            elif o2 == "ambiguous":
                return None
        if len(syms) == 1:
            sym = next(iter(syms))
            return (CallStatus.RESOLVED_INTERNAL.value, 0.7, "ts_js_declared_type_receiver_call",
                    sym.split("#", 1)[0], sym), None
        return (CallStatus.AMBIGUOUS.value, 0.3, "ts_js_declared_type_receiver_dispatch", None, None), sorted(syms)


def _returns_hit(
    file_index: Mapping[str, _FileIndex], decl_file: str, ret: Any, self_hit: Optional[Tuple[str, str]],
) -> Optional[Tuple[str, str]]:
    """Fork patch 0141: the internal class / interface a declared return type names, resolved where it is written
    (`decl_file`); `this` is the receiver's own type."""
    if ret == "this":
        return self_hit
    if not isinstance(ret, Mapping):
        return None
    state, hit, _how = _resolve_heritage_spec(
        file_index, decl_file, ret, _int_or_none(ret.get("pos")), type_position=True,
    )
    return hit if state == "resolved" else None


_MAX_VIA_DEPTH = 4


def _decl_return_hit(
    file_index: Mapping[str, _FileIndex], iface: "_InterfaceDispatch", produced: Any, decl_file: str, path: str,
    self_hit: Optional[Tuple[str, str]], depth: int = 0,
) -> Optional[Tuple[str, str]]:
    """Fork patch 0143: the internal type the declaration `path` of `decl_file` returns. A declared type (its own
    annotation or its agreeing overload signatures) decides; without one, a structurally proven construction
    (`return new C(..)` on every path: the producer table); without that, a method whose every return is `this` or
    `this.m(..)` returns the receiver's type or what `m` returns on it (all alternatives must agree)."""
    fidx = file_index.get(decl_file)
    if fidx is None:
        return None
    ret = fidx.returns.get(path)
    if ret is not None:
        return _returns_hit(file_index, decl_file, ret, self_hit)
    hit = produced(decl_file, path) if produced is not None else None
    if hit is not None:
        return hit
    via = fidx.returns_via.get(path)
    if not via or self_hit is None or depth >= _MAX_VIA_DEPTH:
        return None
    found: set = set()
    for alt in via:
        found.add(self_hit if alt == "this" else _member_return_type(
            file_index, iface, self_hit, alt, produced=produced, depth=depth + 1,
        ))
    return next(iter(found)) if len(found) == 1 else None


def _member_return_type(
    file_index: Mapping[str, _FileIndex], iface: "_InterfaceDispatch", cur: Tuple[str, str], member: str, *,
    produced: Any = None, depth: int = 0,
) -> Optional[Tuple[str, str]]:
    """Fork patch 0141: the declared type of `x.member(..)` for `x` of internal type `cur`. Interface: every
    declaration of the member in the interface and the interfaces it extends must name ONE type; class: the member
    found on the class or its proven superclass chain."""
    if iface.is_interface(cur):
        found: set = set()
        for cf, cn in iface.closure(cur)[0]:
            fi = file_index.get(cf)
            if fi is None or member not in fi.interface_members.get(cn, ()):
                continue
            found.add(_returns_hit(file_index, cf, fi.iface_returns.get((cn, member)), cur))
        return next(iter(found)) if len(found) == 1 else None
    outcome, hf, ho, _d, _w = _lookup_class_member(
        file_index, cur[0], cur[1], member, VALUE_REFERENCE_ARG_COUNT, False,
    )
    if outcome != "resolved" or hf is None or ho is None:
        return None
    return _decl_return_hit(file_index, iface, produced, hf, ts_js_member_name(ho, member, False), cur, depth)


def _call_chain_type(
    file_index: Mapping[str, _FileIndex], iface: "_InterfaceDispatch",
    call_outcomes: Mapping[Tuple[str, int, str], Tuple[str, str, Optional[str]]], file_id: str,
    chain: Mapping[str, Any], produced: Any = None,
) -> Optional[Tuple[str, str]]:
    """Fork patch 0141: the internal class / interface the call chain `chain` (extract_calls' `receiver_root` with
    `steps`) evaluates to, by DECLARED return types only: the root call must be a resolved internal call of a
    function or method whose return annotation names an internal type, and so must every step."""
    steps = chain.get("steps")
    if not isinstance(steps, (list, tuple)) or len(steps) > _MAX_RETURN_STEPS:
        return None
    root = call_outcomes.get((file_id, _int_or_none(chain.get("pos")), str(chain.get("name") or "")))
    if (
        root is None or root[0] != CallStatus.RESOLVED_INTERNAL.value or not root[2] or "#" not in root[2]
        or root[1] == "ts_js_closure_factory_result_call"  # the edge names the factory, not the function that ran
    ):
        return None
    callee_file, path = root[2].split("#", 1)
    fidx = file_index.get(callee_file)
    if fidx is None:
        return None
    self_hit: Optional[Tuple[str, str]] = None
    if "." in path and ".<static>." not in path:
        owner = path.rsplit(".", 1)[0]
        if fidx.class_counts.get(owner, 0) == 1:
            self_hit = (callee_file, owner)
    cur = _decl_return_hit(file_index, iface, produced, callee_file, path, self_hit)
    for step in steps:
        if cur is None:
            return None
        cur = _member_return_type(file_index, iface, cur, str(step), produced=produced)
    return cur


def _const_call_chain(idx: _FileIndex, name: str, pos: Optional[int]) -> Optional[Mapping[str, Any]]:
    """Fork patch 0141: the call chain the receiver name `name` is bound to at `pos`: the ONE innermost binding is
    an untyped `const name = <call chain>`, or no scoped binding / import / class / function carries the name and
    the module declares that constant once."""
    entries = _lexical_lookup(idx, name, pos)
    if entries:
        if len(entries) == 1 and entries[0][0] == _LEX_BINDING and isinstance(entries[0][1], Mapping) \
                and entries[0][1].get("kind") == _SPEC_INIT and isinstance(entries[0][1].get("init"), Mapping):
            return entries[0][1]["init"]
        return None
    if name in idx.import_bindings or name in idx.classes:
        return None
    return idx.module_const_inits.get(name)


_LIBRARY_MEMBER = ("", "")  # _factory_object_member: the member is a function a package installed on the object


def _constructor_prototype_member(
    file_index: Mapping[str, _FileIndex], file_id: str, ctor: str, pos: Optional[int], member: str,
) -> Optional[Tuple[str, str]]:
    """(file, declaration path) of `C.prototype.member` for `new C(..)` where `C` denotes a constructor FUNCTION:
    one function declared where `C` is visible at `pos`, or what an import binding `C` names. The member is the ONE
    function `C.prototype.member = ..` stores (patch 0138's facts, anonymous methods included). None otherwise
    (a class goes through the class lookup)."""
    idx = file_index.get(file_id)
    if idx is None or not ctor or "." in ctor:
        return None
    entries = _lexical_lookup(idx, ctor, pos)
    target: Optional[Tuple[str, str]] = None
    if entries:
        fns = [p for k, p in entries if k == _LEX_FUNCTION]
        if len(entries) == 1 and len(fns) == 1:
            target = (file_id, fns[0][3])
    elif ctor in idx.import_bindings:
        state, tf, tn = _binding_target(file_index, idx.import_bindings[ctor])
        if state == "decl" and tf and tn:
            target = (str(tf), str(tn))
    if target is None:
        return None
    tidx = file_index.get(target[0])
    if tidx is None or target[1] in tidx.classes:
        return None
    fn = tidx.member_fns.get((f"{target[1]}.prototype", member))
    if not fn or len([d for d in tidx.decls.get((fn, None), ()) if d[3] == fn]) != 1:
        return None
    return target[0], fn


def _member_spec_target(
    file_index: Mapping[str, _FileIndex], file_id: str, spec: Mapping[str, Any], depth: int = 0,
) -> Optional[Tuple[str, str]]:
    """(file, declaration path) of the function an object-literal member value names (extract_decorators'
    `_member_value_spec`): a named function written there, the function an identifier denotes at the literal, a
    proven `binding.member` of a CommonJS import, or (`returned`) the member of the object literal the function
    `callee` returns -- `const { listen } = createServer(..)` with `createServer` a factory of this or an imported
    file. None for anything not proven."""
    fidx = file_index.get(file_id)
    at = spec.get("at")
    if fidx is None or depth > 4:
        return None
    if spec.get("fn") and isinstance(spec.get("pos"), int):
        hits = [d for d in fidx.decls.get((str(spec["fn"]), None), ()) if d[4] and d[4][0] == spec["pos"]]
        return (file_id, hits[0][3]) if len(hits) == 1 else None
    if spec.get("ref") and isinstance(at, int):
        entries = _lexical_lookup(fidx, str(spec["ref"]), at)
        fns = [p for k, p in entries if k == _LEX_FUNCTION]
        return (file_id, fns[0][3]) if len(entries) == 1 and len(fns) == 1 else None
    if isinstance(spec.get("path"), (list, tuple)) and len(spec["path"]) == 2 and isinstance(at, int):
        return _commonjs_member_fn(file_index, fidx, str(spec["path"][0]), str(spec["path"][1]), at)
    ret = spec.get("returned")
    if isinstance(ret, Mapping) and ret.get("callee") and ret.get("key") and isinstance(at, int):
        callee = str(ret["callee"])
        entries = _lexical_lookup(fidx, callee, at)
        if entries:
            fns = [p for k, p in entries if k == _LEX_FUNCTION]
            if len(entries) != 1 or len(fns) != 1:
                return None
            factory = (file_id, fns[0][3])
        elif callee in fidx.import_bindings:
            state, tf, tn = _binding_target(file_index, fidx.import_bindings[callee])
            if state != "decl" or not tf or not tn:
                return None
            factory = (str(tf), str(tn))
        else:
            return None
        tidx = file_index.get(factory[0])
        inner = ((tidx.factory_members.get(factory[1]) or {}) if tidx is not None else {}).get(str(ret["key"]))
        if not isinstance(inner, Mapping) or inner.get("library"):
            return None
        return _member_spec_target(file_index, factory[0], inner, depth + 1)
    return None


def _commonjs_member_fn(
    file_index: Mapping[str, _FileIndex], fidx: _FileIndex, root: str, member: str, at: int,
) -> Optional[Tuple[str, str]]:
    """(file, declaration path) of the function `root.member` denotes at `at`, where `root` is the binding of
    `const root = require("./y")` and y's module.exports evidence names `member` -- the proof `root.member()` gets
    (`ts_js_commonjs_export_call`). None when a local binding shadows `root` there or the member is not proven."""
    if _lexical_lookup(fidx, root, at) or root not in fidx.import_bindings:
        return None
    binding = fidx.import_bindings[root]
    kind, dst = binding.get("kind"), binding.get("dst_file")
    if dst is None or not (kind == "cjs_namespace" or (
        binding.get("cjs") and kind == "default" and member in getattr(file_index.get(str(dst)), "cjs_named", {})
    )):
        return None
    state, tf, tn = _lookup_export(file_index, str(dst), member, strict=True)
    tidx = file_index.get(str(tf)) if state == "decl" and tf and tn else None
    if tidx is None:
        return None
    decls = [d for d in tidx.decls.get((str(tn), None), ()) if d[3] == tn]
    return (str(tf), str(tn)) if len(decls) == 1 else None


def _factory_object_member(
    file_index: Mapping[str, _FileIndex],
    call_outcomes: Mapping[Tuple[str, int, str], Tuple[str, str, Optional[str]]], file_id: str,
    chain: Mapping[str, Any], name: str,
) -> Optional[Tuple[str, str]]:
    """Fork patch 0145: (file, function name) for `x.name(..)` where `x` is what an OBJECT FACTORY returned
    (`var app = express()`; `function createApplication() { var app = ..; mixin(app, proto); return app; }`). The
    factory copies module objects onto the object it returns; each such object is either a name the factory's file
    imports from a module whose `module.exports` IS an object variable, or an object variable of the factory's own
    file. The target is the ONE named function those objects store under `name` (patch 0138's `X.m = function f()`
    facts). None when no object, or more than one, stores a function under the name."""
    if chain.get("steps"):
        return None
    root = call_outcomes.get((file_id, _int_or_none(chain.get("pos")), str(chain.get("name") or "")))
    if root is None or root[0] != CallStatus.RESOLVED_INTERNAL.value or not root[2] or "#" not in root[2]:
        return None
    return _factory_symbol_member(file_index, root[2], name)


def _factory_symbol_member(file_index: Mapping[str, _FileIndex], factory_symbol: str, name: str) -> Optional[Tuple[str, str]]:
    """_factory_object_member for the object the factory `factory_symbol` ("file#path") returns."""
    factory_file, path = factory_symbol.split("#", 1)
    fidx = file_index.get(factory_file)
    sources = fidx.object_factories.get(path) if fidx is not None else None
    members = fidx.factory_members.get(path) if fidx is not None else None
    if not sources and not members:
        return None
    found: set = set()
    spec = (members or {}).get(name)
    if spec is not None and spec.get("library"):
        # a `null` slot of the literal that a package fills (`Avvio(fastify, ..)` installs `register`, `close`)
        return _LIBRARY_MEMBER if not sources else None
    if spec is not None and spec.get("method") and isinstance(spec.get("pos"), int):
        # `return { paginate (q) {..} }`: the method extract_calls declares as `<factory path>.paginate`
        mpath = f"{path}.{spec['method']}"
        hits = [d for d in fidx.decls.get((mpath, None), ()) if d[3] == mpath and d[4] and d[4][0] == spec["pos"]]
        if len(hits) != 1:
            return None
        found.add((factory_file, mpath))
    elif spec is not None:
        # the object literal the factory returns names the function (`{ get: function _get () {..}, addHook }`)
        got = _member_spec_target(file_index, factory_file, spec)
        if got is None:
            return None  # the literal stores something there we cannot name: no other source decides
        found.add(got)
    for src in sources or ():
        binding = fidx.import_bindings.get(src)
        if binding is not None:
            dst = binding.get("dst_file")
            oidx = file_index.get(str(dst)) if dst else None
            obj = (str(dst), oidx.cjs_export_object) if oidx is not None and oidx.cjs_export_object else None
        else:
            obj = (factory_file, src)
        if obj is None:
            continue
        oidx = file_index[obj[0]]
        if (obj[1], name) not in oidx.member_fns:
            continue
        fn = oidx.member_fns[(obj[1], name)]
        if not fn or len([d for d in oidx.decls.get((fn, None), ()) if d[3] == fn]) != 1:
            return None  # two functions under the member, or no single declaration to point at
        found.add((obj[0], fn))
    return next(iter(found)) if len(found) == 1 else None


_RETURN_TYPE_REASONS = {
    "ts_js_interface_receiver_dispatch": "ts_js_return_type_interface_dispatch",
    "ts_js_declared_type_receiver_call": "ts_js_return_type_receiver_call",
    "ts_js_declared_type_receiver_dispatch": "ts_js_return_type_receiver_dispatch",
    "ts_js_interface_companion_member_call": "ts_js_interface_companion_member_call",  # fork patch 0142
}


def _resolve_superclass_detail(
    file_index: Mapping[str, _FileIndex], file_id: str, owner: str,
) -> Tuple[str, Optional[Tuple[str, str]], str]:
    """`_resolve_superclass` plus how the parent was (not) proven (see
    `_resolve_heritage_spec`); ("none", None, "") without `extends`."""
    idx = file_index.get(file_id)
    if idx is None:
        return "unresolved", None, "unresolved"
    if idx.class_counts.get(owner, 0) != 1:
        return "unresolved", None, "ambiguous"
    spec = idx.class_extends.get(owner)
    if spec is None:
        return "none", None, ""
    return _resolve_heritage_spec(file_index, file_id, spec, idx.class_pos.get(owner))


def _resolve_superclass(
    file_index: Mapping[str, _FileIndex], file_id: str, owner: str,
) -> Tuple[str, Optional[Tuple[str, str]]]:
    """PVIZ-048 (PASS-34): resolve `(file_id, owner)`'s `extends` target to
    an exact internal class identity using ONLY the declaring file's own
    evidence. Returns one of:
      ("none", None)              -- no `extends` clause
      ("resolved", (file, class)) -- proven internal superclass
      ("external", None)          -- external import / global / undeclared
      ("unresolved", None)        -- internal-looking but unprovable
                                     (anonymous default export, mixin/
                                     computed expression, duplicate class
                                     name, shadowed name, missing target)
    PVIZ-049/117 (PASS-64): the base name is looked up lexically at the
    class declaration; imports are followed through default / re-export
    evidence. PVIZ-205 (PASS-75): see `_resolve_heritage_spec`.
    """
    state, hit, _how = _resolve_superclass_detail(file_index, file_id, owner)
    return state, hit


def _lookup_class_member(
    file_index: Mapping[str, _FileIndex], file_id: str, owner: str, name: str,
    arg_count: int, is_static: bool, *, start_at_parent: bool = False,
) -> Tuple[str, Optional[str], Optional[str], int, str]:
    """PVIZ-048/064 (PASS-34): nearest-declaration member lookup along the
    proven superclass chain, restricted to static or instance members.

    Returns (outcome, owner_file, owner_class, depth, detail):
      ("resolved", file, cls, depth, "")
      ("ambiguous", None, None, depth, "overload")  -- nearest class has the
            name but no single arity-compatible callable
      ("stop", None, None, depth, <why>) with <why> one of "not_found",
            "shadowed", "external_base", "unresolved_base", "cycle",
            "depth_limit", "private_not_inherited"
    `depth` is 0 for the starting class (or its parent when
    `start_at_parent`, i.e. `super.m()`)."""
    cur_file, cur_owner = file_id, owner
    if start_at_parent:
        state, nxt = _resolve_superclass(file_index, cur_file, cur_owner)
        if state != "resolved" or nxt is None:
            why = {"none": "not_found", "external": "external_base"}.get(state, "unresolved_base")
            return "stop", None, None, 0, why
        cur_file, cur_owner = nxt
    visited = set()
    depth = 0
    while True:
        key = (cur_file, cur_owner)
        if key in visited:
            return "stop", None, None, depth, "cycle"
        visited.add(key)
        idx = file_index.get(cur_file)
        if idx is None:
            return "stop", None, None, depth, "unresolved_base"
        outcome, _ = _resolve_in_file(idx, name, cur_owner, arg_count, is_static)
        if outcome == "resolved":
            return "resolved", cur_file, cur_owner, depth, ""
        if outcome == "ambiguous":
            return "ambiguous", None, None, depth, "overload"
        if name in idx.members.get((cur_owner, is_static), ()):
            return "stop", None, None, depth, "shadowed"
        if name.startswith("#"):
            # ES private names are lexically scoped to the declaring class
            # body; an ancestor's `#m` is a different member.
            return "stop", None, None, depth, "private_not_inherited"
        state, nxt = _resolve_superclass(file_index, cur_file, cur_owner)
        if state == "none":
            return "stop", None, None, depth, "not_found"
        if state == "external":
            return "stop", None, None, depth, "external_base"
        if state != "resolved" or nxt is None:
            return "stop", None, None, depth, "unresolved_base"
        depth += 1
        if depth > _MAX_INHERITANCE_DEPTH:
            return "stop", None, None, depth, "depth_limit"
        cur_file, cur_owner = nxt


_CHAIN_STOP_REASONS: Dict[str, str] = {
    "not_found": "ts_js_member_not_found_in_class_chain",
    "shadowed": "ts_js_member_shadowed_by_non_method_declaration",
    "external_base": "ts_js_inheritance_stops_at_external_base",
    "unresolved_base": "ts_js_inheritance_stops_at_unresolved_base",
    "cycle": "ts_js_inheritance_cycle",
    "depth_limit": "ts_js_inheritance_depth_limit",
    "private_not_inherited": "ts_js_private_member_not_found_in_class",
}


_PRODUCER_KIND_CONFIDENCE: Dict[str, float] = {
    "direct_return": 0.85,
    "local_constructed_return": 0.8,
    "branch_agreement": 0.75,
}


def _producer_key(hint: Mapping[str, Any]) -> Tuple[Optional[str], str]:
    """(owner_or_None, member name | owner-less decl path) of a producer."""
    owner_class = hint.get("owner_class")
    owner_class = str(owner_class) if owner_class else None
    name = str(hint.get("name") or "")
    if owner_class:
        return owner_class, name
    return None, str(hint.get("path") or name)


def _resolve_producer_owner_scope(
    *, qualifier: Optional[str], idx: "_FileIndex", own_file_id: str,
    file_index: Optional[Mapping[str, "_FileIndex"]] = None, pos: Optional[int] = None,
) -> List[Tuple[str, Optional[str]]]:
    """PVIZ-071 (PASS-21): candidate `(owner_file_id, owner_class_or_None)`
    scopes for a PRODUCER call's own receiver, in the exact same priority
    order the ordinary call resolver already tries for `receiver_kind ==
    "none"`/`"simple_name"` -- never a repository-global simple-name join.
    Returns an empty list for an unknown/external qualifier (no guess)."""
    if qualifier is None:
        return [(own_file_id, None)]
    state, owner = _visible_class(idx, qualifier, pos)
    if state == "class" and owner:
        return [(own_file_id, owner)]
    if state != "none":
        return []
    binding = idx.import_bindings.get(qualifier)
    if binding:
        kind = binding.get("kind")
        dst_file = binding.get("dst_file")
        if dst_file is None:
            return []  # external import -- no guess.
        if file_index is not None:
            hit_state, tf, tn = _binding_target(file_index, binding)
            if hit_state == "namespace" and tf:
                return [(tf, None)]
            if hit_state == "decl" and tf and tn and _module_class(file_index.get(tf), tn):
                return [(tf, tn)]
        if kind == "namespace":
            return [(str(dst_file), None)]
        if kind == "named":
            imported_name = binding.get("imported")
            return [(str(dst_file), str(imported_name) if imported_name else qualifier)]
    return []


def _producer_call_targets(
    file_index: Mapping[str, "_FileIndex"], idx: "_FileIndex", file_id: str,
    qualifier: Optional[str], method: str, pos: Optional[int],
) -> List[Tuple[str, Optional[str], str]]:
    """PVIZ-071 (PASS-21) / PVIZ-207 (PASS-75): the producer-key candidates
    `(owner_file, owner_class_or_None, member name | decl path)` a producer
    call `method()` / `qualifier.method()` written at `pos` can denote --
    shared by the receiver-binding join and producer chaining.

    A bare call resolves lexically like any bare call (PVIZ-049: the
    innermost visible binding must be one function; its key is the decl's
    path), else -- only with no visible binding -- through a named /
    default import to the EXPORTED declaration (never the local alias). A
    qualified call goes through `_resolve_producer_owner_scope`."""
    candidates: List[Tuple[str, Optional[str], str]] = []
    if qualifier is None:
        p_entries = _lexical_lookup(idx, method, pos)
        p_fns = [p for k, p in p_entries if k == _LEX_FUNCTION]
        if p_entries and len(p_fns) == len(p_entries) and len({d[3] for d in p_fns}) == 1:
            candidates.append((file_id, None, p_fns[0][3]))
        import_binding = idx.import_bindings.get(method)
        if not p_entries and import_binding and import_binding.get("kind") in ("named", "default") and import_binding.get("dst_file"):
            state, tf, tn = _binding_target(file_index, import_binding)
            if state == "decl" and tf and tn:
                candidates.append((tf, None, tn))
            elif import_binding.get("kind") == "named":
                exported_name = str(import_binding.get("imported") or method)
                candidates.append((str(import_binding["dst_file"]), None, exported_name))
    else:
        for owner_file_id, owner_class in _resolve_producer_owner_scope(
            qualifier=qualifier, idx=idx, own_file_id=file_id, file_index=file_index, pos=pos,
        ):
            candidates.append((owner_file_id, owner_class, method))
    return candidates


def _is_static_member(
    file_index: Mapping[str, "_FileIndex"], owner_file_id: str, owner_class: Optional[str], method: str,
) -> bool:
    """PVIZ-064 (PASS-34): `Cls.create()` is a static-factory call -- the
    producer must be a STATIC member of Cls, never a same-named instance
    method. Owner-less candidates always pass."""
    if owner_class is None:
        return True
    owner_idx = file_index.get(owner_file_id)
    owner_decls = owner_idx.decls.get((method, owner_class), ()) if owner_idx else ()
    return any(d[2] for d in owner_decls)


_ProducerKey = Tuple[str, Optional[str], str]


class _TsJsProducerTable:
    """PVIZ-207 (PASS-75): every producer key's proven class, direct
    (PVIZ-067/070 `producer_hints`) or through bounded chaining
    (analyzer_store.producer_chaining), over one file index."""

    def __init__(
        self, file_index: Mapping[str, "_FileIndex"],
        producer_hints_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]], *, chain: bool,
    ) -> None:
        # key -> (produced_file, produced_class); None = conflicting /
        # unresolvable direct evidence.
        self.direct: Dict[_ProducerKey, Optional[Tuple[str, str]]] = {}
        self.symbols: Dict[_ProducerKey, str] = {}
        self.chains: Dict[_ProducerKey, ProvenChain] = {}
        chain_hints: Dict[_ProducerKey, List[Tuple[str, Mapping[str, Any]]]] = {}
        for file_id in sorted((producer_hints_by_file or {}).keys()):
            for hint in (producer_hints_by_file or {}).get(file_id, ()):
                if not isinstance(hint, Mapping) or not str(hint.get("name") or ""):
                    continue
                evidence_kind = str(hint.get("evidence_kind") or "")
                owner_class, member_key = _producer_key(hint)
                key = (file_id, owner_class, member_key)
                if evidence_kind in _PRODUCER_KIND_CONFIDENCE:
                    resolved = _resolve_ts_js_producer_type(index=file_index, file_id=file_id, hint=hint)
                    if key in self.direct and self.direct[key] != resolved:
                        resolved = None  # conflicting producer evidence -- ambiguous.
                    self.direct[key] = resolved
                elif evidence_kind == PRODUCER_CHAIN_EVIDENCE_KIND:
                    chain_hints.setdefault(key, []).append((file_id, hint))
                else:
                    continue
                self.symbols.setdefault(key, make_symbol_id(
                    file_id, name=ts_js_member_name(owner_class, member_key, bool(hint.get("is_static")))
                    if owner_class else member_key,
                ))
        if not chain:
            return
        leaves_by_key = {}
        for key, hints in chain_hints.items():
            if len(hints) != 1:
                leaves_by_key[key] = [UNKNOWN_LEAF]  # two chain bodies under one key
                continue
            file_id, hint = hints[0]
            leaves_by_key[key] = self._chain_leaves(file_index, file_id, hint)
        self.chains = resolve_producer_chains(self.direct, leaves_by_key)

    def _chain_leaves(self, file_index: Mapping[str, "_FileIndex"], file_id: str, hint: Mapping[str, Any]):
        idx = file_index.get(file_id)
        if idx is None:
            return [UNKNOWN_LEAF]
        leaves = []
        for site in hint.get("value_sites") or ():
            if not isinstance(site, Mapping):
                return [UNKNOWN_LEAF]
            if site.get("kind") == "new":
                leaves.append(type_leaf(_resolve_ts_js_producer_type(
                    index=file_index, file_id=file_id,
                    hint={"type_simple": site.get("type_simple"), "qualifier": site.get("qualifier"), "pos": hint.get("pos")},
                )))
                continue
            method = str(site.get("method") or "")
            qualifier = site.get("qualifier")
            targets = [
                t for t in _producer_call_targets(
                    file_index, idx, file_id, str(qualifier) if qualifier else None, method, _int_or_none(site.get("pos")),
                ) if _is_static_member(file_index, *t)
            ] if method and site.get("kind") == "call" else []
            leaves.append(producer_leaf(targets[0]) if len(targets) == 1 else UNKNOWN_LEAF)
        return leaves or [UNKNOWN_LEAF]

    def produced(self, key: _ProducerKey) -> Optional[Tuple[str, str]]:
        if key in self.direct:
            return self.direct[key]
        hit = self.chains.get(key)
        return hit.produced if hit is not None else None


def build_ts_js_call_graph(
    *,
    calls_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    decls_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    classes_by_file: Mapping[str, Sequence[str]],
    resolved_imports_by_file: Mapping[str, Sequence[Any]],
    producer_hints_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    receiver_binds_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    consume_producer_receivers: bool = True,
    class_records_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    lexical_bindings_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    export_evidence_by_file: Optional[Mapping[str, Mapping[str, Any]]] = None,
    declared_types_by_file: Optional[Mapping[str, Mapping[str, Any]]] = None,
    declared_names_by_file: Optional[Mapping[str, Mapping[str, Any]]] = None,
    const_literals_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
) -> List[ResolvedCall]:
    """`consume_producer_receivers=False` is the PVIZ-071 (PASS-21) ablation
    switch (section 16): bypasses the receiver-binds join entirely so tests
    can prove the newly-resolved `ts_js_factory_receiver_call` edges
    disappear when this consumption step is disabled.

    `class_records_by_file` (PVIZ-048, PASS-34) carries each class's
    `extends` syntax and member names; without it no superclass is ever
    proven and every chain walk stops at the starting class.
    `lexical_bindings_by_file` (PVIZ-049) and `export_evidence_by_file`
    (PVIZ-117) are optional too: without them no local binding shadows and
    no default export / barrel is followed."""
    file_index = _build_file_index(
        calls_by_file=calls_by_file,
        decls_by_file=decls_by_file,
        classes_by_file=classes_by_file,
        resolved_imports_by_file=resolved_imports_by_file,
        class_records_by_file=class_records_by_file,
        lexical_bindings_by_file=lexical_bindings_by_file,
        export_evidence_by_file=export_evidence_by_file,
    )
    if lexical_bindings_by_file:
        _apply_loop_element_types(file_index, lexical_bindings_by_file, declared_types_by_file)

    # PVIZ-071 (PASS-21): producer lookup, built once (section 12), over
    # the exact same canonical `producer_hints` evidence
    # `build_ts_js_producers` already consumes -- no duplicate factory
    # inference. Keyed `(declaring_file_id, owner_class_or_None, member name
    # | owner-less decl path)`; differing produced classes under one key are
    # ambiguous (no binding). PVIZ-207 (PASS-75): proven producer chains
    # too (only with lexical-binding evidence, so a shadowed callee name is
    # never taken for the module-level producer).
    producers = _TsJsProducerTable(
        file_index, producer_hints_by_file if consume_producer_receivers else None,
        chain=lexical_bindings_by_file is not None,
    )

    # (file_id) -> {(caller_name, owner_class, line, receiver_name, method): bind}
    receiver_bind_index: Dict[str, Dict[Tuple[str, Optional[str], int, str, str], Mapping[str, Any]]] = {}
    if consume_producer_receivers:
        for file_id, binds in (receiver_binds_by_file or {}).items():
            bmap: Dict[Tuple[str, Optional[str], int, str, str], Mapping[str, Any]] = {}
            for b in binds:
                if not isinstance(b, Mapping):
                    continue
                line_val = b.get("line")
                try:
                    bline = int(line_val) if isinstance(line_val, (int, float)) else 0
                except Exception:
                    bline = 0
                owner_class = b.get("owner_class")
                owner_class = str(owner_class) if owner_class else None
                bkey = (
                    str(b.get("caller_name") or ""), owner_class, bline,
                    str(b.get("receiver_name") or ""), str(b.get("method") or ""),
                )
                bmap[bkey] = b
            receiver_bind_index[file_id] = bmap

    # Fork patch 0132: module-scope const aliases, from the same per-file facts as the declared types.
    for _fid, _payload in (declared_types_by_file or {}).items():
        _fidx = file_index.get(_fid)
        if _fidx is None or not isinstance(_payload, Mapping):
            continue
        for _a in _payload.get("module_const_aliases") or ():
            if not isinstance(_a, Mapping) or not _a.get("name"):
                continue
            _path = _a.get("path")
            _nm = str(_a["name"])
            ok = isinstance(_path, (list, tuple)) and 1 <= len(_path) <= 2 and all(isinstance(x, str) and x for x in _path)
            _fidx.const_aliases[_nm] = tuple(_path) if ok and _nm not in _fidx.const_aliases else None
        for _a in _payload.get("module_const_calls") or ():  # fork patch 0136
            if not isinstance(_a, Mapping) or not _a.get("name"):
                continue
            _path = _a.get("path")
            _nm = str(_a["name"])
            ok = isinstance(_path, (list, tuple)) and 1 <= len(_path) <= 4 and all(isinstance(x, str) and x for x in _path)
            _fidx.const_calls[_nm] = tuple(_path) if ok and _nm not in _fidx.const_calls else None
        for _a in _payload.get("module_package_calls") or ():  # accuracy overhaul (TS, 2026-12-11)
            if isinstance(_a, Mapping) and _a.get("name") and _a.get("spec"):
                _nm = str(_a["name"])
                _fidx.package_calls[_nm] = str(_a["spec"]) if _nm not in _fidx.package_calls else None
        _fidx.closure_factories.update(str(x) for x in _payload.get("closure_factories") or () if isinstance(x, str))
        for _m in _payload.get("member_functions") or ():  # fork patch 0138
            if not isinstance(_m, Mapping):
                continue
            _o, _p, _f = str(_m.get("object") or ""), str(_m.get("prop") or ""), str(_m.get("fn") or "")
            if not (_o and _p and _f):
                continue
            _k = (_o, _p)
            _fidx.member_fns[_k] = _f if _fidx.member_fns.get(_k, _f) == _f else None
            if _m.get("this") is True:
                _fidx.this_returning.add(_f)
            _fidx.fn_object[_f] = _o if _fidx.fn_object.get(_f, _o) == _o else None
        for _om in _payload.get("object_members") or ():  # fork patch 0142
            if not isinstance(_om, Mapping):
                continue
            _c, _m, _s = str(_om.get("const") or ""), str(_om.get("member") or ""), str(_om.get("symbol") or "")
            if not (_c and _m and _s):
                continue
            _slot = _fidx.companions.setdefault(_c, {})
            _slot[_m] = _s if _slot.get(_m, _s) == _s else None
            _fidx.companion_of[_s] = _c if _fidx.companion_of.get(_s, _c) == _c else None
        for _ci in _payload.get("module_const_inits") or ():  # fork patch 0141
            if isinstance(_ci, Mapping) and _ci.get("name") and isinstance(_ci.get("init"), Mapping):
                _nm = str(_ci["name"])
                _fidx.module_const_inits[_nm] = None if _nm in _fidx.module_const_inits else _ci["init"]
        for _oc in _payload.get("object_consts") or ():
            if isinstance(_oc, Mapping) and _oc.get("name") and isinstance(_oc.get("members"), Mapping):
                _nm = str(_oc["name"])
                _fidx.object_consts[_nm] = None if _nm in _fidx.object_consts else {
                    str(k): v for k, v in _oc["members"].items() if isinstance(v, Mapping)
                }
        for _of in _payload.get("object_factories") or ():  # fork patch 0145
            if isinstance(_of, Mapping) and _of.get("name") and isinstance(_of.get("sources"), (list, tuple)):
                _nm = str(_of["name"])
                _twice = _nm in _fidx.object_factories
                _fidx.object_factories[_nm] = None if _twice else tuple(str(x) for x in _of["sources"] if x)
                _mem = _of.get("members")
                _fidx.factory_members[_nm] = None if _twice else (
                    {str(k): v for k, v in _mem.items() if isinstance(v, Mapping)} if isinstance(_mem, Mapping) else {}
                )
        if _payload.get("cjs_export_object"):
            _fidx.cjs_export_object = str(_payload["cjs_export_object"])
        _cr = _payload.get("closure_returns")
        if isinstance(_cr, Mapping):
            _fidx.closure_returns.update({str(k): str(v) for k, v in _cr.items() if isinstance(v, str) and v})

    out: List[ResolvedCall] = []
    # Fork patch 0139: (file, pos, callee name) -> (status, reason) of every call site, and the unresolved calls
    # whose receiver chain hangs off another call: (index in `out`, key of that root call).
    call_outcomes: Dict[Tuple[str, int, str], Tuple[str, str, Optional[str]]] = {}
    root_pending: List[Tuple[int, Tuple[str, Optional[int], str]]] = []
    # accuracy overhaul L2: the same chains with their link names: (index in `out`, root call key, links, called name)
    lib_chain_pending: List[Tuple[int, Tuple[str, Optional[int], str], List[str], str]] = []
    # Fork patch 0141: unresolved member calls whose receiver is a call chain or a constant bound to one:
    # (index in `out`, file, chain, called name, argument count).
    typed_pending: List[Tuple[int, str, Mapping[str, Any], str, int]] = []
    # Test-runner context: (file, pos) of every call -> (index in `out`, called name, receiver root name or None),
    # and the unresolved calls on / of a callback parameter: (index in `out`, file, (host pos, host name)).
    call_at: Dict[Tuple[str, int], Tuple[int, str, Optional[str]]] = {}
    param_pending: List[Tuple[int, str, Tuple[int, str]]] = []
    # framework handler model: (at, file, bound name, pos, called name, bare call); chains off a call
    fw_pending: List[Tuple[int, str, str, Optional[int], str, bool]] = []
    fw_chain_pending: List[Tuple[int, Tuple[str, Optional[int], str], List[str], str]] = []
    aug_pending: List[Tuple[int, str, str, Optional[int], str]] = []  # module augmentation: simple-name receivers
    aug_path_pending: List[Tuple[int, str, str, str, Optional[int], str]] = []  # `x.key.member(..)`
    iface_dispatch = _InterfaceDispatch(file_index)
    # PVIZ-259 (pass F03): declared-type receivers (None = disabled, the
    # pre-F03 behaviour; every caller that does not pass the facts keeps it)
    declared = _DeclaredTypes(file_index, iface_dispatch, declared_types_by_file) \
        if declared_types_by_file is not None else None

    for file_id, calls in calls_by_file.items():
        idx = file_index.get(file_id)
        if idx is None:
            continue

        for rec in calls:
            if not isinstance(rec, Mapping):
                continue

            caller_name = str(rec.get("caller_name") or "")
            if not caller_name:
                continue
            caller_owner_class = rec.get("owner_class")
            caller_owner_class = str(caller_owner_class) if caller_owner_class else None
            caller_is_static = bool(rec.get("caller_is_static"))

            # PVIZ-113 (PASS-64): a static member caller is `C.<static>.m`.
            caller_qualified = (
                ts_js_member_name(caller_owner_class, caller_name, caller_is_static)
                if caller_owner_class else caller_name
            )
            caller_symbol = make_symbol_id(file_id, name=caller_qualified)

            name = str(rec.get("name") or "")
            receiver_kind = str(rec.get("receiver_kind") or "other")
            receiver_name = rec.get("receiver_name")
            arg_count_raw = rec.get("arg_count")
            arg_count = int(arg_count_raw) if isinstance(arg_count_raw, (int, float)) else 0
            line = rec.get("line")
            line_int = int(line) if isinstance(line, (int, float)) else None
            pos = _int_or_none(rec.get("pos"))
            this_rebound = bool(rec.get("this_rebound"))

            status: str
            callee_file: Optional[str] = None
            callee_symbol: Optional[str] = None
            callee_name: Optional[str] = name or None
            receiver: Optional[str] = str(receiver_name) if receiver_name else None
            confidence = 0.0
            reason = "ts_js_unresolved"
            possible: Optional[List[str]] = None

            def _finish_remote(dst_file: str, owner: Optional[str], remote_name: str, reason_ok: str, reason_ambiguous: str):
                remote_idx = file_index.get(dst_file)
                if remote_idx is None:
                    return (
                        CallStatus.UNRESOLVED.value, 0.2, "ts_js_imported_target_file_not_indexed",
                        None, None,
                    )
                outcome, _ = _resolve_in_file(remote_idx, remote_name, owner, arg_count)
                if outcome == "resolved":
                    target = f"{owner}.{remote_name}" if owner else remote_name
                    return (
                        CallStatus.RESOLVED_INTERNAL.value, 0.75, reason_ok,
                        dst_file, make_symbol_id(dst_file, name=target),
                    )
                if outcome == "ambiguous":
                    return CallStatus.AMBIGUOUS.value, 0.3, reason_ambiguous, None, None
                return (
                    CallStatus.UNRESOLVED.value, 0.2, "ts_js_imported_target_not_found",
                    None, None,
                )

            def _finish_static_alias(owner_file: str, qualified: str):
                """Fork patch 0132: a call of an exported `const x = Owner.member`: the static member itself."""
                owner, _, member = qualified.rpartition(".")
                outcome, hit_file, hit_owner, _depth, _why = _lookup_class_member(
                    file_index, owner_file, owner, member, arg_count, True,
                )
                if outcome == "resolved" and hit_file is not None and hit_owner is not None:
                    return (
                        CallStatus.RESOLVED_INTERNAL.value, 0.75, "ts_js_static_member_alias_call",
                        hit_file, make_symbol_id(hit_file, name=ts_js_member_name(hit_owner, member, True)),
                    )
                if outcome == "ambiguous":
                    return CallStatus.AMBIGUOUS.value, 0.3, "ts_js_overload_ambiguous_class_qualified_method", None, None
                return CallStatus.UNRESOLVED.value, 0.15, "ts_js_class_static_member_not_found", None, None

            def _finish_namespace(ns_file: str, member: str, reason_direct: str):
                """Fork patch 0131: `member(..)` of the module namespace object of `ns_file`: its own declaration,
                or the one an `export .. from` / `export *` chain of that module leads to."""
                state, tf, tn = _lookup_export(file_index, ns_file, member, strict=False)
                if state == "static_member" and tf and tn:
                    return _finish_static_alias(tf, tn)
                if state == "closure_of" and tf and tn:
                    return _CLOSURE_CALL + (tf, make_symbol_id(tf, name=tn))  # fork patch 0136
                if state == "decl" and tf and tn and tf != ns_file:
                    return _finish_remote(
                        tf, None, tn, "ts_js_reexported_function_call", "ts_js_overload_ambiguous_namespace_function",
                    )
                if state == "external":
                    return CallStatus.EXTERNAL.value, 0.7, "ts_js_external_reexport_call", None, None
                return _finish_remote(
                    ns_file, None, member, reason_direct, "ts_js_overload_ambiguous_namespace_function",
                )

            def _finish_member(
                owner_file: str, owner: str, is_static: bool, *, start_at_parent: bool,
                reason_direct: str, reason_inherited: str,
                reason_ambiguous: str, reason_not_found: str, stop_status: str,
            ):
                """PVIZ-048/064: chain lookup -> result tuple. Depth-0 hits
                keep the pre-PASS-34 reason labels; inherited hits get
                their own label so the provenance stays visible."""
                outcome, hit_file, hit_owner, depth, why = _lookup_class_member(
                    file_index, owner_file, owner, name, arg_count, is_static,
                    start_at_parent=start_at_parent,
                )
                if outcome == "resolved" and hit_file is not None and hit_owner is not None:
                    inherited = depth > 0 or start_at_parent
                    return (
                        CallStatus.RESOLVED_INTERNAL.value,
                        0.75 if inherited else (0.8 if hit_file == file_id else 0.75),
                        reason_inherited if inherited else reason_direct,
                        hit_file, make_symbol_id(hit_file, name=ts_js_member_name(hit_owner, name, is_static)),
                    )
                if outcome == "ambiguous":
                    return CallStatus.AMBIGUOUS.value, 0.3, reason_ambiguous, None, None
                reason_stop = reason_not_found if why == "not_found" else _CHAIN_STOP_REASONS.get(why, reason_not_found)
                conf = 0.25 if stop_status == CallStatus.AMBIGUOUS.value else 0.15
                return stop_status, conf, reason_stop, None, None

            def _imported_class_static(binding: Mapping[str, Any]):
                """`ImportedClass.m()` through a named / default import
                (PVIZ-064 static members; PVIZ-117 default / barrel)."""
                cls = _imported_class(file_index, binding)
                if cls is None:
                    return None
                return _finish_member(
                    cls[0], cls[1], True, start_at_parent=False,
                    reason_direct="ts_js_imported_class_static_or_member_call",
                    reason_inherited="ts_js_inherited_static_method_call",
                    reason_ambiguous="ts_js_overload_ambiguous_imported_class_method",
                    reason_not_found="ts_js_class_static_member_not_found",
                    stop_status=CallStatus.UNRESOLVED.value,
                )

            if receiver_kind == "none":
                resolved_tuple = None
                entries = _lexical_lookup(idx, name, pos)
                if entries:
                    # PVIZ-049 (PASS-64): the innermost visible binding of
                    # `name` decides -- an outer function or import is
                    # never consulted past it.
                    fns = [payload for kind, payload in entries if kind == _LEX_FUNCTION]
                    if len(fns) != len(entries):
                        if any(kind == _LEX_BINDING for kind, _ in entries) and _react_state_setter(idx, name, pos):
                            # accuracy overhaul (TS): `setError(null)` with `const [error, setError] = useState(..)`
                            resolved_tuple = (CallStatus.EXTERNAL.value, 0.7, "ts_js_react_state_setter_call", None, None)
                        elif (len(entries) == 1 and entries[0][0] == _LEX_BINDING
                              and (_innermost_binding_scope(idx, name, pos), name) in idx.params):
                            # accuracy overhaul (owner decision 2026-12-10): `next()`, `cb(err)` -- a function
                            # parameter the file never reassigns: whatever the caller passed runs (DYNAMIC)
                            resolved_tuple = (CallStatus.DYNAMIC.value, 0.8, "ts_js_parameter_value_call", None, None)
                        elif any(kind == _LEX_BINDING for kind, _ in entries):
                            resolved_tuple = (
                                CallStatus.UNRESOLVED.value, 0.15, "ts_js_call_target_shadowed_by_local_binding",
                                None, None,
                            )
                        else:
                            resolved_tuple = (
                                CallStatus.UNRESOLVED.value, 0.15, "ts_js_unresolved_unqualified_call",
                                None, None,
                            )
                    else:
                        filtered = _arity_filter(fns, arg_count)
                        if len(filtered) == 1:
                            hit = filtered[0]
                            resolved_tuple = (
                                CallStatus.RESOLVED_INTERNAL.value, 0.8,
                                "ts_js_same_file_function_call" if hit[4] is None else "ts_js_lexical_scope_function_call",
                                file_id, make_symbol_id(file_id, name=hit[3]),
                            )
                        else:
                            resolved_tuple = (
                                CallStatus.AMBIGUOUS.value, 0.3, "ts_js_overload_ambiguous_same_file_function",
                                None, None,
                            )

                if resolved_tuple is None and name in idx.import_bindings:
                    binding = idx.import_bindings[name]
                    kind = binding.get("kind")
                    dst_file = binding.get("dst_file")

                    if kind in ("named", "default") and dst_file is None:
                        resolved_tuple = (
                            CallStatus.EXTERNAL.value, 0.75,
                            "ts_js_external_named_import_call" if kind == "named" else "ts_js_external_default_import_call",
                            None, None,
                        )
                    elif kind in ("named", "default"):
                        imported_name = str(binding.get("imported") or name)
                        state, tf, tn = _binding_target(file_index, binding)
                        if state == "decl" and tf and tn and not (kind == "named" and (tf, tn) == (str(dst_file), imported_name)):
                            # PVIZ-117 (PASS-64): default export / barrel.
                            resolved_tuple = _finish_remote(
                                tf, None, tn,
                                "ts_js_default_import_function_call" if kind == "default" else "ts_js_reexported_function_call",
                                "ts_js_overload_ambiguous_imported_function",
                            )
                        elif state == "external":
                            resolved_tuple = (
                                CallStatus.EXTERNAL.value, 0.7, "ts_js_external_reexport_call", None, None,
                            )
                        elif state == "static_member" and tf and tn:
                            resolved_tuple = _finish_static_alias(tf, tn)  # fork patch 0132
                        elif state == "closure_of" and tf and tn:
                            resolved_tuple = _CLOSURE_CALL + (tf, make_symbol_id(tf, name=tn))  # fork patch 0136
                        elif kind == "named":
                            resolved_tuple = _finish_remote(
                                str(dst_file), None, imported_name,
                                "ts_js_imported_named_function_call",
                                "ts_js_overload_ambiguous_imported_function",
                            )
                    # Namespace bindings called directly as `ns()`, and
                    # default bindings whose export is not a named
                    # module-scope function, are never resolved.

                if resolved_tuple is None and not entries and idx.decls.get((name, None)):
                    # PVIZ-049 (PASS-64): same-named declarations exist only
                    # in scopes that do not enclose this call.
                    resolved_tuple = (
                        CallStatus.UNRESOLVED.value, 0.15, "ts_js_same_name_function_not_in_lexical_scope",
                        None, None,
                    )

                if resolved_tuple is None and not entries and name in _JS_GLOBAL_FUNCTIONS and name not in idx.import_bindings:
                    # CR01-J: an unbound JavaScript / Node.js global.
                    resolved_tuple = (
                        CallStatus.EXTERNAL.value, 0.7, "ts_js_global_builtin_call", None, None,
                    )

                if resolved_tuple is None and not entries and name not in idx.import_bindings \
                        and _external_member_alias_spec(idx, name):
                    # `const t = require('node:test'); const test = t.test` -- a module constant that is a member
                    # of a package's import is that package's function
                    resolved_tuple = (
                        CallStatus.EXTERNAL.value, 0.7, "ts_js_external_import_member_alias_call", None, None,
                    )

                if resolved_tuple is None and not entries and name not in idx.import_bindings \
                        and _external_call_value_spec(idx, name):
                    # accuracy overhaul (TS, 2026-12-11): `var debug = require('debug')('express:view')` /
                    # `const debug = createDebug('x')` with createDebug a package import: the module value is what a
                    # package's function returned, so calling it runs the package's code (the Go precedent:
                    # go_external_function_value_call)
                    resolved_tuple = (
                        CallStatus.EXTERNAL.value, 0.7, "ts_js_external_call_result_value_call", None, None,
                    )

                if resolved_tuple is None:
                    resolved_tuple = (
                        CallStatus.UNRESOLVED.value, 0.15, "ts_js_unresolved_unqualified_call",
                        None, None,
                    )

                status, confidence, reason, callee_file, callee_symbol = resolved_tuple

            elif receiver_kind == "this":
                if caller_owner_class and this_rebound:
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.1, "ts_js_this_rebound_in_nested_function",
                    )
                elif caller_owner_class:
                    # PVIZ-064: inside a static member `this` is the class
                    # constructor -> static members; otherwise instance.
                    status, confidence, reason, callee_file, callee_symbol = _finish_member(
                        file_id, caller_owner_class, caller_is_static, start_at_parent=False,
                        reason_direct=("ts_js_static_this_method_call" if caller_is_static else "ts_js_this_qualified_method_call"),
                        reason_inherited=("ts_js_inherited_static_method_call" if caller_is_static else "ts_js_inherited_this_method_call"),
                        reason_ambiguous="ts_js_overload_ambiguous_same_class_method",
                        reason_not_found="ts_js_this_method_not_found_in_class",
                        stop_status=CallStatus.UNRESOLVED.value,
                    )
                else:
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.1, "ts_js_this_call_outside_class",
                    )
                    # Fork patch 0138: the caller is the function stored as `X.m` (`res.send = function send() {..}`,
                    # `X.prototype.m = ..`) or the constructor function `X` of such a prototype, so `this` is that
                    # object: `this.n(..)` is the ONE named function the same file stores as `X.n`. The object may
                    # be extended at run time, so it is the declared target (0.7), as for a typed receiver.
                    obj = idx.fn_object.get(caller_name)
                    if obj is None and "." not in caller_name and any(k[0] == f"{caller_name}.prototype" for k in idx.member_fns):
                        obj = f"{caller_name}.prototype" if _module_function_decls(idx, caller_name) else None
                    target_fn = idx.member_fns.get((obj, name)) if obj and not this_rebound else None
                    if target_fn:
                        cands = [d for d in idx.decls.get((target_fn, None), ()) if d[3] == target_fn]
                        if len(cands) == 1 and len(_arity_filter(cands, arg_count)) == 1:
                            status, confidence, reason = (
                                CallStatus.RESOLVED_INTERNAL.value, 0.7, "ts_js_this_object_member_function_call",
                            )
                            callee_file, callee_symbol = file_id, make_symbol_id(file_id, name=target_fn)
                    # Fork patch 0142: the caller is a function the companion constant `X` of `interface X` stores
                    # (`const ZodType = make(.., { with(..) { return this.check(..) } })`): `this` is an `X`.
                    owner_const = idx.companion_of.get(caller_name)
                    if callee_symbol is None and owner_const and owner_const in idx.module_interfaces \
                            and iface_dispatch.is_interface((file_id, owner_const)):
                        dispatched = iface_dispatch.outcome_hit((file_id, owner_const), name, arg_count)
                        if dispatched is not None and dispatched[0][0] != CallStatus.UNRESOLVED.value:
                            (status, confidence, reason, callee_file, callee_symbol), possible = dispatched

            elif receiver_kind == "super":
                if caller_owner_class and not this_rebound:
                    # PVIZ-048: `super.m()` starts at the proven superclass.
                    # Inference stops (AMBIGUOUS: some base member is the
                    # target, but not one proven by internal evidence) at an
                    # external/unresolved base, a cycle, or a shadowing
                    # non-method declaration.
                    status, confidence, reason, callee_file, callee_symbol = _finish_member(
                        file_id, caller_owner_class, caller_is_static, start_at_parent=True,
                        reason_direct="ts_js_super_method_call",
                        reason_inherited="ts_js_super_method_call",
                        reason_ambiguous="ts_js_overload_ambiguous_inherited_method",
                        reason_not_found="ts_js_super_member_not_found_in_class_chain",
                        stop_status=CallStatus.AMBIGUOUS.value,
                    )
                else:
                    status, confidence, reason = (
                        CallStatus.AMBIGUOUS.value, 0.25, "ts_js_super_call_ambiguous_base",
                    )

            elif receiver_kind == "simple_name" and receiver_name:
                rn = str(receiver_name)
                resolved_tuple = None
                # PVIZ-049 (PASS-64): the innermost visible binding of `rn`
                # decides whether it is a class, a local value, or neither
                # (then imports apply).
                cls_state, cls_owner = _visible_class(idx, rn, pos)

                # 2026-12-02: `util.f()` on a `namespace util` of this file, or of a namespace imported by name
                # (`import { util } from "./u"`): the declaration whose path is `util.f`
                ns_hit = None
                if cls_state == "none":
                    ns_file: Optional[str] = None
                    ns_prefix = rn
                    if rn not in idx.import_bindings:
                        ns_file = file_id
                    elif idx.import_bindings[rn].get("kind") == "named" and idx.import_bindings[rn].get("dst_file"):
                        ns_file = str(idx.import_bindings[rn]["dst_file"])
                        ns_prefix = str(idx.import_bindings[rn].get("imported") or rn)
                    ns_idx = file_index.get(ns_file) if ns_file else None
                    if ns_idx is not None:
                        # 2026-12-03 (review): only a namespace's member. A function nested in a function `X` has
                        # the same path shape (`X.f`) and is not what `X.f()` calls.
                        ns_entries = [e for e in ns_idx.decls.get((name, None), ())
                                      if e[3] == f"{ns_prefix}.{name}" and e[3] in ns_idx.ns_paths]
                        ns_entries = _arity_filter(ns_entries, arg_count) if len(ns_entries) > 1 else ns_entries
                        if len(ns_entries) == 1:
                            ns_hit = (CallStatus.RESOLVED_INTERNAL.value, 0.75, "ts_js_namespace_member_call",
                                      ns_file, make_symbol_id(ns_file, name=ns_entries[0][3]))
                        elif len(ns_entries) > 1:
                            ns_hit = (CallStatus.AMBIGUOUS.value, 0.3, "ts_js_overload_ambiguous_namespace_function",
                                      None, None)

                if ns_hit is not None:
                    resolved_tuple = ns_hit
                elif cls_state == "class" and cls_owner:
                    # PVIZ-064: `ClassName.m()` -> static members only.
                    resolved_tuple = _finish_member(
                        file_id, cls_owner, True, start_at_parent=False,
                        reason_direct="ts_js_same_file_class_qualified_call",
                        reason_inherited="ts_js_inherited_static_method_call",
                        reason_ambiguous="ts_js_overload_ambiguous_class_qualified_method",
                        reason_not_found="ts_js_class_static_member_not_found",
                        stop_status=CallStatus.UNRESOLVED.value,
                    )

                elif cls_state == "none" and rn in idx.import_bindings:
                    binding = idx.import_bindings[rn]
                    kind = binding.get("kind")
                    dst_file = binding.get("dst_file")

                    if kind == "cjs_namespace" or (
                        binding.get("cjs") and kind == "default" and dst_file is not None
                        and name in getattr(file_index.get(str(dst_file)), "cjs_named", {})
                    ):
                        # CR01-H: `X.m()` on `const X = require("./y")`: only a member
                        # y's module.exports evidence names is proven (strict lookup).
                        state, tf, tn = _lookup_export(file_index, str(dst_file), name, strict=True)
                        if state == "decl" and tf and tn:
                            resolved_tuple = _finish_remote(
                                tf, None, tn, "ts_js_commonjs_export_call",
                                "ts_js_overload_ambiguous_namespace_function",
                            )
                        elif state == "external":
                            resolved_tuple = (
                                CallStatus.EXTERNAL.value, 0.7, "ts_js_external_reexport_call", None, None,
                            )
                        elif kind == "cjs_namespace":
                            resolved_tuple = (
                                CallStatus.UNRESOLVED.value, 0.15, "ts_js_commonjs_member_not_proven", None, None,
                            )
                    elif kind == "namespace":
                        if dst_file is None:
                            resolved_tuple = (
                                CallStatus.EXTERNAL.value, 0.75, "ts_js_external_namespace_import_call",
                                None, None,
                            )
                        else:
                            # PVIZ-117 (PASS-64): `export * from` barrel. Fork patch 0132: one helper for every
                            # namespace member call (`_finish_namespace`, patch 0131).
                            resolved_tuple = _finish_namespace(str(dst_file), name, "ts_js_namespace_qualified_call")
                    elif kind in ("named", "default"):
                        if dst_file is None:
                            resolved_tuple = (
                                CallStatus.EXTERNAL.value, 0.75, "ts_js_external_import_qualified_call",
                                None, None,
                            )
                        else:
                            resolved_tuple = _imported_class_static(binding)
                            if resolved_tuple is None:
                                state, tf, _tn = _binding_target(file_index, binding)
                                if state == "namespace" and tf:
                                    # fork patch 0131: the namespace's own `export *` barrels are followed too
                                    resolved_tuple = _finish_namespace(tf, name, "ts_js_reexported_function_call")
                                elif state == "external":
                                    resolved_tuple = (
                                        CallStatus.EXTERNAL.value, 0.7, "ts_js_external_reexport_call", None, None,
                                    )
                                elif kind == "named":
                                    owner = str(binding.get("imported") or rn)
                                    resolved_tuple = _finish_remote(
                                        str(dst_file), owner, name,
                                        "ts_js_imported_class_static_or_member_call",
                                        "ts_js_overload_ambiguous_imported_class_method",
                                    )
                    # Default bindings with no proven class target: never
                    # resolved -- see docstring.

                if (
                    resolved_tuple is None and cls_state == "none" and rn not in idx.import_bindings
                    and rn in _JS_GLOBAL_OBJECTS and not _lexical_lookup(idx, rn, pos)
                ):
                    # CR01-J: `Array.isArray(..)` / `JSON.parse(..)` on an unbound global object.
                    resolved_tuple = (
                        CallStatus.EXTERNAL.value, 0.7, "ts_js_global_object_member_call", None, None,
                    )

                if resolved_tuple is not None:
                    status, confidence, reason, callee_file, callee_symbol = resolved_tuple
                else:
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.15, "ts_js_unknown_receiver_or_local_variable",
                    )
                    # PVIZ-071 (PASS-21): `rn` is not a known import binding
                    # or same-file class -- it may be a local variable
                    # statically bound (within this callable's own body
                    # only, by `_collect_receiver_binds`) to the result of
                    # a canonical, already-proven producer call. Resolve
                    # via the indexed join ONLY -- never a second,
                    # independent producer guess.
                    bkey = (caller_name, caller_owner_class, line_int or 0, rn, name)
                    bind = receiver_bind_index.get(file_id, {}).get(bkey)
                    bind_pos = _int_or_none(bind.get("pos")) if bind is not None else None
                    if bind is None:
                        # `const x = new C(..)` in any scope -- the receiver binds above cover named callables only
                        _made = _constructed_local_member(file_index, file_id, idx, rn, pos, name, arg_count)
                        if _made is not None:
                            status, confidence, reason, callee_file, callee_symbol = _made
                    if bind is not None and bind.get("constructed_type"):
                        # PVIZ-064 (PASS-34): `const x = new C(); x.m()` --
                        # the local's runtime class is exactly C, resolved
                        # through the same same-file/import identity rules
                        # as producer types; instance members only.
                        resolved_type = _resolve_ts_js_producer_type(
                            index=file_index, file_id=file_id,
                            hint={"type_simple": bind.get("constructed_type"), "qualifier": bind.get("constructed_qualifier"), "pos": bind_pos},
                        )
                        if resolved_type is not None:
                            outcome, hit_file, hit_owner, _depth, _why = _lookup_class_member(
                                file_index, resolved_type[0], resolved_type[1], name, arg_count, False,
                            )
                            if outcome == "resolved" and hit_file is not None and hit_owner is not None:
                                status, confidence, reason = (
                                    CallStatus.RESOLVED_INTERNAL.value, 0.8,
                                    "ts_js_constructed_receiver_call",
                                )
                                callee_file = hit_file
                                callee_symbol = make_symbol_id(hit_file, name=ts_js_member_name(hit_owner, name, False))
                        else:
                            # `const reply = new Reply(..); reply.send()` with `function Reply () {..}` and
                            # `Reply.prototype.send = function (..) {..}`: a constructor FUNCTION's prototype member
                            hit = _constructor_prototype_member(
                                file_index, file_id, str(bind.get("constructed_type")), bind_pos, name,
                            )
                            if hit is not None:
                                status, confidence, reason = (
                                    CallStatus.RESOLVED_INTERNAL.value, 0.75,
                                    "ts_js_constructed_prototype_member_call",
                                )
                                callee_file, callee_symbol = hit[0], make_symbol_id(hit[0], name=hit[1])
                    elif bind is not None:
                        prod_qualifier = bind.get("producer_qualifier")
                        prod_qualifier = str(prod_qualifier) if prod_qualifier else None
                        prod_method = str(bind.get("producer_method") or "")
                        if prod_method:
                            candidates = _producer_call_targets(
                                file_index, idx, file_id, prod_qualifier, prod_method, bind_pos,
                            )
                            for owner_file_id, owner_class, resolved_method in candidates:
                                resolved_type = producers.produced((owner_file_id, owner_class, resolved_method))
                                if resolved_type is None:
                                    continue
                                if not _is_static_member(file_index, owner_file_id, owner_class, resolved_method):
                                    continue
                                produced_file, produced_class = resolved_type
                                if file_index.get(produced_file) is None:
                                    continue
                                # PVIZ-064 (PASS-34): a produced value is an
                                # instance -> instance members only, own
                                # class first then the proven chain.
                                outcome, hit_file, hit_owner, _depth, _why = _lookup_class_member(
                                    file_index, produced_file, produced_class, name, arg_count, False,
                                )
                                if outcome == "resolved" and hit_file is not None and hit_owner is not None:
                                    # PVIZ-207 (PASS-75): a chained producer
                                    # keeps its own provenance label.
                                    chained = (owner_file_id, owner_class, resolved_method) in producers.chains
                                    status, confidence, reason = (
                                        CallStatus.RESOLVED_INTERNAL.value, 0.75 if chained else 0.8,
                                        "ts_js_chained_factory_receiver_call" if chained else "ts_js_factory_receiver_call",
                                    )
                                    callee_file = hit_file
                                    callee_symbol = make_symbol_id(
                                        hit_file, name=ts_js_member_name(hit_owner, name, False),
                                    )
                                break
                    if callee_symbol is None and bind is None:
                        # PVIZ-241 (PASS-92): the innermost binding of `rn`
                        # is a parameter / declarator declared with an
                        # internal interface type.
                        binding_entries = _lexical_lookup(idx, rn, pos)
                        if (
                            len(binding_entries) == 1 and binding_entries[0][0] == _LEX_BINDING
                            and isinstance(binding_entries[0][1], Mapping)
                        ):
                            dispatched = iface_dispatch.outcome(file_id, binding_entries[0][1], name, arg_count)
                            if dispatched is not None:
                                (status, confidence, reason, callee_file, callee_symbol), possible = dispatched
                    if (
                        declared is not None and callee_symbol is None and bind is None and possible is None
                        and reason == "ts_js_unknown_receiver_or_local_variable"
                    ):
                        # PVIZ-259 (pass F03): a parameter / declarator declared
                        # with an internal CLASS type, or a module-scope typed
                        # declarator (class or interface type).
                        binding_entries = _lexical_lookup(idx, rn, pos)
                        got = None
                        if len(binding_entries) == 1 and binding_entries[0][0] == _LEX_BINDING \
                                and isinstance(binding_entries[0][1], Mapping):
                            got = declared.outcome(file_id, binding_entries[0][1], name, arg_count, interfaces=False)
                        elif not binding_entries:
                            mspec = declared.module_binding(file_id, rn)
                            if mspec is not None:
                                got = declared.outcome(file_id, mspec, name, arg_count, interfaces=True,
                                                       module_scope=True)
                        if got is not None:
                            (status, confidence, reason, callee_file, callee_symbol), possible = got
                    if (
                        callee_symbol is None and possible is None and status == CallStatus.UNRESOLVED.value
                        and reason == "ts_js_unknown_receiver_or_local_variable"
                    ):
                        # accuracy overhaul (TS): the receiver is declared with one of TypeScript's own lib types (`ctx:
                        # CanvasRenderingContext2D`, `parts: string[]`, `const seen = new Set()`) and that type declares the
                        # member: the runtime's method, not the repository's
                        lib = _binding_lib_type(file_index, file_id, idx, rn, pos) or _global_lib_type(idx, rn, pos)
                        if lib is not None and _lib_type_has(lib, name):
                            status, confidence, reason = CallStatus.EXTERNAL.value, 0.65, "ts_js_declared_lib_type_call"

            else:
                status, confidence, reason = (
                    CallStatus.UNRESOLVED.value, 0.1, "ts_js_complex_receiver_expression",
                )
                tm = rec.get("this_member")
                if declared is not None and tm and caller_owner_class and not this_rebound and not caller_is_static:
                    # PVIZ-259 (pass F03): `this.x.m()` with `x` a declared-type
                    # field / constructor parameter property of the caller's class.
                    mspec = declared.member_type(file_id, caller_owner_class, str(tm))
                    got = declared.outcome(file_id, mspec, name, arg_count, interfaces=True, member=True) \
                        if mspec is not None else None
                    if got is not None:
                        (status, confidence, reason, callee_file, callee_symbol), possible = got
                        receiver = f"this.{tm}"
                rpath = rec.get("receiver_path")
                if (
                    callee_symbol is None and isinstance(rpath, (list, tuple)) and len(rpath) >= 2
                    and all(isinstance(x, str) and x for x in rpath)
                ):
                    # Fork patch 0131: `z.core.util.f()`. The root is an import binding nothing shadows; every
                    # further name must be a namespace that the module before it exports (`export * as util from`,
                    # `import * as util` + `export { util }`). Anything else on the path keeps the old answer.
                    root = rpath[0]
                    got_ns = None
                    if _visible_class(idx, root, pos)[0] == "none" and root in idx.import_bindings:
                        state, ns_file, _n = _binding_target(file_index, idx.import_bindings[root])
                        for seg in rpath[1:]:
                            if state != "namespace" or not ns_file:
                                break
                            state, ns_file, _n = _lookup_export(file_index, ns_file, seg, strict=True)
                        if state == "namespace" and ns_file:
                            got_ns = _finish_namespace(ns_file, name, "ts_js_namespace_path_call")
                        elif state == "external":
                            got_ns = (CallStatus.EXTERNAL.value, 0.7, "ts_js_external_namespace_path_call", None, None)
                    if got_ns is not None and got_ns[0] != CallStatus.UNRESOLVED.value:
                        status, confidence, reason, callee_file, callee_symbol = got_ns
                        if reason == "ts_js_reexported_function_call":
                            reason = "ts_js_namespace_path_call"
                        receiver = ".".join(rpath)

            if pos is not None:  # fork patch 0139
                call_outcomes[(file_id, pos, name)] = (status, reason, callee_symbol)
                # test-runner context: the name the receiver chain starts at (`t` in `t.plan()`, `t.assert.ok()`),
                # or the called name itself for a bare call (`done()`)
                _path = rec.get("receiver_path")
                if receiver_kind == "simple_name" and receiver_name:
                    _rootname: Optional[str] = str(receiver_name)
                elif receiver_kind == "other" and isinstance(_path, list) and _path:
                    _rootname = str(_path[0])
                else:
                    _rootname = None
                call_at[(file_id, pos)] = (len(out), name, _rootname)
                if status == CallStatus.UNRESOLVED.value and receiver_kind == "simple_name" and receiver_name:
                    aug_pending.append((len(out), file_id, str(receiver_name), pos, name))
                elif status == CallStatus.UNRESOLVED.value and receiver_kind == "other" and isinstance(_path, list) \
                        and len(_path) == 2 and all(isinstance(x, str) and x for x in _path):
                    aug_path_pending.append((len(out), file_id, str(_path[0]), str(_path[1]), pos, name))
                # accuracy overhaul: a parameter call (DYNAMIC) is still offered to the runner / framework passes
                if status in (CallStatus.UNRESOLVED.value, CallStatus.DYNAMIC.value):
                    _bound = _rootname if _rootname is not None else (name if receiver_kind == "none" else None)
                    _host = _callback_param_host(idx, _bound, pos) if _bound else None
                    if _host is not None:
                        param_pending.append((len(out), file_id, _host))
                        if receiver_kind in ("none", "simple_name"):
                            fw_pending.append((len(out), file_id, str(_bound), pos, name, receiver_kind == "none"))
                _root = rec.get("receiver_root")
                if isinstance(_root, Mapping) and status == CallStatus.UNRESOLVED.value:
                    root_pending.append((len(out), (file_id, _int_or_none(_root.get("pos")), str(_root.get("name") or ""))))
                    lib_chain_pending.append((
                        len(out), (file_id, _int_or_none(_root.get("pos")), str(_root.get("name") or "")),
                        [str(x) for x in (_root.get("steps") if isinstance(_root.get("steps"), list) else [])], name,
                    ))
                    if isinstance(_root.get("steps"), list):
                        fw_chain_pending.append((
                            len(out), (file_id, _int_or_none(_root.get("pos")), str(_root.get("name") or "")),
                            [str(s) for s in _root["steps"]], name,
                        ))
                if status == CallStatus.UNRESOLVED.value:  # fork patch 0141
                    _chain = None
                    if reason == "ts_js_complex_receiver_expression":
                        _chain = _root if isinstance(_root, Mapping) and "steps" in _root else None
                    elif reason == "ts_js_unknown_receiver_or_local_variable" and receiver_kind == "simple_name" \
                            and receiver_name:
                        _chain = _const_call_chain(idx, str(receiver_name), pos)
                        _lscope = _innermost_binding_scope(idx, str(receiver_name), pos)
                        _lroot = idx.lib_roots.get((_lscope, str(receiver_name))) if _lscope is not None else None
                        if _lroot is not None:
                            # accuracy overhaul L2: the local holds what a call returned (`await fetch(u)`)
                            lib_chain_pending.append((len(out), (file_id, _lroot[0], _lroot[1]), [], name))
                        if _chain is not None and _int_or_none(_chain.get("pos")) is not None and _chain.get("name"):
                            # `const res = await fetch(u); res.json()`: the local holds what that call chain returned,
                            # so patch 0139's library-root rule applies to it as to `(await fetch(u)).json()`
                            root_pending.append((len(out), (file_id, _int_or_none(_chain.get("pos")), str(_chain["name"]))))
                            lib_chain_pending.append((
                                len(out), (file_id, _int_or_none(_chain.get("pos")), str(_chain["name"])),
                                [str(x) for x in (_chain.get("steps") if isinstance(_chain.get("steps"), list) else [])], name,
                            ))
                    if _chain is not None:
                        typed_pending.append((len(out), file_id, _chain, name, arg_count))
            out.append(
                ResolvedCall(
                    language="typescript_javascript",
                    caller_file=file_id,
                    caller_symbol=caller_symbol,
                    status=status,
                    confidence=confidence,
                    reason=reason,
                    callee_file=callee_file,
                    callee_symbol=callee_symbol,
                    line=line_int,
                    receiver=receiver,
                    callee_name=callee_name,
                    possible_callee_symbols=possible,
                    dynamic_kind=_TS_DYNAMIC_REASONS.get(reason) if status == CallStatus.DYNAMIC.value else None,
                )
            )

    # Fork patch 0141: `make().run()`, `const x = make().with(1); x.run()`. The receiver is what a resolved internal
    # call returned, and that function DECLARES its return type: the call is dispatched on the declared type exactly
    # as for a parameter declared with it (one declaration -> the edge, the declared target; subclass overrides ->
    # AMBIGUOUS with them as possibles; an interface -> AMBIGUOUS interface dispatch). Runs after every file, since
    # the root call of a chain is recorded after the call that uses it.
    if typed_pending:
        _typed = declared if declared is not None else _DeclaredTypes(file_index, iface_dispatch, {})
        # Fork patch 0143: symbol -> producer key, for declarations that carry no return annotation
        _producer_keys = {sym: key for key, sym in producers.symbols.items()}

        def _produced(decl_file: str, path: str) -> Optional[Tuple[str, str]]:
            key = _producer_keys.get(make_symbol_id(decl_file, name=path))
            got = producers.produced(key) if key is not None else None
            return got if got is not None and file_index.get(got[0]) is not None else None

        for at, tfile, chain, tname, targs in typed_pending:
            c = out[at]
            if c.status != CallStatus.UNRESOLVED.value:
                continue
            hit = _call_chain_type(file_index, iface_dispatch, call_outcomes, tfile, chain, _produced)
            if hit is None:
                member = _factory_object_member(file_index, call_outcomes, tfile, chain, tname)  # fork patch 0145
                if member == _LIBRARY_MEMBER:
                    c.status, c.confidence, c.reason = (
                        CallStatus.EXTERNAL.value, 0.6, "ts_js_object_factory_library_member_call",
                    )
                    c.possible_callee_symbols = None
                elif member is not None:
                    c.status, c.confidence, c.reason = (
                        CallStatus.RESOLVED_INTERNAL.value, 0.7, "ts_js_object_factory_member_call",
                    )
                    c.callee_file, c.callee_symbol = member[0], make_symbol_id(member[0], name=member[1])
                    c.possible_callee_symbols = None
                continue
            got = iface_dispatch.outcome_hit(hit, tname, targs) if iface_dispatch.is_interface(hit) \
                else _typed.class_outcome_hit(hit, tname, targs)
            if got is None or got[0][2] not in _RETURN_TYPE_REASONS:
                continue  # also: a member the interface does not declare keeps the old answer
            (c.status, c.confidence, _rs, c.callee_file, c.callee_symbol), c.possible_callee_symbols = got
            c.reason = _RETURN_TYPE_REASONS[_rs]

    # Module augmentation: `declare module 'fastify' { interface FastifyInstance { login: typeof login } }`. A call
    # `app.login(..)` whose receiver is DECLARED with that package's interface (`let app: FastifyInstance`, the type
    # imported from 'fastify') calls the ONE repository function the augmentations name for the member. A member
    # whose augmentations name different values, or a value that is not one function of the repository, decides
    # nothing.
    def _apply_aug_call(at: int, pkg: str, iface: str, member: str) -> bool:
        """`x.member(..)` with x proven a `pkg` `iface`: the function (or library value) the augmentations name."""
        targets = _aug_targets.get((pkg, iface, member)) or set()
        if len(targets) != 1 or None in targets:
            return False
        tf, tn = next(iter(targets))
        c = out[at]
        c.possible_callee_symbols = None
        if (tf, tn) == _LIBRARY_MEMBER:
            c.status, c.confidence, c.reason = (
                CallStatus.EXTERNAL.value, 0.7, "ts_js_augmented_module_library_member_call",
            )
            return True
        c.status, c.confidence, c.reason = CallStatus.RESOLVED_INTERNAL.value, 0.75, "ts_js_augmented_module_member_call"
        c.callee_file, c.callee_symbol = tf, make_symbol_id(tf, name=tn)
        return True

    def _apply_aug_value_call(at: int, pkg: str, iface: str, key: str, member: str) -> bool:
        """`x.key.member(..)` / `const { key } = x; key.member(..)` with x proven a `pkg` `iface`: a function of the
        value the augmentations give `key` -- a module object (`typeof passwordManager`), the object a function
        returns (`ReturnType<typeof createRepository>`), or a package's type (a library value)."""
        vals = _aug_values.get((pkg, iface, key)) or set()
        if len(vals) != 1:
            return False
        afid, how, val = next(iter(vals))
        afx = file_index.get(afid)
        hit: Optional[Tuple[str, str]] = None
        if afx is None or not val:
            return False
        if how == "type":
            tb = afx.import_bindings.get(val)
            hit = _LIBRARY_MEMBER if tb and tb.get("dst_file") is None and tb.get("spec") else None
        elif how == "typeof" and val not in afx.import_bindings:
            spec = (afx.object_consts.get(val) or {}).get(member)
            hit = _member_spec_target(file_index, afid, spec) if isinstance(spec, Mapping) else None
        elif how == "returns" and val not in afx.import_bindings:
            fns = [d for d in afx.decls.get((val, None), ()) if d[3] == val and d[4] is None]
            if len(fns) == 1:
                got = _factory_symbol_member(file_index, make_symbol_id(afid, name=val), member)
                hit = got if got is not None and got != _LIBRARY_MEMBER else None
        if hit is None:
            return False
        c = out[at]
        c.possible_callee_symbols = None
        if hit == _LIBRARY_MEMBER:
            c.status, c.confidence, c.reason = (
                CallStatus.EXTERNAL.value, 0.7, "ts_js_augmented_module_library_member_call",
            )
            return True
        c.status, c.confidence, c.reason = (
            CallStatus.RESOLVED_INTERNAL.value, 0.7, "ts_js_augmented_module_value_member_call",
        )
        c.callee_file, c.callee_symbol = hit[0], make_symbol_id(hit[0], name=hit[1])
        return True

    _aug_targets: Dict[Tuple[str, str, str], set] = {}  # member called directly -> {(file, function) | None}
    _aug_values: Dict[Tuple[str, str, str], set] = {}   # member as a value -> {(augmenting file, how, name)}
    if aug_pending and any(fx.augments for fx in file_index.values()):
        for _afid in sorted(file_index):
            _afx = file_index[_afid]
            for (_spec, _iface), _mems in _afx.augments.items():
                for _mem, _tagged in _mems.items():
                    _hit: Optional[Tuple[str, str]] = None
                    _how, _, _val = _tagged.partition(":")
                    _aug_values.setdefault((_spec, _iface, _mem), set()).add((_afid, _how, _val))
                    if _how == "returns":
                        pass  # what the function returns is not callable as far as we know
                    elif _how == "type":
                        # `knex: Knex` with `Knex` imported from a package the repository does not provide
                        _tb = _afx.import_bindings.get(_val)
                        _hit = _LIBRARY_MEMBER if _tb and _tb.get("dst_file") is None and _tb.get("spec") else None
                    elif _val and not _afx.import_bindings.get(_val):
                        _fns = [d for d in _afx.decls.get((_val, None), ()) if d[3] == _val]
                        _hit = (_afid, _val) if len(_fns) == 1 else None
                    elif _val:
                        _st, _tf, _tn = _binding_target(file_index, _afx.import_bindings[_val])
                        _hit = (str(_tf), str(_tn)) if _st == "decl" and _tf and _tn else None
                    _aug_targets.setdefault((_spec, _iface, _mem), set()).add(_hit)
        for at, fid, rn, at_pos, member in aug_pending:
            c = out[at]
            if c.status != CallStatus.UNRESOLVED.value:
                continue
            fidx = file_index[fid]
            entries = _lexical_lookup(fidx, rn, at_pos)
            tspec: Any = None
            if len(entries) == 1 and entries[0][0] == _LEX_BINDING:
                tspec = entries[0][1]
            elif not entries and declared is not None:
                tspec = declared.module_binding(fid, rn)
            if not isinstance(tspec, Mapping) or tspec.get("kind") != "identifier" or not tspec.get("name"):
                continue
            imp = fidx.import_bindings.get(str(tspec["name"]))
            if not imp or imp.get("dst_file") is not None or imp.get("kind") != "named" or not imp.get("spec"):
                continue
            _apply_aug_call(at, str(imp["spec"]), str(imp.get("imported") or tspec["name"]), member)

    # Fork patch 0108 (CALLGRAPH-02): a call whose receiver type is merely unknown and whose name no file of the repository
    # declares (functions, methods, classes, class/interface members, object-literal keys and methods, `x.name = ...`
    # writes, import/export bindings) can only reach a builtin or a library (`list.push(x)`, `res.setHeader(..)`). Sound
    # only while the name universe is complete: off when any file's evidence is missing or creates properties under
    # names it cannot read (computed keys, `obj[expr] = ...`).
    if declared_names_by_file is not None:
        universe_complete = all(
            fid in declared_names_by_file and not declared_names_by_file[fid].get("dynamic")
            for fid in calls_by_file
        )
        # Fork patch 0139: the READABLE names are known whenever every file's evidence exists; files that create
        # properties under unreadable names only make the universe incomplete for receivers that may be repository
        # objects.
        names_readable = all(
            fid in declared_names_by_file and not declared_names_by_file[fid].get("failed")
            for fid in calls_by_file
        )
        if names_readable:
            declared_names: set = set()
            for fidx in file_index.values():
                declared_names.update(n for n, _owner in fidx.decls)
                declared_names.update(fidx.lexical)
                declared_names.update(fidx.classes)
                declared_names.update(fidx.import_bindings)
                for member_names in fidx.members.values():
                    declared_names.update(member_names)
            computed_idents: set = set()
            for rec in declared_names_by_file.values():
                declared_names.update(rec.get("names") or ())
                computed_idents.update(rec.get("computed_idents") or ())
            # `class A { [GET]() {} }` with `const GET = "get"`: the key's string value is a declared name
            for lits in (const_literals_by_file or {}).values():
                for lit in lits:
                    if lit.get("name") in computed_idents and lit.get("value"):
                        declared_names.add(str(lit["value"]))
            for c in out if universe_complete else ():
                if (
                    c.status == CallStatus.UNRESOLVED.value
                    and c.reason in ("ts_js_unknown_receiver_or_local_variable", "ts_js_complex_receiver_expression")
                    and c.callee_name and c.callee_name not in declared_names
                ):
                    c.status, c.confidence, c.reason = CallStatus.EXTERNAL.value, 0.6, "ts_js_method_not_declared_in_repository"
                    c.possible_callee_symbols = None
            # Fork patch 0139: `expect(x).not.toBe(y)`, `request(app).get('/').expect(200)`. The receiver is what a
            # call of an imported LIBRARY function returned (or a member / call result reached from it), so the
            # object comes from the library, not from a file that defines properties dynamically; a method name no
            # readable declaration of the repository carries is the library's. A name the repository does declare
            # keeps the old answer (the library may hand back a repository object).
            # Fork patch 0144: `describe(..)`, `it(..)`, `require(..)`, jest's `expect(..)`. An unqualified call of
            # a name that NOTHING in the repository binds -- no function, class, import, parameter or variable of
            # any file, no property or export of that name (a `global.x = ..` write) -- can only be a global the
            # runtime or the test runner provides. Needs every file's variable names (`variables`).
            variables_known = all("variables" in rec for rec in declared_names_by_file.values())
            bound_names: set = set(declared_names)
            for rec in declared_names_by_file.values():
                bound_names.update(rec.get("variables") or ())

            def _undeclared_global(reason: str, called: Optional[str]) -> bool:
                return bool(
                    variables_known and reason == "ts_js_unresolved_unqualified_call" and called
                    and called not in bound_names
                )

            for c in out:
                if c.status == CallStatus.UNRESOLVED.value and not c.receiver \
                        and _undeclared_global(c.reason, c.callee_name):
                    c.status, c.confidence, c.reason = CallStatus.EXTERNAL.value, 0.6, "ts_js_undeclared_global_call"
                    c.possible_callee_symbols = None
            for at, root_key in root_pending if not universe_complete else ():
                c = out[at]
                root = call_outcomes.get(root_key)
                if (
                    root is not None and (
                        (root[0] == CallStatus.EXTERNAL.value and root[1] in _EXTERNAL_IMPORT_CALL_REASONS)
                        or (root[0] == CallStatus.UNRESOLVED.value and _undeclared_global(root[1], root_key[2]))
                    )
                    and c.status == CallStatus.UNRESOLVED.value
                    and c.reason in ("ts_js_complex_receiver_expression", "ts_js_unknown_receiver_or_local_variable")
                    and c.callee_name and c.callee_name not in declared_names
                ):
                    c.status, c.confidence, c.reason = (
                        CallStatus.EXTERNAL.value, 0.6, "ts_js_external_call_result_method_not_declared_in_repository",
                    )
                    c.possible_callee_symbols = None

    # accuracy overhaul L2: a chain rooted at a call of a LIBRARY whose API the pack lists (`request(app).get(u).set(h)
    # .expect(200)` on supertest, `const res = await fetch(u); res.json()` on the web platform's fetch). Every link is a
    # member of the object the library returned, so a link the pack names is the library's even where the repository
    # declares a method of that name (Express: `get`, `set`, `send`; Fastify: `json`, `text`) -- the case patch 0139
    # leaves alone because "the library may hand back a repository object".
    by_spec, by_global = _library_pack()
    if by_spec or by_global:
        for at, root_key, links, member in lib_chain_pending:
            c = out[at]
            if c.status != CallStatus.UNRESOLVED.value or c.reason not in (
                "ts_js_complex_receiver_expression", "ts_js_unknown_receiver_or_local_variable",
            ):
                continue
            root = call_outcomes.get(root_key)
            if root is None:
                continue
            names: Optional[frozenset] = None
            if root[0] == CallStatus.EXTERNAL.value and root[1] in _EXTERNAL_IMPORT_CALL_REASONS:
                fidx = file_index.get(root_key[0])
                spec = str(((fidx.import_bindings.get(root_key[2]) if fidx else None) or {}).get("spec") or "")
                names = by_spec.get(spec)
            else:
                # the root's answer may have been settled by a later pass (a global builtin / undeclared global): ask `out`
                at_root = call_at.get((root_key[0], root_key[1])) if root_key[1] is not None else None
                rc = out[at_root[0]] if at_root is not None else None
                if rc is not None and rc.status == CallStatus.EXTERNAL.value and rc.reason in (
                    "ts_js_undeclared_global_call", "ts_js_global_builtin_call",
                ):
                    names = by_global.get(root_key[2])
            if names is not None and member in names and all(x in names for x in links):
                c.status, c.confidence, c.reason = CallStatus.EXTERNAL.value, 0.65, "ts_js_library_chain_api_call"
                c.possible_callee_symbols = None

    # Test-runner context: `test('x', async t => { t.plan(1); t.assert.ok(v) })`, mocha's
    # `it('x', function (done) { .. done() })`. A parameter of a function passed directly to a test-runner call
    # holds what the RUNNER hands in (its test context, its `done` callback), never a repository object, so a call
    # on or of it reaches the runner: EXTERNAL. A runner call is one of the runner's own names, called bare and
    # bound to an import of a test-runner module or to a runner global nothing declares (patch 0144), a modifier of
    # such an import (`test.only(..)`), or called on another runner context (`t.test(..)`, `t.after(..)`), which
    # needs the passes to repeat. Other library callbacks are left alone: `_.map(users, u => u.save())` hands the
    # callback repository objects. `test.each(table)(name, (a, b) => ..)` has no host (its params are table data).
    runner_context: set = set()
    for _round in range(8):
        changed = False
        for at, fid, (hpos, hname) in param_pending:
            # accuracy overhaul: a parameter call is DYNAMIC by default; the runner's own callback is more specific
            if at in runner_context or out[at].status not in (CallStatus.UNRESOLVED.value, CallStatus.DYNAMIC.value):
                continue
            host = call_at.get((fid, hpos))
            if host is None or host[1] != hname:
                continue
            h_at, h_name, h_root = host
            hc = out[h_at]
            fidx = file_index.get(fid)
            if h_root is None:
                spec = str(((fidx.import_bindings.get(h_name) if fidx else None) or {}).get("spec") or "")
                if not spec and fidx is not None and hc.reason == "ts_js_external_import_member_alias_call":
                    spec = _external_member_alias_spec(fidx, h_name)  # `const test = t.test`
                runner = h_name in _TEST_RUNNER_NAMES and hc.status == CallStatus.EXTERNAL.value and (
                    (hc.reason in _EXTERNAL_IMPORT_CALL_REASONS and spec in _TEST_RUNNER_MODULES)
                    or hc.reason == "ts_js_undeclared_global_call"
                )
            elif h_at in runner_context:
                runner = h_name in _TEST_RUNNER_NAMES or h_name in _TEST_RUNNER_MODIFIERS
            else:
                spec = str(((fidx.import_bindings.get(h_root) if fidx else None) or {}).get("spec") or "")
                runner = (
                    h_root in _TEST_RUNNER_NAMES and h_name in _TEST_RUNNER_MODIFIERS
                    and hc.status == CallStatus.EXTERNAL.value and spec in _TEST_RUNNER_MODULES
                )
            if runner:
                c = out[at]
                c.status, c.confidence, c.reason = CallStatus.EXTERNAL.value, 0.7, "ts_js_test_runner_context_call"
                c.possible_callee_symbols = None
                c.dynamic_kind = None
                runner_context.add(at)
                changed = True
        if not changed:
            break

    # Framework handler model (see _FRAMEWORKS): calls on / of the parameters of a handler passed to a proven
    # framework instance. In the framework's own repository a member resolves to the ONE function the role's object
    # stores under the name (an app's decorations are stored nowhere there and stay UNRESOLVED); analyzing an app,
    # a documented member of the role is the package's (EXTERNAL). Chains `res.status(404).json(..)` follow methods
    # that return their receiver.
    def _fw_instance(fid: str, nm: str, at_pos: Optional[int], depth: int) -> Optional[Tuple[str, str]]:
        """(framework, "internal" | "external") when `nm` at `at_pos` holds a framework instance."""
        fidx = file_index.get(fid)
        if fidx is None or depth > 6:
            return None
        chain = _const_call_chain(fidx, nm, at_pos)
        if chain is not None:
            if chain.get("steps") != []:
                return None
            root = call_outcomes.get((fid, _int_or_none(chain.get("pos")), str(chain.get("name") or "")))
            if root is None:
                return None
            for fw, model in _FRAMEWORKS.items():
                if root[0] == CallStatus.RESOLVED_INTERNAL.value and root[2] == model["factory"]:
                    return fw, "internal"
                spec = str((fidx.import_bindings.get(str(chain.get("name"))) or {}).get("spec") or "")
                if root[0] == CallStatus.EXTERNAL.value and root[1] in _EXTERNAL_IMPORT_CALL_REASONS \
                        and spec == model["package"]:
                    return fw, "external"
            return None
        got = _fw_value_role(fid, nm, at_pos, depth + 1)
        return (got[0], got[1]) if got is not None and got[2] == "instance" else None

    _fw_home_cache: Dict[str, bool] = {}

    def _fw_mode(fw: str) -> str:
        """"internal" when the repository IS the framework (its factory is declared here), else "external"."""
        if fw not in _fw_home_cache:
            ffile, fpath = str(_FRAMEWORKS[fw]["factory"]).split("#", 1)
            fx = file_index.get(ffile)
            _fw_home_cache[fw] = fx is not None and any(d[3] == fpath for d in fx.decls.get((fpath, None), ()))
        return "internal" if _fw_home_cache[fw] else "external"

    def _fw_value_role(fid: str, nm: str, at_pos: Optional[int], depth: int) -> Optional[Tuple[str, str, str]]:
        """(framework, mode, role) of what `nm` holds at `at_pos`, as an app sees it or by handler position:
        declared with the package's interface (`app: FastifyInstance`), the first parameter of a function passed to
        the plugin wrapper (`fp(async (fastify) => ..)`) or held by a constant of a plugin type, or a handler
        parameter of a proven instance."""
        fidx = file_index.get(fid)
        if fidx is None or depth > 6:
            return None
        entries = _lexical_lookup(fidx, nm, at_pos)
        tspec: Any = entries[0][1] if len(entries) == 1 and entries[0][0] == _LEX_BINDING else None
        if not entries and declared is not None:
            tspec = declared.module_binding(fid, nm)
        if isinstance(tspec, Mapping) and tspec.get("kind") == "identifier" and tspec.get("name"):
            imp = fidx.import_bindings.get(str(tspec["name"])) or {}
            for fw, model in _FRAMEWORKS.items():
                ifaces = model.get("interfaces") or {}
                if imp.get("dst_file") is None and imp.get("spec") == model["package"]:
                    role = next((r for r, i in ifaces.items() if i == str(imp.get("imported") or tspec["name"])), None)
                    if role:
                        return fw, _fw_mode(fw), role
            return None
        scope = _innermost_binding_scope(fidx, nm, at_pos)
        ftype = fidx.fn_type_params.get((scope, nm)) if scope is not None else None
        if ftype is not None:
            imp = fidx.import_bindings.get(ftype[0]) or {}
            spec = str(imp.get("spec") or "")
            for fw, model in _FRAMEWORKS.items():
                prefix = model.get("plugin_type_prefix")
                if prefix and ftype[1] == 0 and ftype[0].startswith(prefix) and imp.get("dst_file") is None \
                        and (spec == model["package"] or spec.startswith(f"@{model['package']}/")):
                    return fw, _fw_mode(fw), "instance"
            return None
        return _fw_param_role(fid, nm, at_pos, depth)

    def _fw_param_role(fid: str, nm: str, at_pos: Optional[int], depth: int) -> Optional[Tuple[str, str, str]]:
        """(framework, mode, role) when `nm` at `at_pos` is a parameter of a handler of a framework instance."""
        fidx = file_index.get(fid)
        scope = _innermost_binding_scope(fidx, nm, at_pos) if fidx is not None else None
        if scope is None:
            return None
        slot = fidx.callback_slots.get((scope, nm))
        hostp = fidx.callback_params.get((scope, nm))
        host = call_at.get((fid, hostp[0])) if hostp is not None else None
        if slot is not None and host is not None and host[1] == hostp[1] and host[2] is None \
                and slot[0] == 0 and slot[2] == 0:
            # `fp(async (fastify) => ..)`: the plugin wrapper's function gets an instance first
            spec = str((fidx.import_bindings.get(host[1]) or {}).get("spec") or "")
            for fw, model in _FRAMEWORKS.items():
                if model.get("plugin_wrapper") and spec == model["plugin_wrapper"] \
                        and (fidx.import_bindings.get(host[1]) or {}).get("dst_file") is None:
                    return fw, _fw_mode(fw), "instance"
            return None
        if slot is None or host is None or host[1] != hostp[1] or host[2] is None or out[host[0]].receiver != host[2]:
            return None
        inst = _fw_instance(fid, host[2], hostp[0], depth)
        role = _handler_param_role(inst[0], host[1], slot) if inst is not None else None
        return (inst[0], inst[1], role) if role else None

    def _fw_member(fw: str, mode: str, role: str, member: str) -> Optional[Tuple[str, Optional[str], Optional[str], bool]]:
        """(reason, callee file, callee path, returns its receiver) for `member` of a role object; None: no answer."""
        model = _FRAMEWORKS[fw]
        if mode == "external":
            if member in model["api"].get(role, ()):
                return "ts_js_framework_handler_param_api_call", None, None, member in model["chain"]
            return None
        if role == "instance":
            hit = _factory_symbol_member(file_index, model["factory"], member)
            if hit is None or hit == _LIBRARY_MEMBER:
                return None
            return "ts_js_framework_handler_param_member_call", hit[0], hit[1], False
        obj = model["objects"].get(role)
        oidx = file_index.get(obj[0]) if obj is not None else None
        fn = oidx.member_fns.get((obj[1], member)) if oidx is not None else None
        if fn is None and oidx is not None and (obj[1], member) not in oidx.member_fns \
                and member in model.get("base", {}).get(role, ()):
            return "ts_js_framework_handler_param_node_member_call", None, None, False
        if not fn or len([d for d in oidx.decls.get((fn, None), ()) if d[3] == fn]) != 1:
            return None
        return "ts_js_framework_handler_param_member_call", obj[0], fn, fn in oidx.this_returning

    fw_receivers: Dict[Tuple[str, Optional[int], str], Tuple[str, str, str]] = {}  # call -> the role object it returned

    def _fw_apply(at: int, key: Tuple[str, Optional[int], str], fw: str, mode: str, role: str, member: str) -> None:
        got = _fw_member(fw, mode, role, member)
        if got is None:
            return
        reason, cfile, cpath, returns_self = got
        c = out[at]
        if cfile is not None and cpath is not None:
            c.status, c.confidence = CallStatus.RESOLVED_INTERNAL.value, 0.7
            c.callee_file, c.callee_symbol = cfile, make_symbol_id(cfile, name=cpath)
        else:
            c.status, c.confidence = CallStatus.EXTERNAL.value, 0.7
        c.reason, c.possible_callee_symbols = reason, None
        c.dynamic_kind = None
        call_outcomes[key] = (c.status, c.reason, c.callee_symbol)
        if returns_self:
            fw_receivers[key] = (fw, mode, role)

    for at, fid, bound, at_pos, member, bare in fw_pending:
        # accuracy overhaul: `next()` is DYNAMIC as a parameter call; the framework's own callback is more specific
        if out[at].status not in (CallStatus.UNRESOLVED.value, CallStatus.DYNAMIC.value):
            continue
        got = _fw_param_role(fid, bound, at_pos, 0)
        if got is None:
            continue
        fw, mode, role = got
        c = out[at]
        if bare:
            if role in ("next", "done") and mode == "external":
                c.status, c.confidence, c.reason = CallStatus.EXTERNAL.value, 0.7, "ts_js_framework_handler_callback_call"
                c.possible_callee_symbols = None
                c.dynamic_kind = None
            continue
        _fw_apply(at, (fid, at_pos, member), fw, mode, role, member)

    # The app's view of a framework value: a receiver proven an instance / request / reply by its declared type, by
    # the plugin wrapper or a plugin-typed constant, or by handler position; a member the package does not document is
    # what the app's augmentation of the role's interface says (`request.isAdmin(reply)`), and a member VALUE taken
    # from a proven instance (`const { tasksRepository } = fastify`, `fastify.passwordManager.compare(..)`) is the
    # module object / factory result the augmentation names.
    def _fw_app_iface(fid: str, nm: str, at_pos: Optional[int]) -> Optional[Tuple[str, str, str, str, str]]:
        got = _fw_value_role(fid, nm, at_pos, 0)
        if got is None:
            return None
        fw, mode, role = got
        iface = (_FRAMEWORKS[fw].get("interfaces") or {}).get(role)
        return fw, mode, role, str(_FRAMEWORKS[fw]["package"]), str(iface or "")

    for at, fid, rn, at_pos, member in aug_pending:
        if out[at].status != CallStatus.UNRESOLVED.value:
            continue
        got = _fw_app_iface(fid, rn, at_pos)
        if got is not None:
            fw, mode, role, pkg, iface = got
            _fw_apply(at, (fid, at_pos, member), fw, mode, role, member)
            if out[at].status == CallStatus.UNRESOLVED.value and mode == "external" and iface:
                _apply_aug_call(at, pkg, iface, member)
            continue
        fidx = file_index[fid]
        scope = _innermost_binding_scope(fidx, rn, at_pos)
        took = fidx.destructured.get((scope, rn)) if scope is not None else None
        if took is not None:
            src_got = _fw_app_iface(fid, took[0], took[2])
            if src_got is not None and src_got[1] == "external" and src_got[4]:
                _apply_aug_value_call(at, src_got[3], src_got[4], took[1], member)
    for at, fid, head, key, at_pos, member in aug_path_pending:
        if out[at].status != CallStatus.UNRESOLVED.value:
            continue
        got = _fw_app_iface(fid, head, at_pos)
        if got is not None and got[1] == "external" and got[4]:
            _apply_aug_value_call(at, got[3], got[4], key, member)

    for at, root_key, steps, member in fw_chain_pending:
        if out[at].status != CallStatus.UNRESOLVED.value or root_key not in fw_receivers:
            continue
        fw, mode, role = fw_receivers[root_key]
        if all((_fw_member(fw, mode, role, s) or (None, None, None, False))[3] for s in steps):
            _fw_apply(at, ("", None, ""), fw, mode, role, member)

    # Finding M18 (owner decision 2026-11-12): `res.send(..)` on a callback parameter, `app.use(..)` on an
    # object assembled at run time. The call stays UNRESOLVED; when exactly ONE function or method of the
    # repository carries the called name, it is offered as a candidate (analyzer_store/candidate_edges.py).
    # Runs after the passes above, so a call they made EXTERNAL gets none. The name must be carried by ONE
    # declaration of any kind, and that declaration must be reachable as a MEMBER: a class method, or a
    # function whose name the same file also writes as a property (`res.send = function send() {..}`,
    # `{ send }`). A plain `function format() {..}` is not what `res.format(..)` calls, and a class method
    # `Mocker.bigint` is not the only `bigint` when a plain `function bigint()` exists too.
    from analyzer_store.candidate_edges import attach_unique_name_candidates, unique_name_index

    _member_style: set = set()

    def _declarations():
        for fid, fidx in file_index.items():
            written = set(((declared_names_by_file or {}).get(fid) or {}).get("names") or ())
            for (name, owner), decls in fidx.decls.items():
                for decl in decls:
                    symbol = make_symbol_id(fid, name=decl[3])
                    if owner is not None or name in written:
                        _member_style.add(symbol)
                    yield name, fid, symbol

    # `request(app).post('/').send(body)`: the receiver is reached from what a call of an imported LIBRARY
    # function returned (patch 0139's receiver root). The object is the library's, so its `send` is too,
    # however unique the repository's own `send` is: no candidate.
    _library_rooted = {
        at for at, root_key in root_pending
        if (call_outcomes.get(root_key) or (None, None))[0] == CallStatus.EXTERNAL.value
        and (call_outcomes.get(root_key) or (None, None))[1] in _EXTERNAL_IMPORT_CALL_REASONS
    }
    _unique = unique_name_index(_declarations())
    # A name under which ANOTHER file stores a function (`inst.parse = (..) => ..`, `{ parse() {..} }`, an
    # interface method) has a second definition the declaration table does not hold (zod: the v4 objects
    # carry `parse` as a property, the v3 class as a method): not unique. A data key (`{ status: 200 }`)
    # is not a definition.
    _written_in: Dict[str, set] = {}
    for _fid, _rec in (declared_names_by_file or {}).items():
        for _name in _rec.get("callable_names") or ():
            _written_in.setdefault(str(_name), set()).add(_fid)
    attach_unique_name_candidates(
        [c for at, c in enumerate(out) if at not in _library_rooted],
        {name: hit for name, hit in _unique.items()
         if hit[1] in _member_style and not (_written_in.get(name, set()) - {hit[0]})},
        language="typescript_javascript",
        reasons=frozenset({"ts_js_unknown_receiver_or_local_variable", "ts_js_complex_receiver_expression"}),
    )

    out.sort(
        key=lambda c: (c.caller_file, c.line or 0, c.caller_symbol, c.callee_name or "", c.status)
    )
    return out


def _resolve_ts_js_producer_type(
    *, index: Mapping[str, "_FileIndex"], file_id: str, hint: Mapping[str, Any],
) -> Optional[Tuple[str, str]]:
    """Resolve a `producer_hints` entry's bare/namespace-qualified
    `type_simple` to a concrete `(produced_file, produced_class)` pair,
    reusing the same same-file-class/import-binding identity index
    `build_ts_js_call_graph` already builds for call resolution -- shared
    by `build_ts_js_producers` (PVIZ-067) and the PVIZ-071 (PASS-21)
    receiver-binding join, never a repository-global simple-name join.
    PVIZ-049/117 (PASS-64): a bare name is looked up lexically at the
    hint's `pos`; imports are followed through default / re-export
    evidence (a default binding is never matched by its local spelling)."""
    idx = index.get(file_id)
    if idx is None:
        return None
    type_simple = str(hint.get("type_simple") or "")
    qualifier = hint.get("qualifier")
    qualifier = str(qualifier) if qualifier else None
    pos = _int_or_none(hint.get("pos"))
    if not type_simple:
        return None

    if qualifier is None:
        state, owner = _visible_class(idx, type_simple, pos)
        if state == "class" and owner:
            return file_id, owner
        if state != "none":
            return None
        binding = idx.import_bindings.get(type_simple)
        if binding and binding.get("dst_file"):
            cls = _imported_class(index, binding)
            if cls is not None:
                return cls
            if binding.get("kind") == "named":
                dst_file = str(binding["dst_file"])
                exported_name = str(binding.get("imported") or type_simple)
                if _module_class(index.get(dst_file), exported_name):
                    return dst_file, exported_name
        return None

    if _lexical_lookup(idx, qualifier, pos):
        return None
    ns_binding = idx.import_bindings.get(qualifier)
    if ns_binding and ns_binding.get("dst_file"):
        state, ns_file, _ = _binding_target(index, ns_binding)
        if state == "namespace" and ns_file:
            state2, tf, tn = _lookup_export(index, ns_file, type_simple, strict=False)
            if state2 == "decl" and tf and tn and _module_class(index.get(tf), tn):
                return tf, tn
    return None


def build_ts_js_producers(
    *,
    producer_hints_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    calls_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    decls_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    classes_by_file: Mapping[str, Sequence[str]],
    resolved_imports_by_file: Mapping[str, Sequence[Any]],
    class_records_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    export_evidence_by_file: Optional[Mapping[str, Mapping[str, Any]]] = None,
    lexical_bindings_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
) -> List[Dict[str, Any]]:
    """PVIZ-067 (PASS-19): canonical producer evidence for TypeScript/
    JavaScript, normalized into the same language-neutral shape Python's
    `producers[]` already uses. The structural proof (every reachable
    return agrees on one `new Type(...)` construction) is done in
    `extract_calls.py`'s `_infer_producer_hint`; this function only
    resolves the proven bare/namespace-qualified type name to a concrete
    owned type, reusing the exact same same-file-class/import-binding index
    `build_ts_js_call_graph` already builds for call resolution (PVIZ-067
    section 10: never a repository-global simple-name join).

    PVIZ-207 (PASS-75): `producer_chain` hints proven by the bounded chain
    resolver (analyzer_store.producer_chaining) are added with
    evidence_kind "producer_chain", `chained_from` (the exact callee
    producer symbols relied on, each itself an entry here) and
    `chain_depth`. Chaining needs `lexical_bindings_by_file` (a shadowed
    callee name must never be taken for the module-level producer);
    without it no chain is proven.
    """
    index = _build_file_index(
        calls_by_file=calls_by_file,
        decls_by_file=decls_by_file,
        classes_by_file=classes_by_file,
        resolved_imports_by_file=resolved_imports_by_file,
        class_records_by_file=class_records_by_file,
        lexical_bindings_by_file=lexical_bindings_by_file,
        export_evidence_by_file=export_evidence_by_file,
    )

    out: List[Dict[str, Any]] = []
    for file_id, hints in producer_hints_by_file.items():
        idx = index.get(file_id)
        if idx is None:
            continue

        for hint in hints:
            if not isinstance(hint, Mapping):
                continue
            name = str(hint.get("name") or "")
            evidence_kind = str(hint.get("evidence_kind") or "")
            if not name or not str(hint.get("type_simple") or "") or evidence_kind not in _PRODUCER_KIND_CONFIDENCE:
                continue

            resolved = _resolve_ts_js_producer_type(index=index, file_id=file_id, hint=hint)
            if resolved is None:
                continue
            produced_file, produced_class = resolved

            owner_class, member_key = _producer_key(hint)
            if owner_class:
                producer_name = ts_js_member_name(owner_class, member_key, bool(hint.get("is_static")))
            else:
                producer_name = member_key
            producer_symbol = make_symbol_id(file_id, name=producer_name)
            out.append(
                {
                    "producer_file": file_id,
                    "producer_symbol": producer_symbol,
                    "produced_file": produced_file,
                    "produced_class": produced_class,
                    "evidence_kind": evidence_kind,
                    "confidence": _PRODUCER_KIND_CONFIDENCE[evidence_kind],
                }
            )

    if lexical_bindings_by_file is not None:
        table = _TsJsProducerTable(index, producer_hints_by_file, chain=True)
        for key in sorted(table.chains, key=repr):
            hit = table.chains[key]
            out.append({
                "producer_file": key[0],
                "producer_symbol": table.symbols[key],
                "produced_file": hit.produced[0],
                "produced_class": hit.produced[1],
                "evidence_kind": PRODUCER_CHAIN_EVIDENCE_KIND,
                "confidence": PRODUCER_CHAIN_CONFIDENCE,
                "chained_from": [table.symbols[k] for k in hit.chained_from],
                "chain_depth": hit.depth,
            })

    out.sort(key=lambda e: (e["producer_file"], e["producer_symbol"], e["produced_file"], e["produced_class"]))
    return out


class TsJsParentResolver:
    """PVIZ-205 (PASS-75): the call graph's own heritage resolution, exposed
    for method ownership (`ts_js_parent_resolver`)."""

    def __init__(self, file_index: Mapping[str, _FileIndex]) -> None:
        self._file_index = file_index

    def superclass_name(self, file_id: str, owner: str) -> Optional[str]:
        """PASS-64 (PVIZ-117): the proven internal superclass NAME, or None."""
        state, hit = _resolve_superclass(self._file_index, file_id, owner)
        return hit[1] if state == "resolved" and hit is not None else None

    def relations(self, file_id: str) -> Optional[List[Tuple[str, str, str, str]]]:
        """(owner, parent, parent_resolution, relation_kind) for every class
        record of `file_id` with an `extends` clause or `implements`
        entries, in source order; None when the file has no class records
        (pre-PASS-34 evidence). A proven parent is the exact owner identity
        `<declaring file>#<Class>` (make_symbol_id, the identity the
        ownership records carry); anything else keeps the raw spelling with
        a raw-text resolution. `implements` entries are proven when they
        name an internal class or (PVIZ-221, PASS-83) an exact internal
        interface (`<declaring file>#<Interface>`, see `interfaces`); an
        unproven entry is "unresolved" (or "external_import"). Interfaces'
        own `extends` entries follow as relation_kind "interface_extends"."""
        idx = self._file_index.get(file_id)
        if idx is None or not (idx.class_order or idx.interface_order):
            return None
        out: List[Tuple[str, str, str, str]] = []
        seen: set = set()
        for owner in idx.class_order:
            if owner in seen:
                continue
            seen.add(owner)
            spec = idx.class_extends.get(owner)
            if spec is not None:
                state, hit, how = _resolve_superclass_detail(self._file_index, file_id, owner)
                if state != "none":
                    parent = make_symbol_id(hit[0], name=hit[1]) if state == "resolved" and hit else _spec_text(spec)
                    if parent:
                        out.append((owner, parent, how, "extends"))
            for impl in idx.class_implements.get(owner, ()):
                state, hit, how = _resolve_heritage_spec(
                    self._file_index, file_id, impl, idx.class_pos.get(owner), type_position=True,
                )
                if state == "resolved" and hit:
                    out.append((owner, make_symbol_id(hit[0], name=hit[1]), how, "implements"))
                    continue
                parent = _spec_text(impl)
                if parent:
                    out.append((owner, parent, "external_import" if how == "external_import" else "unresolved", "implements"))
        # PVIZ-221 (PASS-83): an interface's own `extends` entries (type
        # positions; Java's relation_kind "interface_extends").
        for owner in idx.interface_order:
            for spec in idx.interface_extends.get(owner, ()):
                state, hit, how = _resolve_heritage_spec(
                    self._file_index, file_id, spec, idx.interface_pos.get(owner), type_position=True,
                )
                if state == "resolved" and hit:
                    out.append((owner, make_symbol_id(hit[0], name=hit[1]), how, "interface_extends"))
                    continue
                parent = _spec_text(spec)
                if parent:
                    out.append((owner, parent, "external_import" if how == "external_import" else "unresolved", "interface_extends"))
        return out

    def interfaces(self, file_id: str) -> List[Tuple[str, List[str]]]:
        """PVIZ-221 (PASS-83): (interface owner, member names) of every
        interface declared in `file_id` that is not also a class name, in
        source order (merged declarations are one owner)."""
        idx = self._file_index.get(file_id)
        if idx is None:
            return []
        return [
            (owner, list(idx.interface_members.get(owner, ())))
            for owner in idx.interface_order if owner not in idx.classes
        ]


def _spec_text(spec: Mapping[str, Any]) -> str:
    kind = spec.get("kind")
    if kind == "identifier":
        return str(spec.get("name") or "")
    if kind == "member":
        return f"{spec.get('qualifier') or ''}.{spec.get('name') or ''}".strip(".")
    return str(spec.get("text") or "")


def ts_js_parent_resolver(
    *,
    calls_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    decls_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    classes_by_file: Mapping[str, Sequence[str]],
    resolved_imports_by_file: Mapping[str, Sequence[Any]],
    class_records_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    lexical_bindings_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    export_evidence_by_file: Optional[Mapping[str, Mapping[str, Any]]] = None,
) -> TsJsParentResolver:
    """PVIZ-205 (PASS-75): a TsJsParentResolver over the same file index
    `build_ts_js_call_graph` builds."""
    return TsJsParentResolver(_build_file_index(
        calls_by_file=calls_by_file,
        decls_by_file=decls_by_file,
        classes_by_file=classes_by_file,
        resolved_imports_by_file=resolved_imports_by_file,
        class_records_by_file=class_records_by_file,
        lexical_bindings_by_file=lexical_bindings_by_file,
        export_evidence_by_file=export_evidence_by_file,
    ))


def ts_js_superclass_resolver(**kwargs: Any):
    """PASS-64 (PVIZ-117): `resolve(file_id, owner) -> Optional[str]` -- the
    proven internal superclass NAME of a class (the same
    `_resolve_superclass` the call graph walks), or None when unproven.
    Kept for callers of the pre-PASS-75 ownership interface; PASS-75 method
    ownership uses `ts_js_parent_resolver`."""
    return ts_js_parent_resolver(**kwargs).superclass_name
