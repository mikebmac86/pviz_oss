# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/go/go_static_chain.py
"""
Symbolic static-type chains for Go receiver binding (PVIZ-217, PASS-81).

goextract's receiver binder names a static type it cannot spell out locally
as a ChainRef (see tools/goextract/main.go): a base -- a named type
(`typed`), the static type of a package-level variable (`package_var`) or a
declared result of a top-level function (`result`) -- followed by steps:

  f.N       the declared type of field N (Go's selector rule)
  m.N.i.n   declared result i of n (n=0: single-value form) of method N
  ix / rc   the element of an index expression / a channel receive
  rk / rv   the first / second variable of `for k, v := range`
  c.i.n     declared result i of n of a call through a func-typed value
            (PVIZ-234, PASS-91)

PVIZ-234 (PASS-91) bases: `local_type` (a function-local type, goextract
LocalTypeRef `<local#N:Name>` of the chain's own file) and `type_text` (a
rendered type -- a func signature -- in the chain's file context).

GoChainEvaluator evaluates a chain from DECLARATIONS only, on the PASS-72
substrate: GoPackageIdentity package keys and qualifiers, GoStaticTypes
(declared function / method results, package-level variables),
GoPromotionResolver (Go's shallowest-depth selector rule, now also for
fields) and the offline external-symbol provider (declared field / result /
variable types of GOROOT, vendor, workspace, replace and module-cache
packages). Types are goextract-rendered texts: `{T}` / `{q.T}` in a
repository file's context, `{T}` / `{=import/path.T}` in an external
package's context; pointers are transparent.

Every answer is a TypeVal or None (unknown):

  ("int", pkg_key, name)   internal named type (also a generic
                           instantiation `T[A]`: members are looked up on
                           the generic type, see below)
  ("ext", path, name)      external named type
  ("local", rel_file, id)  function-local type of rel_file (PVIZ-234)
  ("error",)               the predeclared error interface
  ("slice"|"array"|"chan", elem) / ("map", key, value) -- elements may be None
  ("func", (result, ...))  a func type with its declared results (PVIZ-234)
  ("opaque", path)         accuracy overhaul (Go): a value of some type of
                           code outside the repository -- a function result,
                           field or method result of package `path`, which
                           the provider does not hold (no module cache).
                           Its methods are outside code; nothing else
                           (index, range, call through it) is typed.

Several declarations of one name (build-tag variants) answer only when they
all evaluate to the same TypeVal; recursion through package-level variable
initializers is cut (cycle / depth bound). PVIZ-234 (PASS-91): a declared
result or field of a generic function / type / receiver is typed only when
it names none of the declaration's type parameters; an interface method
inherited from an embedded interface takes the declaring interface's
result; a call through a func-typed field / variable takes the func type's
result. An unrenderable type, an alias, an external generic declaration,
a local type's member reached through another local type, or any unindexed
declaration answers None: the call site keeps its previous classification
-- never a guess.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer.go.go_interface_satisfaction import STATUS_COMPLETE, STATUS_EMPTY
from analyzer.go.go_static_types import (
    HIT_EXTERNAL_INTERFACE,
    HIT_EXTERNAL_METHOD,
    HIT_INTERFACE,
    HIT_METHOD,
    names_type_param,
    results_for_position,
)

TypeVal = Tuple[Any, ...]

_MAX_DEPTH = 16
_CONTAINERS = ("slice", "array", "map", "chan")


class _TypeTextParser:
    """Parser for renderGoType texts; pointers are dropped, unknown shapes
    (inline interfaces/structs) become ("other",). PVIZ-234: a generic
    instantiation `{T}[...]` is the token T; a func type is ("func",
    (result nodes))."""

    def __init__(self, text: str) -> None:
        self.s = text
        self.i = 0

    def _skip_balanced(self, open_ch: str, close_ch: str) -> None:
        depth = 0
        while self.i < len(self.s):
            c = self.s[self.i]
            self.i += 1
            if c == open_ch:
                depth += 1
            elif c == close_ch:
                depth -= 1
                if depth == 0:
                    return
        raise ValueError("unbalanced")

    def parse(self) -> Tuple[Any, ...]:
        s = self.s
        while s.startswith("*", self.i):
            self.i += 1
        if s.startswith("[]", self.i):
            self.i += 2
            return ("slice", self.parse())
        if s.startswith("map[", self.i):
            self.i += 4
            key = self.parse()
            if not s.startswith("]", self.i):
                raise ValueError("map")
            self.i += 1
            return ("map", key, self.parse())
        if s.startswith("[", self.i):
            j = s.index("]", self.i)
            if not s[self.i + 1:j].isdigit():
                raise ValueError("array")
            self.i = j + 1
            return ("array", self.parse())
        for prefix in ("chan<- ", "<-chan ", "chan "):
            if s.startswith(prefix, self.i):
                self.i += len(prefix)
                return ("chan", self.parse())
        if s.startswith("{", self.i):
            j = s.index("}", self.i)
            tok = s[self.i + 1:j]
            self.i = j + 1
            if s.startswith("[", self.i):
                self._skip_balanced("[", "]")  # instantiation: the generic type
            return ("tok", tok)
        if s.startswith("func(", self.i):
            self.i += 4
            self._skip_balanced("(", ")")
            results: List[Tuple[Any, ...]] = []
            if s.startswith("(", self.i):
                self.i += 1
                if not s.startswith(")", self.i):
                    while True:
                        results.append(self.parse())
                        if s.startswith(",", self.i):
                            self.i += 1
                            continue
                        break
                if not s.startswith(")", self.i):
                    raise ValueError("func")
                self.i += 1
            return ("func", tuple(results))
        for lit in ("interface{}", "struct{}"):
            if s.startswith(lit, self.i):
                self.i += len(lit)
                return ("other",)
        raise ValueError("shape")


def parse_type_text(text: str) -> Optional[Tuple[Any, ...]]:
    if not text:
        return None
    p = _TypeTextParser(text)
    try:
        node = p.parse()
    except (ValueError, IndexError) as _exc:
        swallowed("analyzer/go/go_static_chain:parse_type_text", _exc)
        return None
    return node if p.i == len(text) else None


def _chain_key(chain: Mapping[str, Any]) -> Tuple[Any, ...]:
    return (
        str(chain.get("base") or ""), str(chain.get("qualifier") or ""), str(chain.get("name") or ""),
        int(chain.get("result_index") or 0), int(chain.get("result_count") or 0),
        tuple(str(s) for s in (chain.get("steps") or ())),
    )


def _agree(vals: Sequence[Optional[TypeVal]]) -> Optional[TypeVal]:
    if not vals or any(v is None for v in vals) or any(v != vals[0] for v in vals[1:]):
        return None
    return vals[0]


class GoChainEvaluator:
    def __init__(self, ident: Any, iface_model: Any, static_types: Any, promoter: Any, provider: Any = None) -> None:
        self._ident = ident
        self._model = iface_model
        self._static = static_types
        self._promoter = promoter
        self._provider = provider
        self._active: Set[Tuple[str, ...]] = set()
        self.key_file: Dict[str, str] = {}
        for rel_file in sorted(ident.file_pkg_key):
            self.key_file.setdefault(ident.file_pkg_key[rel_file], rel_file)

    # ------------------------------------------------------------- texts

    def _int_named(self, decl_file: str, qualifier: str, name: str) -> Optional[TypeVal]:
        if not name:
            return None
        if not qualifier:
            key = self._ident.file_pkg_key.get(decl_file)
            if name == "error" and not self._model._types.get(key or "", {}).get("error"):
                return ("error",)
            return ("int", key, name) if key else None
        target = self._ident.import_target_key(decl_file, qualifier)
        if target:
            return ("int", target, name)
        path = self._ident.external_import_path(decl_file, qualifier)
        return ("ext", path, name) if path else None

    def _ext_named(self, path: str, tok: str, ctx_file: Optional[str]) -> Optional[TypeVal]:
        if tok.startswith("="):
            p, _, name = tok[1:].rpartition(".")
            return ("ext", p, name) if p and name else None
        if "." in tok:
            return None
        rec = self._provider.package(path, ctx_file) if self._provider is not None else None
        if tok not in ((rec or {}).get("types") or {}):
            return ("error",) if tok == "error" else None
        return ("ext", path, tok)

    def _shape(self, node: Optional[Tuple[Any, ...]], ctx: Tuple[str, str], ctx_file: Optional[str]) -> Optional[TypeVal]:
        if node is None:
            return None
        kind = node[0]
        if kind == "tok":
            tok = str(node[1])
            if ctx[0] == "ext":
                return self._ext_named(ctx[1], tok, ctx_file)
            if tok.startswith("<local#"):
                return ("local", ctx[1], tok)  # PVIZ-234
            q, _, name = tok.rpartition(".")
            return self._int_named(ctx[1], q, name)
        if kind in ("slice", "array", "chan"):
            return (kind, self._shape(node[1], ctx, ctx_file))
        if kind == "map":
            return ("map", self._shape(node[1], ctx, ctx_file), self._shape(node[2], ctx, ctx_file))
        if kind == "func":
            return ("func", tuple(self._shape(r, ctx, ctx_file) for r in node[1]))
        return None

    def from_text(self, text: Optional[str], ctx: Tuple[str, str], ctx_file: Optional[str]) -> Optional[TypeVal]:
        return self._shape(parse_type_text(text or ""), ctx, ctx_file)

    def from_ref(self, decl_file: str, ref: Any) -> Optional[TypeVal]:
        if not isinstance(ref, Mapping) or not ref.get("ok"):
            return None
        return self._int_named(decl_file, str(ref.get("qualifier") or ""), str(ref.get("name") or ""))

    # ------------------------------------------------------------- bases

    def evaluate(self, rel_file: str, chain: Mapping[str, Any], ctx_file: Optional[str] = None,
                 ext_path: Optional[str] = None, depth: int = 0) -> Optional[TypeVal]:
        """TypeVal of `chain` written in repository file `rel_file` (or, with
        ext_path, in that external package); ctx_file selects the provider's
        module context (the call site's file)."""
        if not isinstance(chain, Mapping) or depth > _MAX_DEPTH:
            return None
        ctx_file = ctx_file or rel_file
        base = str(chain.get("base") or "")
        q = str(chain.get("qualifier") or "")
        name = str(chain.get("name") or "")
        idx, cnt = int(chain.get("result_index") or 0), int(chain.get("result_count") or 0)
        if ext_path is not None:
            qpath = str(chain.get("qualifier_path") or "") if q else ext_path
            if q and not qpath:
                return None
            if base == "typed":
                tv = ("ext", qpath, name) if q else self._ext_named(ext_path, name, ctx_file)
            elif base == "package_var":
                tv = self.ext_var(qpath, name, ctx_file, depth + 1)
            elif base == "result":
                tv = self.ext_result(qpath, name, idx, cnt, ctx_file)
            else:
                return None
        elif base == "typed":
            tv = self._int_named(rel_file, q, name)
        elif base == "local_type":
            tv = ("local", rel_file, name) if (rel_file, name) in self._static.local_types else None
        elif base == "type_text":
            tv = self.from_text(name, ("int", rel_file), ctx_file)
        elif base == "package_var":
            tv = self.var_value(rel_file, q, name, ctx_file, depth + 1)
        elif base == "result":
            tv = self.result_value(rel_file, q, name, idx, cnt, ctx_file)
        else:
            return None
        for st in chain.get("steps") or ():
            if tv is None:
                return None
            tv = self.step(tv, str(st), ctx_file)
        return tv

    def _guarded(self, key: Tuple[str, ...], fn: Any) -> Optional[TypeVal]:
        if key in self._active or len(self._active) > _MAX_DEPTH:
            return None
        self._active.add(key)
        try:
            return fn()
        finally:
            self._active.discard(key)

    def var_value(self, rel_file: str, q: str, name: str, ctx_file: Optional[str], depth: int = 0) -> Optional[TypeVal]:
        """Static type of package-level variable `[q.]name` named in rel_file."""
        key = self._ident.import_target_key(rel_file, q) if q else self._ident.file_pkg_key.get(rel_file)
        if key:
            decls = self._static.var_decls.get((key, name))
            if not decls:
                return None

            def one(decl_file: str, vd: Mapping[str, Any]) -> Optional[TypeVal]:
                tv = self.from_ref(decl_file, vd.get("type"))
                if tv is not None:
                    return tv
                if vd.get("type_text"):
                    return self.from_text(str(vd["type_text"]), ("int", decl_file), ctx_file)
                if isinstance(vd.get("chain"), Mapping):
                    return self.evaluate(decl_file, vd["chain"], ctx_file, depth=depth + 1)
                return None

            return self._guarded(("var", key, name), lambda: _agree([one(f, vd) for f, vd in decls]))
        if not q:
            return None
        path = self._ident.external_import_path(rel_file, q)
        return self.ext_var(path, name, ctx_file, depth) if path else None

    def ext_var(self, path: str, name: str, ctx_file: Optional[str], depth: int = 0) -> Optional[TypeVal]:
        prov = self._provider
        vi = prov.var_record(path, name, ctx_file=ctx_file) if prov is not None else None
        if vi is None:
            return None
        ref = vi.get("type")
        if isinstance(ref, Mapping) and ref.get("ok"):
            found = prov._result_ref(path, ref, ctx_file)
            if found is None:
                return None
            return ("error",) if found == ("", "error") else ("ext", found[0], found[1])
        if vi.get("type_text"):
            return self.from_text(str(vi["type_text"]), ("ext", path), ctx_file)
        if isinstance(vi.get("chain"), Mapping):
            return self._guarded(("extvar", path, name),
                                 lambda: self.evaluate("", vi["chain"], ctx_file, ext_path=path, depth=depth + 1))
        return None

    def result_value(self, rel_file: str, q: str, func: str, idx: int, cnt: int, ctx_file: Optional[str]) -> Optional[TypeVal]:
        """Declared result idx of cnt of top-level function `[q.]func`."""
        key = self._ident.import_target_key(rel_file, q) if q else self._ident.file_pkg_key.get(rel_file)
        if key:
            decls = self._static.func_decls.get((key, func))
            if not decls:
                if (key, func) in self._static.var_decls:
                    # PVIZ-234: a call through a func-typed package-level
                    # variable (`var hook = func() *T {...}`).
                    return self.call_result(self.var_value(rel_file, q, func, ctx_file), idx, cnt, ctx_file)
                return None
            vals: List[Optional[TypeVal]] = []
            for decl_file, fr in decls:
                params = fr.get("type_params")
                if fr.get("generic") and not (isinstance(params, list) and params):
                    return None
                texts = fr.get("result_types")
                if isinstance(texts, list):
                    text = results_for_position(texts, idx, cnt)
                    if fr.get("generic") and names_type_param(text, params):
                        return None  # PVIZ-234: depends on the instantiation
                    vals.append(self.from_text(str(text or ""), ("int", decl_file), ctx_file))
                elif fr.get("generic"):
                    return None
                else:  # older helper output: named results only
                    ref = results_for_position(list(fr.get("results") or ()), idx, cnt)
                    vals.append(self.from_ref(decl_file, ref))
            return _agree(vals)
        if not q:
            return None
        path = self._ident.external_import_path(rel_file, q)
        return self.ext_result(path, func, idx, cnt, ctx_file) if path else None

    def unheld(self, path: Optional[str], ctx_file: Optional[str]) -> bool:
        """Accuracy overhaul (Go): `path` is a package outside the repository whose source the provider does not hold
        (no module cache in the analysis)."""
        if not path or path in self._ident.pkg_id_target_key:
            return False
        if self._provider is None:
            return True
        try:
            return self._provider.package(path, ctx_file) is None
        except Exception as _exc:  # an unreadable package is one the provider does not hold
            swallowed("analyzer/go/go_static_chain:unheld", _exc)
            return True

    def ext_result(self, path: str, func: str, idx: int, cnt: int, ctx_file: Optional[str]) -> Optional[TypeVal]:
        if self.unheld(path, ctx_file):
            # accuracy overhaul (Go): a result of a function of a package nobody holds: some type of outside code
            return ("opaque", path)
        prov = self._provider
        texts = prov.function_result_texts(path, func, ctx_file=ctx_file) if prov is not None else None
        if texts is None and prov is not None and prov.var_record(path, func, ctx_file=ctx_file) is not None:
            # PVIZ-234: a func-typed exported package-level variable.
            return self.call_result(self.ext_var(path, func, ctx_file), idx, cnt, ctx_file)
        text = results_for_position(texts or [], idx, cnt)
        return self.from_text(str(text or ""), ("ext", path), ctx_file) if text else None

    def call_result(self, tv: Optional[TypeVal], idx: int, cnt: int, ctx_file: Optional[str]) -> Optional[TypeVal]:
        """PVIZ-234: declared result idx of cnt of a call through a value of
        type tv (a func type, or a named / local type whose underlying type
        is one)."""
        if tv is None:
            return None
        if tv[0] != "func":
            tv = self._underlying(tv, ctx_file) if tv[0] in ("int", "ext", "local") else None
            if tv is None or tv[0] != "func":
                return None
        return results_for_position(list(tv[1]), idx, cnt)

    def local_record(self, tv: TypeVal) -> Optional[Mapping[str, Any]]:
        """PVIZ-234: the LocalTypeRef of a ("local", rel_file, id) TypeVal."""
        return self._static.local_types.get((tv[1], tv[2])) if tv and tv[0] == "local" else None

    # ------------------------------------------------------------- steps

    def _underlying(self, tv: TypeVal, ctx_file: Optional[str]) -> Optional[TypeVal]:
        if tv[0] == "local":
            rec = self.local_record(tv)
            if rec is None or rec.get("kind") != "other":
                return None
            return self.from_text(str(rec.get("underlying") or ""), ("int", tv[1]), ctx_file)
        if tv[0] == "int":
            found = self._model._type_decl(tv[1], tv[2])
            if found is None or str(found[1].get("kind") or "") != "other" or found[1].get("generic"):
                return None
            return self.from_text(str(found[1].get("underlying") or ""), ("int", found[0]), ctx_file)
        if tv[0] == "ext" and self._provider is not None:
            rec = self._provider.type_record(tv[1], tv[2], ctx_file=ctx_file)
            if rec is None or rec[2].get("kind") != "other":
                return None
            return self.from_text(str(rec[2].get("underlying") or ""), ("ext", rec[0]), ctx_file)
        return None

    def _container(self, tv: TypeVal, ctx_file: Optional[str]) -> Optional[TypeVal]:
        if tv[0] in _CONTAINERS:
            return tv
        if tv[0] in ("int", "ext", "local"):
            u = self._underlying(tv, ctx_file)
            return u if u is not None and u[0] in _CONTAINERS else None
        return None

    def _field_hit_value(self, hit: Any, ctx_file: Optional[str]) -> Optional[TypeVal]:
        if hit is None or not hit.field_type:
            return None
        if hit.field_path:
            return self.from_text(hit.field_type, ("ext", hit.field_path), ctx_file)
        if not hit.file:
            return None
        found = self._model._type_decl(hit.owner_key, hit.owner_name)
        if found is not None and found[1].get("generic"):
            # PVIZ-234: a generic struct's field is typed only when it names
            # none of the type parameters.
            params = found[1].get("type_params")
            if not (isinstance(params, list) and params) or names_type_param(hit.field_type, params):
                return None
        return self.from_text(hit.field_type, ("int", hit.file), ctx_file)

    def _local_struct(self, tv: TypeVal) -> Optional[Mapping[str, Any]]:
        rec = self.local_record(tv)
        return rec if rec is not None and rec.get("kind") == "struct" else None

    def _local_own_field(self, tv: TypeVal, rec: Mapping[str, Any], name: str, ctx_file: Optional[str]) -> Tuple[bool, Optional[TypeVal]]:
        """(declared at depth 0, its type) of field `name` of local struct rec."""
        for f in rec.get("fields") or ():
            if isinstance(f, Mapping) and f.get("name") == name:
                return True, self.from_text(str(f.get("type") or ""), ("int", tv[1]), ctx_file)
        return False, None

    def _field(self, tv: TypeVal, field: str, ctx_file: Optional[str]) -> Optional[TypeVal]:
        if tv[0] == "int":
            return self._field_hit_value(self._promoter.resolve_field(tv[1], tv[2], field), ctx_file)
        if tv[0] == "local":
            rec = self._local_struct(tv)
            if rec is None:
                return None
            own, val = self._local_own_field(tv, rec, field, ctx_file)
            if own:
                return val
            entries = self._promoter.embed_entries(tv[1], list(rec.get("embeds") or ()))
            return self._field_hit_value(self._promoter.resolve_field_from(entries, field), ctx_file)
        if tv[0] == "opaque" or (tv[0] == "ext" and self.unheld(tv[1], ctx_file)):
            return ("opaque", tv[1])
        if tv[0] == "ext" and self._provider is not None:
            found = self._provider.field_type(tv[1], tv[2], field, ctx_file=ctx_file)
            return self.from_text(found[1], ("ext", found[0]), ctx_file) if found else None
        return None

    def _iface_results(self, key: str, name: str, method: str) -> Optional[Tuple[str, List[str]]]:
        found = self._model._type_decl(key, name)
        if found is None:
            return None
        decl_file, td = found
        for m in td.get("iface_methods") or ():
            if isinstance(m, Mapping) and m.get("name") == method:
                sig = m.get("sig") if isinstance(m.get("sig"), Mapping) else {}
                return decl_file, [str(r or "") for r in (sig.get("results") or ())]
        # PVIZ-234 (PASS-91): inherited from an embedded interface -- the
        # complete method set names the one interface declaring it.
        iset = self._model.interfaces.get((key, name))
        if iset is None or iset.status not in (STATUS_COMPLETE, STATUS_EMPTY):
            return None
        owners = {r.declared_in for r in iset.required.values() if r.method == method}
        if len(owners) != 1:
            return None
        okey, _, oname = next(iter(owners)).rpartition(".")
        if not okey or (okey, oname) == (key, name):
            return None  # the predeclared `error` (Error() string), or a cycle
        return self._iface_results(okey, oname, method)

    def _hit_result(self, hit: Any, method: str, idx: int, cnt: int, ctx_file: Optional[str]) -> Optional[TypeVal]:
        if hit.kind == HIT_METHOD:
            decls = self._static.method_results(hit.owner_key, hit.owner_name, method)
            if not decls:
                return None
            return _agree([
                self.from_text(results_for_position(texts, idx, cnt), ("int", f), ctx_file)
                for f, texts in decls
            ])
        if hit.kind == HIT_INTERFACE:
            found = self._iface_results(hit.owner_key, hit.owner_name, method)
            if found is None:
                return None
            return self.from_text(results_for_position(found[1], idx, cnt), ("int", found[0]), ctx_file)
        if hit.kind in (HIT_EXTERNAL_METHOD, HIT_EXTERNAL_INTERFACE) and self._provider is not None:
            found = self._provider.method_result_texts(hit.external, ctx_file=ctx_file)
            if found is None:
                return None
            return self.from_text(results_for_position(found[1], idx, cnt), ("ext", found[0]), ctx_file)
        return None

    def _method_result(self, tv: TypeVal, method: str, idx: int, cnt: int, ctx_file: Optional[str]) -> Optional[TypeVal]:
        """Result idx of cnt of `x.method(...)` for x of type tv; PVIZ-234:
        `method` may be a func-typed field (`x.fn()`)."""
        if tv[0] == "int":
            hit = self._promoter.resolve(tv[1], tv[2], method)
            if hit is None:
                field = self._field_hit_value(self._promoter.resolve_field(tv[1], tv[2], method), ctx_file)
                return self.call_result(field, idx, cnt, ctx_file)
            return self._hit_result(hit, method, idx, cnt, ctx_file)
        if tv[0] == "local":
            rec = self._local_struct(tv)
            if rec is None:
                return None
            own, val = self._local_own_field(tv, rec, method, ctx_file)
            if own:
                return self.call_result(val, idx, cnt, ctx_file)
            entries = self._promoter.embed_entries(tv[1], list(rec.get("embeds") or ()))
            hit = self._promoter.resolve_from(entries, method)
            if hit is None:
                field = self._field_hit_value(self._promoter.resolve_field_from(entries, method), ctx_file)
                return self.call_result(field, idx, cnt, ctx_file)
            return self._hit_result(hit, method, idx, cnt, ctx_file)
        if tv[0] == "opaque" or (tv[0] == "ext" and self.unheld(tv[1], ctx_file)):
            return ("opaque", tv[1])
        if tv[0] == "ext" and self._provider is not None:
            lookup = self._provider.lookup_method(tv[1], tv[2], method, ctx_file=ctx_file)
            if lookup is None:
                found_field = self._provider.field_type(tv[1], tv[2], method, ctx_file=ctx_file)
                if found_field is None:
                    return None
                return self.call_result(self.from_text(found_field[1], ("ext", found_field[0]), ctx_file), idx, cnt, ctx_file)
            found = self._provider.method_result_texts(lookup, ctx_file=ctx_file)
            if found is None:
                return None
            return self.from_text(results_for_position(found[1], idx, cnt), ("ext", found[0]), ctx_file)
        return None

    def step(self, tv: TypeVal, st: str, ctx_file: Optional[str]) -> Optional[TypeVal]:
        parts = st.split(".")
        op = parts[0]
        if op == "f" and len(parts) == 2:
            return self._field(tv, parts[1], ctx_file)
        if op == "m" and len(parts) == 4:
            try:
                idx, cnt = int(parts[2]), int(parts[3])
            except ValueError:
                return None
            return self._method_result(tv, parts[1], idx, cnt, ctx_file)
        if op == "c" and len(parts) == 3:
            try:
                idx, cnt = int(parts[1]), int(parts[2])
            except ValueError:
                return None
            return self.call_result(tv, idx, cnt, ctx_file)
        c = self._container(tv, ctx_file)
        if c is None:
            return None
        kind = c[0]
        if op == "ix":
            return c[2] if kind == "map" else (c[1] if kind in ("slice", "array") else None)
        if op == "rc":
            return c[1] if kind == "chan" else None
        if op == "rv":
            return c[2] if kind == "map" else (c[1] if kind in ("slice", "array") else None)
        if op == "rk":
            return c[1] if kind in ("map", "chan") else None
        return None


def chain_key(chain: Any) -> Optional[Tuple[Any, ...]]:
    """Hashable identity of a ChainRef record (None when absent)."""
    return _chain_key(chain) if isinstance(chain, Mapping) else None


def chain_from_key(key: Optional[Tuple[Any, ...]]) -> Optional[Dict[str, Any]]:
    if not key:
        return None
    base, q, name, idx, cnt, steps = key
    return {"base": base, "qualifier": q, "name": name, "result_index": idx, "result_count": cnt, "steps": list(steps)}
