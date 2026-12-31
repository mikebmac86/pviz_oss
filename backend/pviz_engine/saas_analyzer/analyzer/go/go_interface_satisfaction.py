# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/go/go_interface_satisfaction.py
"""
Go structural interface satisfaction (PVIZ-077 / PASS-31).

Go interfaces are satisfied implicitly: a type T satisfies interface I iff
I's method set is a subset of T's method set. This module proves that
relation ONLY from complete structural evidence -- never from method-name
overlap -- using goextract's PVIZ-077 facts (`method_sigs`, `type_decls`,
`iface_assertions`) together with the package/import identity already
built by go_call_graph._build_go_index (no second resolution scheme).

Identity
--------
- Package key: the canonical Go package id (directory) used by every other
  Go fact. A directory holding two package clauses (`foo` + external test
  package `foo_test`) is split into `pkg[foo]` / `pkg[foo_test]` so their
  declarations never merge.
- Owner identity: `<package key>.<TypeName>` -- never a bare simple name.
- Method identity: the method name if exported, else `<package key>::name`
  (Go spec: unexported method names from different packages are always
  distinct).
- Type identity inside signatures: every named type token emitted by
  goextract (`{Name}` / `{q.Name}`) is resolved to `<package key>.Name`
  (internal), `ext:<import path>.Name` (external) or a predeclared type
  (`byte`->`uint8`, `rune`->`int32`, `any`->`interface{}`). A token that
  cannot be resolved exactly (type parameter, dot-import, type alias, unknown
  qualifier) makes that signature UNKNOWN: it can neither satisfy nor refute
  a requirement.

Method sets (Go spec "Method sets" + "Selectors"), one-hop
---------------------------------------------------------
- value form T : value-receiver methods declared on T, plus methods promoted
  from depth-1 embedded fields: value-receiver methods of an embedded `E`,
  all methods of an embedded `*E`, all methods of an embedded interface.
- pointer form *T: all methods declared on T, plus all methods promoted from
  any depth-1 embedded field.
- A promoted method counts only if no depth-0 field/method has that name
  and exactly one depth-1 field/method has it (otherwise the selector is
  shadowed/ambiguous and the method is NOT in the method set). If any
  depth-1 embed is not fully known (an embed qualified by a package that is
  not part of the repository, unknown/generic/alias parent, incomplete
  embedded interface),
  promotion is disabled for that type entirely: promoted methods could be
  ambiguous with unknown names, so nothing is claimed through them.
- Depth >= 2 promotion is not modeled (can only cause a missed relation,
  never a false one: shallower depths always win in Go).

Required method sets
--------------------
Direct interface methods plus the closure of embedded interfaces, ONLY when
every embedded element resolves to an internal interface (or the predeclared
`error`/`any`). Unresolved/external embeds -> `incomplete`; unions,
`~approximations`, `comparable`, embedded non-interface types ->
`unsupported_constraint`; type parameters -> `unsupported_generic`;
recursive embedding -> `cycle`; same method with different signatures ->
`conflict`. Satisfaction is only ever computed for `complete` sets.

Empty interfaces (`interface{}`, `any`-like) are `empty`: trivially
satisfied by every type, recorded once per interface, never expanded into
per-type relations.

Output is evidence only: it never creates call-graph edges and is never
consulted by dead-code analysis (see GO_INTERFACE_DEAD_CODE_SAFETY.md).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from analyzer_store.call_graph_types import make_symbol_id

GO_INTERFACE_SATISFACTION_SCHEMA_VERSION = "go_interface_satisfaction@v1"

_PREDECLARED: Dict[str, str] = {
    **{t: t for t in (
        "bool", "string", "int", "int8", "int16", "int32", "int64",
        "uint", "uint8", "uint16", "uint32", "uint64", "uintptr",
        "float32", "float64", "complex64", "complex128", "error",
    )},
    "byte": "uint8",
    "rune": "int32",
    "any": "interface{}",
}

_TOKEN_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)(?:\.([A-Za-z_][A-Za-z0-9_]*))?\}")

STATUS_COMPLETE = "complete"
STATUS_EMPTY = "empty"
STATUS_INCOMPLETE = "incomplete"
STATUS_UNSUPPORTED_CONSTRAINT = "unsupported_constraint"
STATUS_UNSUPPORTED_GENERIC = "unsupported_generic"
STATUS_CYCLE = "cycle"
STATUS_CONFLICT = "conflict"

# Worst-status-wins precedence when merging an interface with its embeds.
_STATUS_RANK = {
    STATUS_COMPLETE: 0, STATUS_EMPTY: 0, STATUS_INCOMPLETE: 1,
    STATUS_CONFLICT: 2, STATUS_CYCLE: 3,
    STATUS_UNSUPPORTED_GENERIC: 4, STATUS_UNSUPPORTED_CONSTRAINT: 5,
}

# Serialized-relation bounds (see GO_INTERFACE_SATISFACTION_MODEL.md "Output
# bounds"): structural satisfaction is inherently O(types x interfaces) in the
# worst case (e.g. many packages each declaring `String() string` types), so
# only relations an agent can act on are listed:
#   - same-package relations: always listed;
#   - cross-package relations: listed only when the two packages are
#     co-visible -- some internal package can name both types (one of the
#     two packages imports the other, or a third package imports both, the
#     usual Go wiring shape) -- otherwise only counted;
#   - at most _MAX_LISTED_PER_INTERFACE relations per interface (sorted by
#     concrete owner identity), the remainder counted;
#   - at most _MAX_LISTED_TOTAL relations overall, same-package relations
#     first, then cross-package, each in (interface, concrete) order.
# Counts are always exact (per interface, by reason); nothing is silently
# dropped.
_MAX_LISTED_PER_INTERFACE = 64
_MAX_LISTED_TOTAL = 5000

FORM_VALUE = "value"
FORM_POINTER = "pointer"


def _is_exported(name: str) -> bool:
    return bool(name) and name[0].isupper()


@dataclass
class _Requirement:
    method: str
    signature: str
    declared_in: str  # owner_qualified of the interface that declares it


@dataclass
class InterfaceMethodSet:
    package: str
    name: str
    file: str
    status: str
    reasons: List[str]
    required: Dict[str, _Requirement]  # method identity key -> requirement

    @property
    def owner_qualified(self) -> str:
        return f"{self.package}.{self.name}"


@dataclass
class _Provider:
    method: str
    identity: str
    signature: Optional[str]  # None => unknown signature
    receiver: str  # "value" | "pointer" | "interface"
    via: str  # declared | embedded_value | embedded_pointer | embedded_interface
    provider_owner: str  # owner_qualified of the declaring type/interface
    provider_symbol: Optional[str]


@dataclass
class ConcreteMethodSet:
    package: str
    name: str
    file: str
    # method identity -> provider, per form; a name present in `uncertain`
    # is in neither set (ambiguous/conflicting/unknown).
    value: Dict[str, _Provider] = field(default_factory=dict)
    pointer: Dict[str, _Provider] = field(default_factory=dict)
    uncertain: Set[str] = field(default_factory=set)
    promotion_disabled_reason: str = ""
    # True when a method could still be promoted from depth >= 2 (an
    # embedded parent itself embeds something) or via an underlying named
    # type (`type T2 T1`): a missing method is then "uncertain", never a
    # definite negative.
    deeper_promotion_possible: bool = False

    @property
    def owner_qualified(self) -> str:
        return f"{self.package}.{self.name}"


class GoInterfaceModel:
    """Package-qualified interface/concrete method-set model plus the
    indexed structural satisfaction relation. Built once per analysis from a
    go_call_graph._GoIndex; every public output is sorted (deterministic,
    independent of file discovery order)."""

    def __init__(self, gidx: Any) -> None:
        self._gidx = gidx
        self.file_pkg_key: Dict[str, str] = {}
        self._pkg_id_target_key: Dict[str, Optional[str]] = {}
        self._file_internal_q: Dict[str, Dict[str, str]] = {}
        # pkg_key -> internal package keys it imports
        self.pkg_imports: Dict[str, Set[str]] = {}
        self._file_external_q: Dict[str, Dict[str, str]] = {}
        # pkg_key -> type name -> [(rel_file, type_decl)]
        self._types: Dict[str, Dict[str, List[Tuple[str, Mapping[str, Any]]]]] = {}
        # pkg_key -> recv -> [(rel_file, method_sig)]
        self._methods: Dict[str, Dict[str, List[Tuple[str, Mapping[str, Any]]]]] = {}
        self._assertions: List[Tuple[str, Mapping[str, Any]]] = []
        self.interfaces: Dict[Tuple[str, str], InterfaceMethodSet] = {}
        self.concretes: Dict[Tuple[str, str], ConcreteMethodSet] = {}
        self.satisfier_totals: Dict[str, int] = {}
        self.unlisted: Dict[str, Dict[str, int]] = {}
        self._closure_cache: Dict[Tuple[str, str], Tuple[str, List[str], Dict[str, _Requirement]]] = {}
        self.stats: Dict[str, int] = {}
        self._build_identity()
        self._build_interfaces()
        self._build_concretes()

    # ------------------------------------------------------------------ identity

    def _build_identity(self) -> None:
        # PASS-63: package/import identity is the shared substrate
        # (go_package_identity.GoPackageIdentity), also used by Go method
        # ownership (PVIZ-078) and the external-symbol provider (PVIZ-079).
        from analyzer.go.go_package_identity import GoPackageIdentity

        gidx = self._gidx
        parsed = getattr(gidx, "file_parsed", {}) or {}
        ident = GoPackageIdentity(gidx)
        self.identity = ident
        self.file_pkg_key = ident.file_pkg_key
        self._pkg_id_target_key = ident.pkg_id_target_key
        self._file_internal_q = ident.file_internal_q
        self._file_external_q = ident.file_external_q
        self.pkg_imports = ident.pkg_imports

        for rel_file in sorted(gidx.file_pkg):
            key = self.file_pkg_key[rel_file]
            gp = parsed.get(rel_file)
            if gp is None:
                continue
            for td in getattr(gp, "type_decls", None) or ():
                if isinstance(td, Mapping) and td.get("name"):
                    self._types.setdefault(key, {}).setdefault(str(td["name"]), []).append((rel_file, td))
            for ms in getattr(gp, "method_sigs", None) or ():
                if isinstance(ms, Mapping) and ms.get("recv") and ms.get("name"):
                    self._methods.setdefault(key, {}).setdefault(str(ms["recv"]), []).append((rel_file, ms))
            for a in getattr(gp, "iface_assertions", None) or ():
                if isinstance(a, Mapping):
                    self._assertions.append((rel_file, a))

    def import_target_key(self, rel_file: str, qualifier: str) -> Optional[str]:
        """Package key of an INTERNAL import qualifier in `rel_file`, or None."""
        return self.identity.import_target_key(rel_file, qualifier)

    def _type_decl(self, pkg_key: str, name: str) -> Optional[Tuple[str, Mapping[str, Any]]]:
        """The single declaration of `name` in `pkg_key`; None if absent or
        declared more than once (e.g. build-tag variants -- identity of its
        structure is then not decidable syntactically)."""
        decls = self._types.get(pkg_key, {}).get(name)
        if not decls or len(decls) != 1:
            return None
        return decls[0]

    def _resolve_named(self, rel_file: str, qualifier: str, name: str) -> Optional[Tuple[str, str]]:
        """(pkg_key, name) of an INTERNAL named type reference, or None."""
        if qualifier:
            target = self.import_target_key(rel_file, qualifier)
            if target is None:
                return None
            return (target, name)
        return (self.file_pkg_key.get(rel_file, ""), name)

    def canonical_type(self, rel_file: str, text: str) -> Optional[str]:
        pkg_key = self.file_pkg_key.get(rel_file, "")
        failed = False

        def _sub(m: "re.Match[str]") -> str:
            nonlocal failed
            first, second = m.group(1), m.group(2)
            if second is None:
                decls = self._types.get(pkg_key, {}).get(first)
                if decls:
                    if any(str(td.get("kind")) == "alias" for _, td in decls):
                        failed = True
                        return ""
                    return f"{pkg_key}.{first}"
                if first in _PREDECLARED:
                    return _PREDECLARED[first]
                failed = True  # type parameter / dot-import / undeclared
                return ""
            target = self.import_target_key(rel_file, first)
            if target is not None:
                decls = self._types.get(target, {}).get(second)
                if not decls or any(str(td.get("kind")) == "alias" for _, td in decls):
                    failed = True
                    return ""
                return f"{target}.{second}"
            ext = self._file_external_q.get(rel_file, {}).get(first)
            if ext:
                return f"ext:{ext}.{second}"
            failed = True
            return ""

        out = _TOKEN_RE.sub(_sub, text)
        return None if failed else out

    def canonical_signature(self, rel_file: str, sig: Any) -> Optional[str]:
        if not isinstance(sig, Mapping) or not sig.get("sig_ok"):
            return None
        params: List[str] = []
        for p in sig.get("params") or ():
            c = self.canonical_type(rel_file, str(p))
            if c is None:
                return None
            params.append(c)
        results: List[str] = []
        for r in sig.get("results") or ():
            c = self.canonical_type(rel_file, str(r))
            if c is None:
                return None
            results.append(c)
        if sig.get("variadic") and params:
            params[-1] = "..." + params[-1]
        return "func(" + ",".join(params) + ")(" + ",".join(results) + ")"

    @staticmethod
    def method_identity(pkg_key: str, name: str) -> str:
        return name if _is_exported(name) else f"{pkg_key}::{name}"

    # ---------------------------------------------------------------- interfaces

    def _closure(self, pkg_key: str, name: str, stack: Tuple[Tuple[str, str], ...]) -> Tuple[str, List[str], Dict[str, _Requirement]]:
        key = (pkg_key, name)
        if key in stack:
            return STATUS_CYCLE, [f"embedding_cycle:{pkg_key}.{name}"], {}
        cached = self._closure_cache.get(key)
        if cached is not None:
            return cached
        found = self._type_decl(pkg_key, name)
        if found is None:
            res: Tuple[str, List[str], Dict[str, _Requirement]] = (
                STATUS_INCOMPLETE, [f"unresolved_interface:{pkg_key}.{name}"], {})
            self._closure_cache[key] = res
            return res
        rel_file, td = found
        owner_q = f"{pkg_key}.{name}"
        status = STATUS_COMPLETE
        reasons: List[str] = []
        required: Dict[str, _Requirement] = {}

        def worsen(st: str, reason: str) -> None:
            nonlocal status
            if _STATUS_RANK[st] > _STATUS_RANK[status]:
                status = st
            reasons.append(reason)

        def add(identity: str, req: _Requirement) -> None:
            prev = required.get(identity)
            if prev is None:
                required[identity] = req
            elif prev.signature != req.signature:
                worsen(STATUS_CONFLICT, f"conflicting_signatures:{req.method}")

        if str(td.get("kind")) != "interface":
            res = (STATUS_UNSUPPORTED_CONSTRAINT, [f"embedded_non_interface_type:{owner_q}"], {})
            self._closure_cache[key] = res
            return res
        if td.get("generic"):
            worsen(STATUS_UNSUPPORTED_GENERIC, "generic_interface")
        if td.get("iface_type_terms"):
            worsen(STATUS_UNSUPPORTED_CONSTRAINT, "union_or_approximation_type_terms")

        for m in td.get("iface_methods") or ():
            if not isinstance(m, Mapping) or not m.get("name"):
                continue
            mname = str(m["name"])
            sig = self.canonical_signature(rel_file, m.get("sig"))
            if sig is None:
                worsen(STATUS_INCOMPLETE, f"unrenderable_signature:{mname}")
                continue
            add(self.method_identity(pkg_key, mname), _Requirement(mname, sig, owner_q))

        for em in td.get("iface_embeds") or ():
            if not isinstance(em, Mapping) or not em.get("ok"):
                worsen(STATUS_INCOMPLETE, "unrenderable_embedded_element")
                continue
            q = str(em.get("qualifier") or "")
            en = str(em.get("name") or "")
            if not q and not self._types.get(pkg_key, {}).get(en):
                if en == "error":
                    add("Error", _Requirement("Error", "func()(string)", "error"))
                    continue
                if en == "any":
                    continue
                if en == "comparable":
                    worsen(STATUS_UNSUPPORTED_CONSTRAINT, "comparable_constraint")
                    continue
            target = self._resolve_named(rel_file, q, en)
            if target is None:
                ext = self._file_external_q.get(rel_file, {}).get(q) if q else None
                worsen(STATUS_INCOMPLETE, f"external_embedded_interface:{ext}.{en}" if ext else f"unresolved_embedded_interface:{q}.{en}")
                continue
            st, rs, req = self._closure(target[0], target[1], stack + (key,))
            if st not in (STATUS_COMPLETE, STATUS_EMPTY):
                worsen(st, f"embedded:{target[0]}.{target[1]}:{st}")
                reasons.extend(rs)
            for ident, r in req.items():
                add(ident, r)

        if status == STATUS_COMPLETE and not required:
            status = STATUS_EMPTY
        res = (status, sorted(set(reasons)), required)
        # A cycle result depends on the entry point of the walk; only cache
        # results computed from the top of a walk (stack empty).
        if not stack or status != STATUS_CYCLE:
            self._closure_cache[key] = res
        return res

    def _build_interfaces(self) -> None:
        for pkg_key in sorted(self._types):
            for name in sorted(self._types[pkg_key]):
                decls = self._types[pkg_key][name]
                if not any(str(td.get("kind")) == "interface" for _, td in decls):
                    continue
                file0 = sorted(f for f, _ in decls)[0]
                if len(decls) != 1:
                    self.interfaces[(pkg_key, name)] = InterfaceMethodSet(
                        pkg_key, name, file0, STATUS_CONFLICT, ["multiple_declarations"], {})
                    continue
                st, rs, req = self._closure(pkg_key, name, ())
                self.interfaces[(pkg_key, name)] = InterfaceMethodSet(pkg_key, name, file0, st, rs, req)

    # ---------------------------------------------------------------- concretes

    def _declared_methods(self, pkg_key: str, type_name: str) -> Tuple[Dict[str, Tuple[str, Optional[str], bool, str]], Set[str], bool]:
        """name -> (identity, signature|None, recv_ptr, rel_file); plus the set
        of conflicting names; plus whether any receiver is generic."""
        out: Dict[str, Tuple[str, Optional[str], bool, str]] = {}
        conflicts: Set[str] = set()
        generic = False
        for rel_file, ms in sorted(self._methods.get(pkg_key, {}).get(type_name, ()), key=lambda x: (x[0], int(x[1].get("line") or 0))):
            if ms.get("recv_generic"):
                generic = True
            name = str(ms["name"])
            sig = self.canonical_signature(rel_file, ms.get("sig"))
            entry = (self.method_identity(pkg_key, name), sig, bool(ms.get("recv_ptr")), rel_file)
            prev = out.get(name)
            if prev is None:
                out[name] = entry
            elif prev[1] is None or prev[1] != sig or prev[2] != entry[2]:
                conflicts.add(name)
        return out, conflicts, generic

    def _build_concretes(self) -> None:
        for pkg_key in sorted(self._types):
            for name in sorted(self._types[pkg_key]):
                found = self._type_decl(pkg_key, name)
                if found is None:
                    continue
                rel_file, td = found
                kind = str(td.get("kind"))
                if kind in ("interface", "alias") or td.get("generic"):
                    continue
                cms = self._concrete_method_set(pkg_key, name, rel_file, td)
                if cms is not None:
                    self.concretes[(pkg_key, name)] = cms

    def _concrete_method_set(self, pkg_key: str, name: str, rel_file: str, td: Mapping[str, Any]) -> Optional[ConcreteMethodSet]:
        owner_q = f"{pkg_key}.{name}"
        methods, conflicts, generic = self._declared_methods(pkg_key, name)
        if generic:
            return None
        cms = ConcreteMethodSet(pkg_key, name, rel_file)
        cms.deeper_promotion_possible = str(td.get("kind")) != "struct"
        cms.uncertain |= {methods[n][0] for n in conflicts}
        depth0 = set(methods) | {str(f) for f in (td.get("field_names") or ())}

        for mname, (ident, sig, recv_ptr, mfile) in methods.items():
            if mname in conflicts:
                continue
            prov = _Provider(mname, ident, sig, FORM_POINTER if recv_ptr else FORM_VALUE, "declared",
                             owner_q, make_symbol_id(mfile, qualifier_chain=[name], name=mname))
            cms.pointer[ident] = prov
            if not recv_ptr:
                cms.value[ident] = prov

        # depth-1 promotion
        embeds = [e for e in (td.get("embeds") or ()) if isinstance(e, Mapping)]
        if not embeds:
            return cms
        candidates: List[Tuple[str, _Provider, bool]] = []  # (selector name, provider, in_value_set)
        depth1_names: Dict[str, int] = {}
        disabled = ""
        for em in embeds:
            en = str(em.get("name") or "")
            if not em.get("ok") or not en:
                disabled = "unrenderable_embedded_field"
                break
            ppkg = pkg_key
            if em.get("qualifier"):
                # a type of another package of the repository (`pb.UnimplementedGreeterServer`): promoted like a
                # local embed, its unexported methods keeping their own package's identity. An external or
                # unknown package still disables promotion.
                ppkg = self.identity.import_target_key(rel_file, str(em.get("qualifier"))) or ""
                if not ppkg:
                    disabled = f"package_qualified_embed:{em.get('qualifier')}.{en}"
                    break
            pfound = self._type_decl(ppkg, en)
            if pfound is None:
                disabled = f"unresolved_embed:{en}"
                break
            pfile, ptd = pfound
            pkind = str(ptd.get("kind"))
            if pkind == "alias" or ptd.get("generic"):
                disabled = f"unsupported_embed:{en}"
                break
            parent_q = f"{ppkg}.{en}"
            if pkind == "interface":
                iset = self.interfaces.get((ppkg, en))
                if iset is None or iset.status not in (STATUS_COMPLETE, STATUS_EMPTY):
                    disabled = f"incomplete_embedded_interface:{en}"
                    break
                for ident, req in iset.required.items():
                    depth1_names[req.method] = depth1_names.get(req.method, 0) + 1
                    candidates.append((req.method, _Provider(
                        req.method, ident, req.signature, "interface", "embedded_interface",
                        req.declared_in, None), True))
                continue
            if ptd.get("embeds") or pkind != "struct":
                cms.deeper_promotion_possible = True
            pmethods, pconf, pgeneric = self._declared_methods(ppkg, en)
            if pgeneric:
                disabled = f"unsupported_embed:{en}"
                break
            for f in ptd.get("field_names") or ():
                depth1_names[str(f)] = depth1_names.get(str(f), 0) + 1
            for mname, (ident, sig, recv_ptr, mfile) in pmethods.items():
                depth1_names[mname] = depth1_names.get(mname, 0) + 1
                if mname in pconf:
                    cms.uncertain.add(ident)
                    continue
                via = "embedded_pointer" if em.get("is_pointer") else "embedded_value"
                in_value = bool(em.get("is_pointer")) or not recv_ptr
                candidates.append((mname, _Provider(
                    mname, ident, sig, FORM_POINTER if recv_ptr else FORM_VALUE, via, parent_q,
                    make_symbol_id(mfile, qualifier_chain=[en], name=mname)), in_value))

        if disabled:
            cms.promotion_disabled_reason = disabled
            return cms
        for sel, prov, in_value in candidates:
            if sel in depth0:
                continue  # shadowed by a depth-0 field/method
            if depth1_names.get(sel, 0) != 1:
                cms.uncertain.add(prov.identity)  # ambiguous selector at depth 1
                continue
            if prov.identity in cms.uncertain:
                continue
            cms.pointer.setdefault(prov.identity, prov)
            if in_value:
                cms.value.setdefault(prov.identity, prov)
        return cms

    # -------------------------------------------------------------- evaluation

    def evaluate(self, iface: Tuple[str, str], concrete: Tuple[str, str], form: str) -> Tuple[str, List[str]]:
        """("satisfied" | "not_satisfied" | "uncertain", detail). Point query
        used for assertions and introspection; the bulk relation uses the
        index in `satisfactions()`."""
        iset = self.interfaces.get(iface)
        if iset is None:
            return "uncertain", ["interface_not_internal"]
        if iset.status == STATUS_EMPTY:
            return "satisfied", []
        if iset.status != STATUS_COMPLETE:
            return "uncertain", [f"interface_{iset.status}"]
        cms = self.concretes.get(concrete)
        if cms is None:
            return "uncertain", ["concrete_not_modeled"]
        mset = cms.value if form == FORM_VALUE else cms.pointer
        missing: List[str] = []
        unknown: List[str] = []
        for ident, req in sorted(iset.required.items()):
            prov = mset.get(ident)
            if prov is None:
                if ident in cms.uncertain or cms.promotion_disabled_reason or cms.deeper_promotion_possible:
                    unknown.append(req.method)
                else:
                    missing.append(req.method)
            elif prov.signature is None:
                unknown.append(req.method)
            elif prov.signature != req.signature:
                missing.append(req.method)
        if missing:
            return "not_satisfied", missing
        if unknown:
            return "uncertain", unknown
        return "satisfied", []

    def satisfactions(self) -> List[Dict[str, Any]]:
        """Every (complete, non-empty internal interface, internal concrete
        type) pair whose required method set is structurally contained in the
        concrete type's value and/or pointer method set. Indexed by
        (method identity, signature) and seeded from the rarest requirement,
        so cost is bounded by candidate-set sizes, not types x interfaces."""
        index: Dict[Tuple[str, str], Dict[str, Set[Tuple[str, str]]]] = {}
        for ckey, cms in self.concretes.items():
            for form, mset in ((FORM_VALUE, cms.value), (FORM_POINTER, cms.pointer)):
                for ident, prov in mset.items():
                    if prov.signature is None:
                        continue
                    index.setdefault((ident, prov.signature), {}).setdefault(form, set()).add(ckey)

        out: List[Dict[str, Any]] = []
        candidate_checks = 0
        self.unlisted = {}
        pending: List[Tuple[bool, Tuple[str, str], Tuple[str, str], List[str]]] = []
        for ikey in sorted(self.interfaces):
            iset = self.interfaces[ikey]
            if iset.status != STATUS_COMPLETE:
                continue
            reqs = sorted(iset.required.items())
            forms_by_type: Dict[Tuple[str, str], List[str]] = {}
            for form in (FORM_POINTER, FORM_VALUE):
                sets = [index.get((ident, r.signature), {}).get(form, set()) for ident, r in reqs]
                sets.sort(key=len)
                cands: Set[Tuple[str, str]] = set(sets[0]) if sets else set()
                candidate_checks += len(cands)
                for s in sets[1:]:
                    if not cands:
                        break
                    cands &= s
                for ckey in cands:
                    forms_by_type.setdefault(ckey, []).append(form)
            listed = 0
            total = 0
            unlisted = self.unlisted.setdefault(iset.owner_qualified, {
                "cross_package_not_co_visible": 0, "over_per_interface_cap": 0, "over_total_cap": 0,
            })
            # same-package satisfiers first so the per-interface cap never
            # hides a same-package relation behind cross-package ones
            for ckey in sorted(forms_by_type, key=lambda k: (k[0] != iset.package, k)):
                total += 1
                if ckey[0] != iset.package and not self._co_visible(ckey[0], iset.package):
                    unlisted["cross_package_not_co_visible"] += 1
                    continue
                if listed >= _MAX_LISTED_PER_INTERFACE:
                    unlisted["over_per_interface_cap"] += 1
                    continue
                listed += 1
                pending.append((ckey[0] != iset.package, ikey, ckey, sorted(forms_by_type[ckey])))
            self.satisfier_totals[iset.owner_qualified] = total
        pending.sort(key=lambda t: (t[0], t[1], t[2]))
        for cross, ikey, ckey, forms in pending[:_MAX_LISTED_TOTAL]:
            out.append(self._relation(self.interfaces[ikey], self.concretes[ckey], forms, ["structural_method_set"]))
        for cross, ikey, ckey, forms in pending[_MAX_LISTED_TOTAL:]:
            self.unlisted[self.interfaces[ikey].owner_qualified]["over_total_cap"] += 1
        self.unlisted = {k: v for k, v in self.unlisted.items() if any(v.values())}
        self.stats["candidate_checks"] = candidate_checks
        self._merge_assertions(out)
        out.sort(key=lambda r: (r["interface"]["owner_qualified"], r["concrete"]["owner_qualified"]))
        return out

    def _co_visible(self, a: str, b: str) -> bool:
        """Some internal package sees both `a` and `b` (itself or an import)."""
        seers = getattr(self, "_seers", None)
        if seers is None:
            seers = {}
            for pkg, imported in self.pkg_imports.items():
                seers.setdefault(pkg, set()).add(pkg)
                for t in imported:
                    seers.setdefault(t, set()).add(pkg)
            self._seers = seers
        return not seers.get(a, {a}).isdisjoint(seers.get(b, {b}))

    def _relation(self, iset: InterfaceMethodSet, cms: ConcreteMethodSet, forms: List[str], sources: List[str]) -> Dict[str, Any]:
        mset = cms.value if FORM_VALUE in forms else cms.pointer
        matched = []
        for ident, req in sorted(iset.required.items()):
            prov = mset.get(ident)
            if prov is None:
                continue
            m = {"method": req.method, "signature": req.signature, "provider_owner": prov.provider_owner,
                 "receiver": prov.receiver, "via": prov.via}
            if prov.provider_symbol:
                m["provider_symbol"] = prov.provider_symbol
            matched.append(m)
        return {
            "language": "go",
            "interface": {"package": iset.package, "name": iset.name, "owner_qualified": iset.owner_qualified, "file": iset.file},
            "concrete": {"package": cms.package, "name": cms.name, "owner_qualified": cms.owner_qualified, "file": cms.file},
            "forms": forms,
            "cross_package": iset.package != cms.package,
            "required_methods": [{"method": r.method, "signature": r.signature} for _, r in sorted(iset.required.items())],
            "matched_methods": matched,
            "evidence_sources": list(sources),
            "completeness": "complete",
        }

    def _merge_assertions(self, rels: List[Dict[str, Any]]) -> None:
        by_pair = {(r["interface"]["owner_qualified"], r["concrete"]["owner_qualified"]): r for r in rels}
        conflicts = 0
        asserted_only = 0
        for rel_file, a in sorted(self._assertions, key=lambda x: (x[0], int(x[1].get("line") or 0))):
            ik = self._resolve_named(rel_file, str(a.get("iface_qualifier") or ""), str(a.get("iface") or ""))
            ck = self._resolve_named(rel_file, str(a.get("type_qualifier") or ""), str(a.get("type_name") or ""))
            if ik is None or ck is None or ik not in self.interfaces or ck not in self.concretes:
                continue
            form = FORM_POINTER if a.get("is_pointer") else FORM_VALUE
            iset, cms = self.interfaces[ik], self.concretes[ck]
            pair = (iset.owner_qualified, cms.owner_qualified)
            rel = by_pair.get(pair)
            if rel is not None and form in rel["forms"]:
                if "compile_time_assertion" not in rel["evidence_sources"]:
                    rel["evidence_sources"].append("compile_time_assertion")
                continue
            verdict, detail = self.evaluate(ik, ck, form)
            if verdict == "not_satisfied":
                conflicts += 1  # assertion contradicts complete structural evidence: claim nothing
                continue
            if iset.status == STATUS_EMPTY:
                continue
            if rel is None:
                rel = self._relation(iset, cms, [form], ["compile_time_assertion"])
                rel["completeness"] = "asserted_structurally_unverified"
                rel["structural_status"] = f"{verdict}:{','.join(detail)}" if detail else verdict
                rels.append(rel)
                by_pair[pair] = rel
                asserted_only += 1
            elif form not in rel["forms"]:
                rel["forms"] = sorted(rel["forms"] + [form])
                rel["evidence_sources"] = sorted(set(rel["evidence_sources"]) | {"compile_time_assertion"})
                rel.setdefault("asserted_only_forms", []).append(form)
        self.stats["assertion_conflicts"] = conflicts
        self.stats["asserted_only_relations"] = asserted_only

    def interface_method_sets(self, satisfier_counts: Mapping[str, int]) -> List[Dict[str, Any]]:
        out = []
        for key in sorted(self.interfaces):
            iset = self.interfaces[key]
            rec: Dict[str, Any] = {
                "language": "go",
                "interface": {"package": iset.package, "name": iset.name, "owner_qualified": iset.owner_qualified, "file": iset.file},
                "status": iset.status,
                "required_methods": [{"method": r.method, "signature": r.signature, "declared_in": r.declared_in}
                                     for _, r in sorted(iset.required.items())],
            }
            if iset.reasons:
                rec["reasons"] = list(iset.reasons)
            if iset.status == STATUS_EMPTY:
                rec["trivially_satisfied_by_every_type"] = True
            elif iset.status == STATUS_COMPLETE:
                q = iset.owner_qualified
                rec["structural_satisfier_count"] = int(self.satisfier_totals.get(q, 0))
                rec["listed_relation_count"] = int(satisfier_counts.get(q, 0))
                if q in self.unlisted:
                    rec["unlisted_satisfiers"] = dict(self.unlisted[q])
            out.append(rec)
        return out

    # ------------------------------------------------------- call-graph helpers

    def interface_for_reference(self, rel_file: str, qualifier: str, type_name: str) -> Optional[InterfaceMethodSet]:
        key = self._resolve_named(rel_file, qualifier, type_name)
        if key is None:
            return None
        return self.interfaces.get(key)

    def embedded_interface_provider(self, rel_file: str, qualifier: str, type_name: str, method: str) -> Optional[str]:
        """If `type_name`'s method set contains `method` ONLY as an
        embedded-interface promotion (depth-1, unambiguous), return that
        interface's owner_qualified -- the call dispatches dynamically
        through the embedded interface value."""
        key = self._resolve_named(rel_file, qualifier, type_name)
        cms = self.concretes.get(key) if key else None
        if cms is None:
            return None
        prov = cms.pointer.get(self.method_identity(cms.package, method))
        if prov is None or prov.via != "embedded_interface":
            return None
        return prov.provider_owner

    def method_declaration(self, owner_qualified: str, method: str) -> Optional[Tuple[str, str, str]]:
        """Accuracy overhaul (Go, owner decision 2026-11-11 / fork patch 0124): (package key, interface name, file)
        of the ONE interface that declares `method` in the embedding closure of the repository interface
        `owner_qualified` -- the declared target of a call through a value of that interface. None when no
        interface of the repository declares it (an embedded interface of another module, or the predeclared
        `error`, may) or when two do."""
        pkg_key, _, name = owner_qualified.rpartition(".")
        decl = self._type_decl(pkg_key, name) if pkg_key else None
        if decl is None or str(decl[1].get("kind")) != "interface":
            return None
        found: Set[Tuple[str, str, str]] = set()
        self._collect_declarations(pkg_key, name, method, found, set())
        return next(iter(found)) if len(found) == 1 else None

    def _collect_declarations(self, pkg_key: str, name: str, method: str, found: Set[Tuple[str, str, str]],
                              seen: Set[Tuple[str, str]]) -> None:
        if (pkg_key, name) in seen:
            return
        seen.add((pkg_key, name))
        decl = self._type_decl(pkg_key, name)
        if decl is None or str(decl[1].get("kind")) != "interface":
            return
        rel_file, td = decl
        if any(isinstance(m, Mapping) and m.get("name") == method for m in td.get("iface_methods") or ()):
            found.add((pkg_key, name, rel_file))
        for em in td.get("iface_embeds") or ():
            if not isinstance(em, Mapping) or not em.get("ok"):
                continue
            target = self._resolve_named(rel_file, str(em.get("qualifier") or ""), str(em.get("name") or ""))
            if target is not None:
                self._collect_declarations(target[0], target[1], method, found, seen)


def build_interface_model(gidx: Any) -> GoInterfaceModel:
    return GoInterfaceModel(gidx)


def build_go_interface_satisfaction(*, idx: Any, bp: Any, module_path: Optional[str], repo_root: Any,
                                    go_index: Any = None) -> Dict[str, Any]:
    """Artifact payload: `interface_method_sets`, `interface_satisfactions`
    and summary `meta`. Merged into call_graph_go.json by go_run.py and into
    the bundle's `call_graph` section by builders_call_graph.py."""
    from analyzer.go.go_call_graph import _build_go_index
    from pathlib import Path

    # go_index: the analysis's shared _GoIndex (fork patch 0028, EL02 Gate E); None builds it.
    gidx = go_index if go_index is not None else _build_go_index(idx=idx, bp=bp, module_path=module_path, repo_root=Path(repo_root))
    model = build_interface_model(gidx)
    return payload_from_model(model)


