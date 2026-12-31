# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/go/go_static_types.py
"""
Package-qualified static Go type evidence for receiver resolution
(PVIZ-199 / PVIZ-200, PASS-72).

Built once per call-graph pass on the SAME substrate every Go resolver
already uses: the go_call_graph._GoIndex file -> package tables, the
go_package_identity.GoPackageIdentity package keys / import qualifiers, and
the go_interface_satisfaction.GoInterfaceModel type/method declarations. No
second identity scheme and no simple-name search: every lookup is keyed by
(package key, declared name).

GoStaticTypes
-------------
  * `function_results(pkg_key, func)` -- the declared result list of a
    top-level non-generic function (goextract `func_results`), with the
    declaring file whose imports give the result qualifiers their meaning.
  * `var_type(pkg_key, name)` -- the STATIC type of a package-level
    variable: its explicit declared type or its own composite-literal
    initializer type (goextract `var_decls`). A package-level variable may
    be reassigned anywhere, so only that static type is ever used.
  Several declarations of one name (build-tag variants) answer only when
  they all agree exactly (same refs with the same resolved meaning).
  PVIZ-217 (PASS-81): the raw declarations (`func_decls` / `var_decls`,
  with rendered result / container types and initializer chains) and the
  declared result lists of methods (`method_results`) are also exposed to
  go_static_chain.GoChainEvaluator.
  PVIZ-234 (PASS-91): function-local type declarations (`local_types`,
  keyed by (declaring file, `<local#N:Name>`)), and declared results of
  methods of generic receivers that name none of the receiver's type
  parameters.

GoPromotionResolver
-------------------
Go's selector rule for `x.M` on a variable of named struct type T (or *T):
the field or method `M` at the SHALLOWEST embedding depth wins and must be
unique at that depth. Embedded types are followed by package identity --
same-package `B`, imported `pkg.B` (internal package key) and external
`ext.B` (offline external-symbol provider) -- never by simple name.

  * Two known members named M at the winning depth -> no answer.
  * A field named M at the winning depth -> no answer (not a method call).
  * An embed whose members are unknown (unrenderable/generic/alias embed,
    multiply-declared type, unindexed external type) at a SHALLOWER depth
    than the only hit -> no answer. An unknown embed at the SAME depth as
    a single known hit does not block it: a second M at that depth would
    make the selector ambiguous, which does not compile.
  * Depth is capped at _MAX_PROMOTION_DEPTH; cycles (pointer embeds) are
    cut by never revisiting a type seen at a shallower depth.
  * PVIZ-234 (PASS-91): `resolve_from` / `resolve_field_from` run the same
    walk from a list of embedded fields at depth 1 (the embeds of a
    function-local struct type, whose own depth-0 members the caller
    checks); an embedded type parameter of a generic struct is unknown.
"""
from __future__ import annotations

import re

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.go.go_interface_satisfaction import STATUS_COMPLETE, STATUS_EMPTY

_MAX_PROMOTION_DEPTH = 8

HIT_METHOD = "method"
HIT_INTERFACE = "interface"
HIT_EXTERNAL_METHOD = "external_method"
HIT_EXTERNAL_INTERFACE = "external_interface"
HIT_BUILTIN_ERROR = "builtin_error"
_HIT_FIELD = "field"

BUILTIN_ERROR_DISPATCH_OWNER = "ext:error"


def _ref_tuple(ref: Any) -> Optional[Tuple[str, str, bool]]:
    if not isinstance(ref, Mapping) or not ref.get("ok") or not ref.get("name"):
        return None
    return (str(ref.get("qualifier") or ""), str(ref["name"]), bool(ref.get("is_pointer")))