def payload_from_model(model: GoInterfaceModel) -> Dict[str, Any]:
    rels = model.satisfactions()
    counts: Dict[str, int] = {}
    for r in rels:
        k = r["interface"]["owner_qualified"]
        counts[k] = counts.get(k, 0) + 1
    sets = model.interface_method_sets(counts)
    by_status: Dict[str, int] = {}
    for s in sets:
        by_status[s["status"]] = by_status.get(s["status"], 0) + 1
    # PVIZ-129 (PASS-44): well-known stdlib interface methods (dead-code
    # RUNTIME_HOOK policy evidence only -- never a relation or call edge).
    from analyzer.go.go_stdlib_interface_policy import (
        GO_STDLIB_INTERFACE_POLICY_VERSION,
        stdlib_interface_methods,
    )

    stdlib_methods = stdlib_interface_methods(model)
    return {
        "schema_version": GO_INTERFACE_SATISFACTION_SCHEMA_VERSION,
        "interface_method_sets": sets,
        "interface_satisfactions": rels,
        "stdlib_interface_methods": stdlib_methods,
        "meta": {
            "stdlib_interface_policy": GO_STDLIB_INTERFACE_POLICY_VERSION,
            "stdlib_interface_methods_total": len(stdlib_methods),
            "interfaces_total": len(sets),
            "interfaces_by_status": dict(sorted(by_status.items())),
            "concrete_types_modeled": len(model.concretes),
            "satisfactions_total": len(rels),
            "satisfactions_cross_package": sum(1 for r in rels if r["cross_package"]),
            "structural_satisfiers_total": sum(model.satisfier_totals.values()),
            "unlisted_cross_package_not_co_visible": sum(u["cross_package_not_co_visible"] for u in model.unlisted.values()),
            "unlisted_over_per_interface_cap": sum(u["over_per_interface_cap"] for u in model.unlisted.values()),
            "unlisted_over_total_cap": sum(u["over_total_cap"] for u in model.unlisted.values()),
            "max_listed_per_interface": _MAX_LISTED_PER_INTERFACE,
            "max_listed_total": _MAX_LISTED_TOTAL,
            "candidate_checks": int(model.stats.get("candidate_checks", 0)),
            "assertion_conflicts": int(model.stats.get("assertion_conflicts", 0)),
            "asserted_only_relations": int(model.stats.get("asserted_only_relations", 0)),
        },
    }