class GoStaticTypes:
    def __init__(self, gidx: Any, identity: Any) -> None:
        self._identity = identity
        # (pkg_key, name) -> [(rel_file, refs-or-None)]
        self._funcs: Dict[Tuple[str, str], List[Tuple[str, Optional[List[Optional[Tuple[str, str, bool]]]]]]] = {}
        self._vars: Dict[Tuple[str, str], List[Tuple[str, Optional[Tuple[str, str, bool]]]]] = {}
        # PVIZ-217: the raw goextract records, (pkg_key, name) -> [(rel_file, record)]
        self.func_decls: Dict[Tuple[str, str], List[Tuple[str, Mapping[str, Any]]]] = {}
        self.var_decls: Dict[Tuple[str, str], List[Tuple[str, Mapping[str, Any]]]] = {}
        self._methods: Dict[Tuple[str, str, str], List[Tuple[str, Mapping[str, Any]]]] = {}
        # PVIZ-234: (rel_file, local type id) -> goextract LocalTypeRef
        self.local_types: Dict[Tuple[str, str], Mapping[str, Any]] = {}
        parsed = getattr(gidx, "file_parsed", {}) or {}
        for rel_file in sorted(getattr(gidx, "file_pkg", {}) or {}):
            key = identity.file_pkg_key.get(rel_file)
            gp = parsed.get(rel_file)
            if not key or gp is None:
                continue
            for fr in getattr(gp, "func_results", None) or ():
                if not isinstance(fr, Mapping) or not fr.get("name"):
                    continue
                refs = None if fr.get("generic") else [_ref_tuple(r) for r in (fr.get("results") or ())]
                self._funcs.setdefault((key, str(fr["name"])), []).append((rel_file, refs))
                self.func_decls.setdefault((key, str(fr["name"])), []).append((rel_file, fr))
            for vd in getattr(gp, "var_decls", None) or ():
                if not isinstance(vd, Mapping) or not vd.get("name"):
                    continue
                self._vars.setdefault((key, str(vd["name"])), []).append((rel_file, _ref_tuple(vd.get("type"))))
                self.var_decls.setdefault((key, str(vd["name"])), []).append((rel_file, vd))
            for ms in getattr(gp, "method_sigs", None) or ():
                if isinstance(ms, Mapping) and ms.get("recv") and ms.get("name"):
                    self._methods.setdefault((key, str(ms["recv"]), str(ms["name"])), []).append((rel_file, ms))
            for lt in getattr(gp, "local_types", None) or ():
                if isinstance(lt, Mapping) and lt.get("id"):
                    self.local_types[(rel_file, str(lt["id"]))] = lt

    def _meaning(self, rel_file: str, ref: Optional[Tuple[str, str, bool]]) -> Any:
        if ref is None:
            return None
        q, name, _ptr = ref
        if not q:
            return ("local", self._identity.file_pkg_key.get(rel_file), name)
        return ("ref", self._identity.import_target_key(rel_file, q) or self._identity.external_import_path(rel_file, q), name)

    def function_results(self, pkg_key: Optional[str], func: str) -> Optional[Tuple[str, List[Optional[Tuple[str, str, bool]]]]]:
        """(declaring file, per-value refs; None entry = not a named type)."""
        decls = self._funcs.get((pkg_key or "", func)) if pkg_key else None
        if not decls or any(refs is None for _f, refs in decls):
            return None
        first_file, first = decls[0]
        sig = [self._meaning(first_file, r) for r in first]
        for f, refs in decls[1:]:
            if len(refs) != len(first) or [self._meaning(f, r) for r in refs] != sig:
                return None
        return first_file, list(first)

    def method_results(self, pkg_key: str, recv: str, method: str) -> Optional[List[Tuple[str, List[str]]]]:
        """PVIZ-217: [(declaring file, rendered declared results)] of every
        declaration of method recv.method (build-tag variants: the caller
        requires agreement); None for an unknown or generic-receiver method."""
        decls = self._methods.get((pkg_key, recv, method))
        if not decls:
            return None
        out: List[Tuple[str, List[str]]] = []
        for rel_file, ms in decls:
            sig = ms.get("sig") if isinstance(ms.get("sig"), Mapping) else {}
            results = [str(r or "") for r in (sig.get("results") or ())]
            if ms.get("recv_generic"):
                # PVIZ-234: a generic receiver's result is typed only when it
                # names none of the receiver's type parameters (helpers
                # before PASS-91 list none: never typed).
                params = ms.get("recv_type_params")
                if not isinstance(params, list) or not params:
                    return None
                results = [r if not names_type_param(r, params) else "" for r in results]
            out.append((rel_file, results))
        return out

    def var_type(self, pkg_key: Optional[str], name: str) -> Optional[Tuple[str, Tuple[str, str, bool]]]:
        decls = self._vars.get((pkg_key or "", name)) if pkg_key else None
        if not decls or any(ref is None for _f, ref in decls):
            return None
        first_file, first = decls[0]
        m = self._meaning(first_file, first)
        if any(self._meaning(f, r) != m for f, r in decls[1:]):
            return None
        return first_file, first


@dataclass(frozen=True)
class PromotionHit:
    kind: str
    depth: int
    owner_key: str  # package key (internal) or import path (external)
    owner_name: str
    file: Optional[str] = None  # declaring file of an internal method / field
    dispatch_owner: Optional[str] = None
    external: Any = None  # go_external_symbols.ExternalLookup
    # PVIZ-217: a field hit's rendered type, in the declaring file's context
    # (internal) or, with field_path, in that external package's context.
    field_type: Optional[str] = None
    field_path: Optional[str] = None


_UNKNOWN = ("unknown",)


class GoPromotionResolver:
    def __init__(self, iface_model: Any, provider: Any = None) -> None:
        self._model = iface_model
        self._ident = iface_model.identity
        self._provider = provider

    def root(self, rel_file: str, qualifier: str, type_name: str) -> Optional[Tuple[str, str]]:
        """(pkg_key, name) of an internal, singly-declared NON-interface
        named type referenced as `qualifier.type_name` in `rel_file`; None
        when the resolver does not apply (the caller keeps its previous
        classification)."""
        ref = self._ident.resolve_type_ref(rel_file, qualifier, type_name)
        if ref is None or ref[0] != "internal":
            return None
        key = ref[1][: -(len(type_name) + 1)]
        found = self._model._type_decl(key, type_name)
        if found is None:
            return None
        kind = str(found[1].get("kind") or "")
        if kind in ("interface", "alias"):
            return None
        return key, type_name

    def legacy_allowed(self, rel_file: str, qualifier: str, type_name: str) -> bool:
        """Whether the pre-PASS-72 one-hop same-package embed rule may run
        for a type `root()` declined: not for a type declared more than once
        whose declarations embed different types (build-tag variants such as
        `struct{ bigEndian }` / `struct{ littleEndian }` -- PVIZ-199)."""
        if qualifier:
            key = self._ident.import_target_key(rel_file, qualifier)
        else:
            key = self._ident.file_pkg_key.get(rel_file)
        decls = self._model._types.get(key, {}).get(type_name, ()) if key else ()
        if len(decls) <= 1:
            return True
        shapes = {
            tuple((str(e.get("qualifier") or ""), str(e.get("name") or ""), bool(e.get("ok")))
                  for e in (td.get("embeds") or ()) if isinstance(e, Mapping))
            for _f, td in decls
        }
        return len(shapes) == 1

    def _embed_entry(self, decl_file: str, pkg_key: str, em: Mapping[str, Any]) -> Tuple[Any, ...]:
        name = str(em.get("name") or "")
        if not em.get("ok") or not name:
            return _UNKNOWN
        q = str(em.get("qualifier") or "")
        if q:
            target = self._ident.import_target_key(decl_file, q)
            if target:
                return ("int", target, name)
            ext = self._ident.external_import_path(decl_file, q)
            return ("ext", ext, name, decl_file) if ext else _UNKNOWN
        if name == "error" and self._model._types.get(pkg_key, {}).get("error") is None:
            return ("error",)
        return ("int", pkg_key, name)

    def resolve(self, root_key: str, root_name: str, method: str) -> Optional[PromotionHit]:
        hit = self._walk(root_key, root_name, method)
        return None if hit is None or hit.kind == _HIT_FIELD else hit

    def embed_entries(self, decl_file: str, embeds: Sequence[Any]) -> List[Tuple[Any, ...]]:
        """PVIZ-234: walk entries of the embedded fields `embeds` (goextract
        TypeEmbedRef) written in repository file decl_file; a function-local
        or unrenderable embed is unknown."""
        key = self._ident.file_pkg_key.get(decl_file) or ""
        out: List[Tuple[Any, ...]] = []
        for em in embeds or ():
            if not isinstance(em, Mapping) or em.get("local") or not key:
                out.append(_UNKNOWN)
            else:
                out.append(self._embed_entry(decl_file, key, em))
        return out

    def resolve_from(self, entries: List[Tuple[Any, ...]], method: str) -> Optional[PromotionHit]:
        """PVIZ-234: the selector walk from embedded-field entries at depth 1."""
        hit = self._walk_level(entries, method, 1)
        return None if hit is None or hit.kind == _HIT_FIELD else hit

    def resolve_field_from(self, entries: List[Tuple[Any, ...]], field: str) -> Optional[PromotionHit]:
        hit = self._walk_level(entries, field, 1)
        return hit if hit is not None and hit.kind == _HIT_FIELD else None

    def resolve_field(self, root_key: str, root_name: str, field: str) -> Optional[PromotionHit]:
        """PVIZ-217: the field `field` of type root_key.root_name under the
        same selector rule (a method of that name at the winning depth, an
        ambiguity or an unknown shallower embed -> None)."""
        hit = self._walk(root_key, root_name, field)
        return hit if hit is not None and hit.kind == _HIT_FIELD else None

    def _walk(self, root_key: str, root_name: str, method: str) -> Optional[PromotionHit]:
        return self._walk_level([("int", root_key, root_name)], method, 0)

    def _walk_level(self, level: List[Tuple[Any, ...]], method: str, start: int) -> Optional[PromotionHit]:
        if not level:
            return None
        seen: set = set()
        for depth in range(start, _MAX_PROMOTION_DEPTH + 1):
            hits: List[PromotionHit] = []
            unknown = False
            nxt: List[Tuple[Any, ...]] = []
            here: set = set()
            for entry in level:
                tag = entry[0]
                if tag == "unknown":
                    unknown = True
                elif tag == "error":
                    if method == "Error":
                        hits.append(PromotionHit(HIT_BUILTIN_ERROR, depth, "", "error",
                                                 dispatch_owner=BUILTIN_ERROR_DISPATCH_OWNER))
                elif tag == "ext":
                    unknown |= self._external_level(entry, method, depth, hits, nxt)
                else:
                    _t, key, name = entry
                    if (key, name) in seen:
                        continue
                    here.add((key, name))
                    unknown |= self._internal_level(key, name, method, depth, hits, nxt)
            if len(hits) > 1:
                return None
            if hits:
                return hits[0]
            if unknown or not nxt:
                return None
            seen |= here
            level = nxt
        return None

    def _internal_level(self, key: str, name: str, method: str, depth: int,
                        hits: List[PromotionHit], nxt: List[Tuple[Any, ...]]) -> bool:
        """Members of internal type key.name at `depth`; returns True when
        they are unknown."""
        found = self._model._type_decl(key, name)
        if found is None:
            return True
        decl_file, td = found
        kind = str(td.get("kind") or "")
        if kind == "alias":
            return True
        if kind == "interface":
            iset = self._model.interfaces.get((key, name))
            if iset is None or iset.status not in (STATUS_COMPLETE, STATUS_EMPTY):
                return True
            if any(req.method == method for req in iset.required.values()):
                hits.append(PromotionHit(HIT_INTERFACE, depth, key, name, dispatch_owner=iset.owner_qualified))
            return False
        methods, conflicts, _generic = self._model._declared_methods(key, name)
        if method in conflicts:
            return True
        if method in methods:
            hits.append(PromotionHit(HIT_METHOD, depth, key, name, file=methods[method][3]))
        elif method in {str(f) for f in (td.get("field_names") or ())}:
            ftype = next(
                (str(f.get("type") or "") for f in (td.get("fields") or ())
                 if isinstance(f, Mapping) and f.get("name") == method),
                None,
            )
            hits.append(PromotionHit(_HIT_FIELD, depth, key, name, file=decl_file, field_type=ftype or None))
        if kind != "struct":
            # A defined non-struct type (`type T2 T1`, `type L []X`) gets
            # no promoted members we model.
            if method not in methods:
                nxt.append(_UNKNOWN)
            return False
        params = td.get("type_params") if isinstance(td.get("type_params"), list) else ()
        for em in td.get("embeds") or ():
            if isinstance(em, Mapping):
                if not em.get("qualifier") and em.get("name") in params:
                    # PVIZ-234: a type parameter is not a package-level type
                    # (defensive: Go rejects an embedded type parameter).
                    nxt.append(_UNKNOWN)
                    continue
                nxt.append(self._embed_entry(decl_file, key, em))
        return False

    def _external_level(self, entry: Tuple[Any, ...], method: str, depth: int,
                        hits: List[PromotionHit], nxt: List[Tuple[Any, ...]]) -> bool:
        _t, path, name, ctx_file = entry
        provider = self._provider
        if provider is None:
            return True
        member = provider.direct_member(path, name, method, ctx_file=ctx_file)
        if member is None:
            return True
        kind, lookup = member
        if kind == "method":
            hits.append(PromotionHit(HIT_EXTERNAL_METHOD, depth, lookup.import_path, lookup.type_name, external=lookup))
        elif kind == "interface":
            hits.append(PromotionHit(HIT_EXTERNAL_INTERFACE, depth, lookup.import_path, lookup.type_name,
                                     dispatch_owner=lookup.symbol, external=lookup))
        elif kind == "field":
            info = lookup if isinstance(lookup, tuple) else None  # (path, rendered type)
            hits.append(PromotionHit(_HIT_FIELD, depth, path, name,
                                     field_type=info[1] if info else None, field_path=info[0] if info else None))
        elif kind == "absent_deeper":
            nxt.append(_UNKNOWN)  # external embeds are not expanded here
        return False


def results_for_position(results: Sequence[Any], index: int, count: int) -> Optional[Any]:
    """The declared result at `index` when the declaration has exactly
    `count` values (count 0 = the single-value form: exactly one)."""
    want = count if count >= 2 else 1
    if len(results) != want or not (0 <= index < want):
        return None
    return results[index]


_TOKEN_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def names_type_param(text: Any, params: Sequence[Any]) -> bool:
    """PVIZ-234: whether a goextract-rendered type text depends on one of
    the type parameters `params`: an unqualified `{P}` token outside the
    type arguments of an instantiation (`*{Box}[{P}]` is the generic type
    Box whatever P is; `[]{P}`, `func()({P})` are not)."""
    if not text or not params:
        return False
    names = {str(p) for p in params}
    t = str(text)
    stack: List[bool] = []  # True = instantiation arguments
    i = 0
    while i < len(t):
        c = t[i]
        if c == "[":
            stack.append(i > 0 and t[i - 1] == "}")
        elif c == "]":
            if stack:
                stack.pop()
        elif c == "{":
            m = _TOKEN_RE.match(t, i)
            if m is not None and m.group(1) in names and not any(stack):
                return True
        i += 1
    return False
