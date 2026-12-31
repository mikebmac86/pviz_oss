# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ruby/ruby_ancestry.py
"""
Ruby owner tables and exact ancestry lookup (PASS-56 tables, PASS-66
PVIZ-143 / PVIZ-065).

`_RubyOwnerTables` (moved here from ruby_call_graph in PASS-66, re-exported
there) holds the exact repository facts: declared constants and their kinds,
method fq -> declaring files / Prism owner contexts, and dynamic method
definitions.

`RubyAncestry` builds explicit ancestor chains from rubyextract's
statement-exact `ancestry` facts (AncestryExtractor):

  - instance chain of a class C: prepended modules (last prepend first), C,
    included modules (last include first), then the superclass chain;
  - singleton chain of a class/module C: C's own singleton methods plus its
    `module_function` copies, extended modules (last extend first; `extend
    self` is C's own module chain), then -- for classes -- the superclass's
    singleton chain;
  - every module expands to its own prepends/self/includes.

Superclass and mixin spellings resolve only through the exact lexical
constant lookup (`_RubyOwnerTables.resolve_constant`, unique spelling) to an
internal class (superclass) or module (mixin). Anything else -- external or
unknown constants, `Struct.new(...)` superclasses, the implicit Object tail
-- is an OPEN ancestor. A lookup walks the chain level by level and is exact
only when the first level holding a definer holds exactly one definer and no
OPEN ancestor. Reaching an OPEN ancestor before any definer gives no answer
(the open ancestor might define the method).

Order is conservative: mixins of one owner declared in several files (load
order unknown), repeated modules (Ruby skips re-inclusion) and dynamic
evidence collapse levels or add OPEN. Owners whose ancestry the extractor
could not establish statically -- mixin calls outside direct body
statements, non-constant mixin arguments, foreign `X.include(M)` /
`X.class_eval { include M }`, `def self.included` / `inherited` hooks,
Concern-style `included do` blocks, payloads without `ancestry` -- carry
OPEN in their own level, so they and everything inheriting through them
never resolve by ancestry.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer_store.call_graph_types import CallStatus


def _s(value: Any) -> str:
    try:
        return str(value or "").strip()
    except Exception:
        return ""


_NO_ANCESTOR_HIT = object()


def _files_of(analysis: Any) -> Mapping[str, Any]:
    files = getattr(analysis, "files", None)
    if files is None and isinstance(analysis, Mapping):
        files = analysis
    return files or {}


_ATTR_VIAS = frozenset({"attr", "attr_reader", "attr_writer", "attr_accessor"})


class _RubyOwnerTables:
    """PASS-56: exact repository facts the bounded owner-call pass reads.

    `constant_kinds`: declared constant fq -> declaration kinds
    ("class"/"module"/"constant"); `fq_files` / `fq_contexts`: method fq ->
    declaring files / Prism owner contexts; `dyn_names` / `dyn_unknown`:
    define_method/alias/attr_* names per (owner, context). Accepts a
    RubyAnalysis or a plain `file -> RubyParsedFile` mapping."""

    def __init__(self, analysis: Any) -> None:
        self.constant_kinds: Dict[str, Set[str]] = {}
        # PASS-76: declared constant fq -> declaring files.
        self.constant_files: Dict[str, Set[str]] = {}
        self.fq_files: Dict[str, Set[str]] = {}
        self.fq_contexts: Dict[str, Set[str]] = {}
        self.fq_visibility: Dict[str, Set[str]] = {}
        self.dyn_names: Dict[Tuple[str, str], Set[str]] = {}
        self.dyn_unknown: Set[Tuple[str, str]] = set()
        # 2026-12-02: (owner, context, name) -> how the name is defined without a `def` (attr_reader, define_method..)
        self.dyn_vias: Dict[Tuple[str, str, str], Set[str]] = {}
        # PVIZ-223 (PASS-83): `<concern>::ClassMethods` modules created by
        # `class_methods do` blocks.
        self.class_methods_blocks: Set[str] = set()
        # PVIZ-243 (PASS-93): set by RubyAncestry once its chains exist --
        # (innermost cref, relative name) -> the ancestor constant, None for
        # an undecidable lookup, _NO_ANCESTOR_HIT when no ancestor declares it.
        self.ancestor_constant: Optional[Any] = None
        files = _files_of(analysis)
        for file_id in sorted(files.keys()):
            pf = files[file_id]
            for d in getattr(pf, "declarations", None) or ():
                fq = _s(getattr(d, "fq_name", None)) or _s(getattr(d, "name", None))
                if fq:
                    self.constant_kinds.setdefault(fq, set()).add(_s(getattr(d, "kind", None)))
                    self.constant_files.setdefault(fq, set()).add(file_id)
            for m in getattr(pf, "methods", None) or ():
                fq = _s(getattr(m, "fq_name", None))
                if fq:
                    self.fq_files.setdefault(fq, set()).add(file_id)
                    self.fq_contexts.setdefault(fq, set()).add(_s(getattr(m, "owner_context", None)))
                    self.fq_visibility.setdefault(fq, set()).add(_s(getattr(m, "visibility", None)) or "public")
            anc = getattr(pf, "ancestry", None)
            for rec in (anc.get("declarations") or ()) if isinstance(anc, Mapping) else ():
                # PVIZ-223 (PASS-83): a Concern `class_methods do` block
                # creates (or reopens) the module `<owner>::ClassMethods`.
                if isinstance(rec, Mapping) and rec.get("class_methods_block") and _s(rec.get("owner")):
                    cm = f"{_s(rec.get('owner'))}::ClassMethods"
                    self.constant_kinds.setdefault(cm, set()).add("module")
                    self.constant_files.setdefault(cm, set()).add(file_id)
                    self.class_methods_blocks.add(cm)
            for d in getattr(pf, "dynamic_method_defs", None) or ():
                owner = _s(d.get("owner"))
                context = _s(d.get("context"))
                name = _s(d.get("name"))
                if not owner or not context:
                    continue
                if name:
                    self.dyn_names.setdefault((owner, context), set()).add(name)
                    self.dyn_vias.setdefault((owner, context, name), set()).add(_s(d.get("via")))
                else:
                    self.dyn_unknown.add((owner, context))

    def constant_candidates(self, name: Any, owner: Any) -> List[str]:
        """Every declared spelling a constant reference could denote, innermost
        enclosing namespace first, then the root (`::A::B`: root only)."""
        text = _s(name)
        if not text:
            return []
        if text.startswith("::"):
            fq = text[2:]
            return [fq] if fq in self.constant_kinds else []
        owner_parts = [p for p in _s(owner).split("::") if p]
        hits: List[str] = []
        for i in range(len(owner_parts), 0, -1):
            candidate = "::".join(owner_parts[:i]) + f"::{text}"
            if candidate in self.constant_kinds and candidate not in hits:
                hits.append(candidate)
        if text in self.constant_kinds and text not in hits:
            hits.append(text)
        return hits

    def resolve_constant(
        self, name: Any, owner: Any, nesting: Optional[Sequence[str]] = None, cref_known: bool = False,
    ) -> Optional[str]:
        """Exact lexical constant identity, or None.

        `::A::B` is root-anchored. A relative `B` (or `B::C`) is tried in the
        caller owner's enclosing namespaces, innermost first, then at the
        root; it is exact only when exactly ONE of those spellings is a
        declared constant. Shadowing between several declared spellings and
        unknown constants stay unresolved -- never a bare-name or global
        uniqueness guess. Ancestor (superclass) constant scopes are not
        consulted.

        PVIZ-223 (PASS-83): with the reference's lexical `nesting` as
        written (rubyextract `lexical_nesting`, Ruby's `Module.nesting`,
        innermost first) a relative constant follows Ruby's cref rule: the
        FIRST nesting entry `N` with a declared `N::B` wins, even when other
        spellings (`::B`) are declared too; only namespaces actually opened
        around the reference count (`module A::B` does not open `A`). With
        no nesting hit the declared root spelling is the target (ancestor
        constant scopes are still not consulted, as before). An empty /
        absent nesting keeps the pre-PASS-83 rule.

        PVIZ-243 (PASS-93): after the lexical cref misses, the ancestors of
        the innermost cref entry are consulted (Ruby's `rb_const_get` order:
        lexical scopes, then `Module.nesting.first.ancestors`, then
        Object) through `RubyAncestry.ancestor_constant`: the first
        ancestor level declaring `A::B` wins; several declaring ancestors
        in one level, or an OPEN (external / unknown) ancestor before the
        declaring one, give None. With no declaring ancestor the root
        spelling is the target, as before. `cref_known=True` marks an
        EMPTY nesting as the known top-level cref (root only), e.g. the
        superclass of `class A::B < C` written at file scope."""
        text = _s(name)
        cref = [_s(n) for n in (nesting or ()) if _s(n)]
        if (cref or cref_known) and text and not text.startswith("::"):
            for n in cref:
                candidate = f"{n}::{text}"
                if candidate in self.constant_kinds:
                    return candidate
            if cref and self.ancestor_constant is not None:
                hit = self.ancestor_constant(cref[0], text)
                if hit is not _NO_ANCESTOR_HIT:
                    return hit
            if text in self.constant_kinds:
                return text
            return None
        hits = self.constant_candidates(name, owner)
        return hits[0] if len(hits) == 1 else None

    def constructible_class(self, constructed: Any, owner: str, context: str, self_rebound: bool) -> Optional[str]:
        """PVIZ-178: the exact class a `X.new` / bare `new` / `self.new`
        constructs. Only a constant declared solely as a class qualifies, and
        only when no internal `X.new` singleton method overrides the
        constructor (that would be a factory, whose result is not proven).
        A bare/`self.new` constructs the caller's own class only in a
        singleton context, outside self-rebinding scopes."""
        text = _s(constructed)
        if text == "self":
            cls = owner if context == "singleton" and owner and not self_rebound else None
        else:
            cls = self.resolve_constant(text, owner)
        if not cls or self.constant_kinds.get(cls) != {"class"}:
            return None
        if f"{cls}.new" in self.fq_files:
            return None
        return cls

    def classify(self, target_fq: str, owner: str, context: str) -> Optional[Tuple[str, str, Optional[str]]]:
        """(status, conflict_reason, declaring_file) for an exact owner method
        fq; None when it is declared nowhere internally."""
        files = self.fq_files.get(target_fq)
        if not files:
            return None
        if self.fq_contexts.get(target_fq, set()) != {context}:
            return CallStatus.AMBIGUOUS.value, "ruby_same_owner_context_conflict", None
        if len(files) > 1:
            return CallStatus.AMBIGUOUS.value, "ruby_target_declared_in_multiple_files", None
        if owner and (
            target_fq.rsplit("#" if context == "instance" else ".", 1)[-1] in self.dyn_names.get((owner, context), ())
            or (owner, context) in self.dyn_unknown
        ):
            return CallStatus.AMBIGUOUS.value, "ruby_same_owner_dynamic_definition_conflict", None
        return CallStatus.RESOLVED_INTERNAL.value, "", next(iter(files))


# ---------------------------------------------------------------------------
# PASS-66: ancestry
# ---------------------------------------------------------------------------

OPEN = ("<open>", "", "")

# Resolved-record reasons by how the definer was reached.
ANCESTRY_REASONS = {
    "own": "ruby_own_owner_method_call",
    "mixin": "ruby_mixin_method_call",
    "inherited": "ruby_inherited_method_call",
    "extend": "ruby_extended_module_method_call",
    "extend_self": "ruby_extend_self_method_call",
    "module_function": "ruby_module_function_call",
    "inherited_singleton": "ruby_inherited_singleton_method_call",
}

_CONCERN = "ActiveSupport::Concern"

_INCLUDER_HOOK_DEFS = frozenset({
    "included", "extended", "prepended", "append_features", "prepend_features", "extend_object",
})

# A verdict: (status, reason, target_fq, target_file, via)
Verdict = Tuple[str, str, Optional[str], Optional[str], str]


# Dynamic mixin sites (extractor `dynamic_mixin_sites`, "<op>@<self>") whose module Ruby inserts AFTER the class's own level:
# `include` with self the class (instance chain), `extend` with self the class or `include` into its singleton class (singleton
# chain). A `prepend`, or a mixin where self is an instance or unknown, keeps the whole-class taint.
_HOLE_SITES = frozenset({"include@class", "extend@class", "include@singleton_class"})


class _OwnerFacts:
    __slots__ = (
        "owner", "is_class", "superclass", "super_open", "prepends", "includes", "extends",
        "ordered", "module_function", "tainted", "taints_includers", "taints_subclasses",
        "concern", "events", "singleton_extends", "super_written", "super_external", "included_extends", "super_text",
        "include_hole", "extend_hole",
    )

    def __init__(self, owner: str, is_class: bool) -> None:
        self.owner = owner
        self.is_class = is_class
        self.superclass: Optional[str] = None
        self.super_open = True
        # The open superclass is certainly outside the repository: none written (Object), or one plain constant
        # that no repository constant can denote (StandardError). An unresolvable or dynamic one is not.
        self.super_external = False
        # accuracy overhaul: the written spelling of the one superclass no repository constant denotes (`ActiveRecord::Base`)
        self.super_text: Optional[str] = None
        self.prepends: List[Any] = []
        self.includes: List[Any] = []
        self.extends: List[Any] = []
        self.ordered = True
        self.module_function: Set[str] = set()
        self.tainted = False
        self.taints_includers = False
        self.taints_subclasses = False
        # accuracy overhaul (2026-12-11): a class whose only dynamic mixins are an `include` into itself (an unknown module goes
        # right after its own level in the instance chain) or an `extend` of itself / an `include` into its singleton class (right
        # after its own singleton level): an OPEN level there instead of tainting its own level, which no such module can shadow
        self.include_hole = False
        self.extend_hole = False
        # 2026-12-02: the modules this module's benign `included(base)` hook extends its includers with
        self.included_extends: List[Any] = []
        # PVIZ-209 (PASS-76): `extend ActiveSupport::Concern` (external).
        # Its inclusion hook includes the concern's dependencies (already
        # modeled as the module's own includes, same order), evaluates the
        # `included do` block (the extractor reports such blocks as
        # `includer_blocks` unless they are registration-DSL only) and
        # extends the includer with `ClassMethods` -- a singleton-side
        # effect only, so it opens includers' singleton chains, not their
        # instance chains.
        self.concern = False
        # PVIZ-223 (PASS-83): every resolved mixin event in statement order
        # (op, entry), and the singleton-side extends in effective order --
        # explicit `extend`s interleaved with the `ClassMethods` modules the
        # Concern inclusion hooks extend (see RubyAncestry._concern_extends).
        self.events: List[Tuple[str, Any]] = []
        self.singleton_extends: Optional[List[Any]] = None
        # PVIZ-222 (PASS-93): some declaration states a superclass (an
        # unresolved one is external / dynamic, not the implicit Object).
        self.super_written = False


def _parent_namespace(fq: str) -> str:
    return fq.rsplit("::", 1)[0] if "::" in fq else ""


def _record_crefs(rec: Mapping[str, Any]) -> Tuple[List[str], List[str], bool]:
    """PVIZ-243 (PASS-93): (body cref, superclass cref, known) of one
    ancestry declaration record (rubyextract `lexical_nesting`)."""
    raw = rec.get("lexical_nesting")
    if not isinstance(raw, list) or not raw:
        return [], [], False
    cref = [_s(n) for n in raw if _s(n)]
    return cref, cref[1:], True


class RubyAncestry:
    def __init__(self, analysis: Any, tables: Optional[_RubyOwnerTables] = None) -> None:
        self.tables = tables or _RubyOwnerTables(analysis)
        self.facts: Dict[str, _OwnerFacts] = {}
        self._chains: Dict[Tuple[str, str], List[List[Tuple[str, str, str]]]] = {}
        # owner -> [(file, line, index, ancestry record)] (PVIZ-205).
        self._records: Dict[str, List[Tuple[str, int, int, Mapping[str, Any]]]] = {}
        self._build(_files_of(analysis))
        # PVIZ-243 (PASS-93): constant lookups made after the chains exist
        # consult ancestors (the chains themselves were built without).
        self.tables.ancestor_constant = self.ancestor_constant

    # -- construction ---------------------------------------------------------

    def _kind(self, fq: str) -> str:
        kinds = self.tables.constant_kinds.get(fq)
        if kinds == {"class"}:
            return "class"
        if kinds == {"module"}:
            return "module"
        return ""

    def _build(self, files: Mapping[str, Any]) -> None:
        t = self.tables
        records: Dict[str, List[Tuple[str, int, int, Mapping[str, Any]]]] = {}
        missing: Set[str] = set()
        foreign_targets: Set[str] = set()
        for file_id in sorted(files.keys()):
            pf = files[file_id]
            anc = getattr(pf, "ancestry", None)
            if not isinstance(anc, Mapping):
                # No statement-exact facts (old payload / failed parse): every
                # class/module this file declares is open.
                for d in getattr(pf, "declarations", None) or ():
                    fq = _s(getattr(d, "fq_name", None)) or _s(getattr(d, "name", None))
                    if fq:
                        missing.add(fq)
                continue
            for idx, rec in enumerate(anc.get("declarations") or ()):
                if not isinstance(rec, Mapping):
                    continue
                owner = _s(rec.get("owner"))
                if owner:
                    records.setdefault(owner, []).append((file_id, int(rec.get("line") or 0), idx, rec))
            for fm in anc.get("foreign_mixins") or ():
                if isinstance(fm, Mapping):
                    # 2026-12-02: `X.include(M)` with constant modules and one target X is X's include, recorded
                    # like a declaration of X in this file (several files: order unknown, as for any reopened
                    # class); anything else taints every spelling the target could denote.
                    cands = t.constant_candidates(fm.get("target"), fm.get("scope_owner"))
                    mods = [t.resolve_constant(m, _s(fm.get("scope_owner"))) for m in fm.get("mixins") or ()]
                    # 2026-12-03 (review): not from a test or spec file: `Shipment.include(TestPayload)` in
                    # spec/support/ is loaded by the test run only, so production calls must not see it
                    in_tests = any(seg in ("spec", "test", "tests", "features") for seg in str(file_id).split("/")[:-1])
                    if fm.get("mixins") and len(cands) == 1 and all(mods) and not in_tests:
                        events = [{"op": _s(fm.get("op")), "target": "::" + str(m), "line": fm.get("line")}
                                  for m in reversed(mods)]
                        records.setdefault(next(iter(cands)), []).append(
                            (file_id, int(fm.get("line") or 0), 10_000, {"owner": next(iter(cands)), "events": events,
                                                                         "foreign": True}))
                    else:
                        foreign_targets.update(cands)

        # accuracy overhaul (2026-12-11): a test or spec file reopening a class the application declares (`class Sinatra::Base;
        # include Minitest::Assertions` in test/test_helper.rb) is loaded by the test run only -- like a test file's foreign mixin
        # above, it does not shape the production class's chain
        def _in_tests(fid: str) -> bool:
            return any(seg in ("spec", "test", "tests", "features") for seg in str(fid).split("/")[:-1])

        for owner, recs in list(records.items()):
            if any(not _in_tests(r[0]) for r in recs) and any(_in_tests(r[0]) for r in recs):
                records[owner] = [r for r in recs if not _in_tests(r[0])]
        self._records = records
        for owner, recs in records.items():
            kind = self._kind(owner)
            if not kind:
                continue
            f = _OwnerFacts(owner, kind == "class")
            recs.sort(key=lambda r: (r[0], r[1], r[2]))
            event_files = {r[0] for r in recs if r[3].get("events")}
            f.ordered = len(event_files) <= 1
            supers: Set[str] = set()
            super_bad = False
            ext_supers: Set[str] = set()
            super_maybe_internal = False
            for _file, _line, _idx, rec in recs:
                # PVIZ-243 (PASS-93): class-body constant references follow
                # the written cref (`lexical_nesting`; absent in older
                # payloads -> the PASS-76 owner rule).
                body_cref, outer_cref, known = _record_crefs(rec)
                sup = _s(rec.get("superclass"))
                if sup:
                    f.super_written = True
                    resolved = (
                        t.resolve_constant(sup, _parent_namespace(owner), outer_cref, cref_known=known)
                        if sup != "<dynamic>" else None
                    )
                    if resolved and self._kind(resolved) == "class" and resolved != owner:
                        supers.add(resolved)
                    else:
                        super_bad = True
                        if sup != "<dynamic>" and not t.constant_candidates(sup, _parent_namespace(owner)):
                            ext_supers.add(sup)
                        else:
                            super_maybe_internal = True
                for ev in rec.get("events") or ():
                    if not isinstance(ev, Mapping):
                        continue
                    op = _s(ev.get("op"))
                    target = _s(ev.get("target"))
                    if target == "self":
                        resolved = owner if kind == "module" else None
                    else:
                        resolved = t.resolve_constant(target, owner, body_cref, cref_known=known)
                        if resolved and self._kind(resolved) != "module":
                            resolved = None
                    entry = resolved or OPEN
                    if op in ("include", "prepend", "extend"):
                        f.events.append((op, entry))
                    if op == "include":
                        f.includes.append(entry)
                    elif op == "prepend":
                        f.prepends.append(entry)
                    elif op == "extend":
                        if (
                            kind == "module" and target.lstrip(":") == _CONCERN
                            and not t.constant_candidates(target, owner)
                        ):
                            f.concern = True  # PVIZ-209: known external hook, see _OwnerFacts.
                        else:
                            f.extends.append(entry)
                f.module_function.update(_s(n) for n in rec.get("module_function") or () if _s(n))
                hook_defs = {_s(h) for h in rec.get("hook_defs") or ()}
                # 2026-12-02: a hook whose body changes nothing (or only `base.extend(X)` with constants) leaves its
                # includers / subclasses exact; the extended modules are the includers' singleton mixins
                bodies = {_s(b.get("name")): b for b in rec.get("hook_bodies") or () if isinstance(b, Mapping)}

                def _benign(h: str) -> bool:
                    b = bodies.get(h)
                    return bool(b is not None and b.get("benign"))

                for h in hook_defs & _INCLUDER_HOOK_DEFS:
                    if _benign(h) and h == "included":
                        for x in bodies[h].get("base_extends") or ():
                            r = t.resolve_constant(_s(x), owner, body_cref, cref_known=known)
                            if r and self._kind(r) == "module":
                                f.included_extends.append(r)
                            else:
                                f.included_extends.append(OPEN)
                _sites = {_s(x) for x in rec.get("dynamic_mixin_sites") or ()}
                if (kind == "class" and rec.get("dynamic_mixins") and not rec.get("module_function_dynamic")
                        and _sites and _sites <= _HOLE_SITES):
                    f.include_hole = f.include_hole or "include@class" in _sites
                    f.extend_hole = f.extend_hole or bool(_sites & {"extend@class", "include@singleton_class"})
                elif rec.get("dynamic_mixins") or rec.get("module_function_dynamic"):
                    f.tainted = True
                    f.taints_includers = True
                if any(not _benign(h) for h in hook_defs & _INCLUDER_HOOK_DEFS) or rec.get("includer_blocks"):
                    f.taints_includers = True
                if "inherited" in hook_defs and not _benign("inherited"):
                    f.taints_subclasses = True
            if kind == "class" and not super_bad and len(supers) <= 1:
                f.superclass = next(iter(supers), None)
                # No stated superclass: the implicit Object tail is open.
                f.super_open = f.superclass is None
            if kind == "class" and not supers and not super_maybe_internal and len(ext_supers) <= 1:
                f.super_external = True
                if len(ext_supers) == 1:
                    f.super_text = next(iter(ext_supers)).lstrip(":")
            if kind == "module" and any(e is OPEN for e in f.extends):
                # An external extend (e.g. a Concern) may hook inclusion.
                f.taints_includers = True
            if owner in missing or owner in foreign_targets:
                f.tainted = True
                f.taints_includers = True
            self.facts[owner] = f

        for owner in missing:
            if owner not in self.facts and self._kind(owner):
                f = _OwnerFacts(owner, self._kind(owner) == "class")
                f.tainted = f.taints_includers = True
                self.facts[owner] = f

        # PVIZ-223 (PASS-83): a `class_methods do` module with no declaration
        # record of its own is a plain module (no mixins).
        for cm in sorted(t.class_methods_blocks):
            if cm not in self.facts and self._kind(cm) == "module":
                self.facts[cm] = _OwnerFacts(cm, False)
        for owner in sorted(self.facts):
            f = self.facts[owner]
            # PVIZ-243 (PASS-93): a non-Concern MODULE including a Concern is
            # the base of that Concern's inclusion hook too (ActiveSupport
            # only defers the hook when the base is itself a Concern), so its
            # own singleton is extended with the Concern's ClassMethods; a
            # class including that module is not.
            if f.is_class or not f.concern:
                f.singleton_extends = self._concern_extends(f)

    def _concern_class_methods(self, q: str) -> Any:
        """PVIZ-223 (PASS-83): what `const_get(:ClassMethods) if
        const_defined?(:ClassMethods)` of Concern `q` yields: the module
        `q::ClassMethods` when declared (or created by `class_methods do`);
        None when provably absent (no `ClassMethods` declared under q, under
        any module in q's own mixin chain, or at the root, and that chain is
        fully internal); OPEN otherwise."""
        t = self.tables
        own = f"{q}::ClassMethods"
        kinds = t.constant_kinds.get(own)
        if kinds:
            return own if kinds == {"module"} and own in self.facts else OPEN
        if "ClassMethods" in t.constant_kinds:
            return OPEN
        for lvl in self._module_levels(q, "mixin", set()):
            for el in lvl:
                if el is OPEN:
                    return OPEN
                if el[0] != q and f"{el[0]}::ClassMethods" in t.constant_kinds:
                    return OPEN
        return None

    def _concern_hook_extends(self, q: Any, visiting: Set[str]) -> List[Any]:
        """Modules the inclusion of Concern `q` extends its includer with, in
        extension order: its dependencies' (Concerns `q` itself includes,
        included first) then its own `ClassMethods`."""
        f = self.facts.get(q) if q is not OPEN else None
        if f is None or f.is_class or not f.concern or q in visiting:
            return []
        visiting = visiting | {q}
        out: List[Any] = []
        for dep in f.includes:
            out += self._concern_hook_extends(dep, visiting)
        cm = self._concern_class_methods(q)
        if cm is not None:
            out.append(cm)
        return out

    def _concern_extends(self, f: _OwnerFacts) -> List[Any]:
        """Class (PVIZ-243: or non-Concern module) `f`'s singleton-side extends
        in statement order: explicit
        `extend X` events, and for every `include Q` of a Concern Q the
        modules Q's inclusion hook extends (`_concern_hook_extends`). A
        prepended Concern prepends its `ClassMethods` to the singleton class
        (not modeled: OPEN)."""
        out: List[Any] = []
        for op, entry in f.events:
            if op == "extend":
                out.append(entry)
            elif op == "include":
                out += self._concern_hook_extends(entry, set())
                m = self.facts.get(entry) if entry is not OPEN else None
                if m is not None and m.included_extends:
                    out += list(m.included_extends)   # 2026-12-02: `def self.included(b) b.extend(X) end`
            elif op == "prepend" and entry is not OPEN:
                m = self.facts.get(entry)
                if m is not None and not m.is_class and m.concern:
                    out.append(OPEN)
        return out

    # -- PVIZ-243 (PASS-93): ancestor constant scopes -----------------------------

    def ancestor_constant(self, cref0: str, text: str) -> Any:
        """The constant `text` as found in the ancestors of `cref0` (after
        `cref0` itself, which the lexical step already checked): the first
        level of its instance chain (a module: its own mixin levels) whose
        members declare `<member>::text`. Returns the fq, None when
        undecidable (several declaring members in one level, or an OPEN
        ancestor before the declaring one), or _NO_ANCESTOR_HIT."""
        f = self.facts.get(cref0)
        if f is None or not text:
            return _NO_ANCESTOR_HIT
        levels = self.chain(cref0, "instance") if f.is_class else self._module_levels(cref0, "own", set())
        kinds = self.tables.constant_kinds
        opened = False
        for lvl in levels:
            hits = set()
            open_here = False
            for el in lvl:
                if el is OPEN:
                    open_here = True
                    continue
                if el[0] == cref0 or el[1] != "instance":
                    continue
                cand = f"{el[0]}::{text}"
                if cand in kinds:
                    hits.add(cand)
            if len(hits) > 1 or (hits and (open_here or opened)):
                return None
            if hits:
                return next(iter(hits))
            opened = opened or open_here
        return _NO_ANCESTOR_HIT

    # -- ownership relations (PVIZ-205, PASS-75) -------------------------------

    def _parent_identity(
        self, spelling: str, scope: str, want: str, cref: Optional[Sequence[str]] = None, known: bool = False,
    ) -> Tuple[str, str]:
        """(parent, parent_resolution) of one superclass / mixin spelling:
        the exact lexical constant (`lexical_constant`) when exactly one
        declared spelling is visible and it is a `want` ("class"/"module");
        otherwise the raw spelling with why it is not an identity.
        PVIZ-243 (PASS-93): with the record's written cref the chain
        construction's own lookup decides."""
        if spelling == "<dynamic>":
            return spelling, "dynamic"
        if known:
            hit = self.tables.resolve_constant(spelling, scope, cref, cref_known=True)
            if hit is None:
                found = self.tables.constant_candidates(spelling, scope)
                return spelling, ("unresolved" if found else "external_constant")
            return (hit, "lexical_constant") if self._kind(hit) == want else (spelling, "unresolved")
        hits = self.tables.constant_candidates(spelling, scope)
        if len(hits) > 1:
            return spelling, "ambiguous"
        if not hits:
            return spelling, "external_constant"
        if self._kind(hits[0]) != want:
            return spelling, "unresolved"
        return hits[0], "lexical_constant"

    def parent_relations(self) -> List[Tuple[str, str, str, str, str]]:
        """PVIZ-205 (PASS-75): one-hop ownership relations from the
        statement-exact `ancestry` facts only -- a class's own `< Super`
        and the `include` / `prepend` statements directly in an owner's
        body (never one of a nested class/module, never a foreign
        `X.include(M)`). `extend` is a singleton mixin, not an instance
        supertype, and is not reported (as before). Returns sorted
        (file, owner, parent, parent_resolution, relation_kind) tuples with
        relation_kind "extends" / "include" / "prepend". The resolution
        mirrors the chain construction above: a superclass is looked up in
        the owner's enclosing namespace, a mixin from the owner itself."""
        out: Set[Tuple[str, str, str, str, str]] = set()
        for owner, recs in self._records.items():
            for file_id, _line, _idx, rec in recs:
                body_cref, outer_cref, known = _record_crefs(rec)
                sup = _s(rec.get("superclass"))
                if sup:
                    parent, how = self._parent_identity(sup, _parent_namespace(owner), "class", outer_cref, known)
                    if parent != owner:
                        out.add((file_id, owner, parent, how, "extends"))
                for ev in rec.get("events") or ():
                    if not isinstance(ev, Mapping):
                        continue
                    op = _s(ev.get("op"))
                    target = _s(ev.get("target"))
                    if op not in ("include", "prepend") or not target or target == "self":
                        continue
                    parent, how = self._parent_identity(target, owner, "module", body_cref, known)
                    if parent != owner:
                        out.add((file_id, owner, parent, how, op))
        return sorted(out)

    # -- linearization --------------------------------------------------------

    def _mixin_levels(self, targets: Sequence[Any], ordered: bool, via: str, visiting: Set[str]) -> List[List[Any]]:
        """Levels for a list of mixin events (effective order). Later events
        come first in the ancestor chain."""
        chains = [self._module_levels(m, via, visiting) for m in reversed(targets)]
        if ordered:
            return [lvl for chain in chains for lvl in chain]
        merged = [el for chain in chains for lvl in chain for el in lvl]
        return [merged] if merged else []

    def _module_levels(self, m: Any, via: str, visiting: Set[str]) -> List[List[Any]]:
        if m is OPEN or m in visiting:
            return [[OPEN]]
        f = self.facts.get(m)
        if f is None or f.is_class:
            return [[OPEN]]
        visiting = visiting | {m}
        own: List[Any] = [(m, "instance", via)]
        if f.tainted:
            own.append(OPEN)
        return (
            self._mixin_levels(f.prepends, f.ordered, via, visiting)
            + [own]
            + self._mixin_levels(f.includes, f.ordered, via, visiting)
        )

    def _includer_taint(self, levels: List[List[Any]]) -> bool:
        for lvl in levels:
            for el in lvl:
                if el is not OPEN and el[1] == "instance":
                    f = self.facts.get(el[0])
                    if f is not None and not f.is_class and f.taints_includers:
                        return True
        return False

    def _mixes_in_singleton_hook(self, owner: str) -> bool:
        """PVIZ-208 (PASS-76): a class including/prepending a module whose
        inclusion hook may extend the includer (`def self.included`, a
        Concern's `ClassMethods`, includer blocks, dynamic mixins) has an
        unknown singleton chain."""
        f = self.facts.get(owner)
        # PVIZ-243 (PASS-93): a module's own singleton chain is opened by
        # the same unmodeled hooks (before PASS-93 only classes were).
        if f is None:
            return False
        for lvl in self._mixin_levels(f.prepends, f.ordered, "mixin", {owner}) + self._mixin_levels(
            f.includes, f.ordered, "mixin", {owner},
        ):
            for el in lvl:
                if el is OPEN or el[1] != "instance":
                    continue
                m = self.facts.get(el[0])
                # PVIZ-223 (PASS-83): a Concern's inclusion hook is modeled
                # (its ClassMethods extend the includer, see
                # _concern_extends), so only unmodeled hooks open the chain.
                if m is not None and not m.is_class and m.taints_includers:
                    return True
        return False

    def _instance_levels(self, owner: str, via: str, visiting: Set[str]) -> List[List[Any]]:
        f = self.facts.get(owner)
        if f is None or not f.is_class or owner in visiting:
            return [[OPEN]]
        visiting = visiting | {owner}
        pre = self._mixin_levels(f.prepends, f.ordered, "mixin", visiting)
        inc = self._mixin_levels(f.includes, f.ordered, "mixin", visiting)
        own: List[Any] = [(owner, "instance", via)]
        if f.tainted or self._includer_taint(pre + inc):
            own.append(OPEN)
        if f.superclass and not f.super_open:
            sup_facts = self.facts.get(f.superclass)
            if sup_facts is not None and sup_facts.taints_subclasses:
                own.append(OPEN)
            tail = self._instance_levels(f.superclass, "inherited", visiting)
        else:
            tail = [[OPEN]]
        return pre + [own] + ([[OPEN]] if f.include_hole else []) + inc + tail

    def _singleton_levels(self, owner: str, via: str, visiting: Set[str]) -> List[List[Any]]:
        f = self.facts.get(owner)
        if f is None or owner in visiting:
            return [[OPEN]]
        visiting = visiting | {owner}
        own: List[Any] = [(owner, "singleton", via)]
        if not f.is_class:
            own.append((owner, "module_function", "module_function"))
        ext: List[List[Any]] = []
        # PVIZ-223 (PASS-83): Concern ClassMethods included (classes).
        targets = list(f.singleton_extends if f.singleton_extends is not None else f.extends)
        chains = []
        for m in reversed(targets):
            label = "extend_self" if m == owner else ("extend" if via == "own" else via)
            chains.append(self._module_levels(m, label, set()))
        if f.ordered:
            ext = [lvl for chain in chains for lvl in chain]
        else:
            merged = [el for chain in chains for lvl in chain for el in lvl]
            ext = [merged] if merged else []
        if f.tainted or self._includer_taint(ext) or self._mixes_in_singleton_hook(owner):
            own.append(OPEN)
        if f.is_class and f.superclass and not f.super_open:
            sup_facts = self.facts.get(f.superclass)
            if sup_facts is not None and sup_facts.taints_subclasses:
                own.append(OPEN)
            tail = self._singleton_levels(f.superclass, "inherited_singleton", visiting)
        else:
            tail = [[OPEN]]
        return [own] + ([[OPEN]] if f.extend_hole else []) + ext + tail

    def external_root(self, owner: str) -> Optional[str]:
        """The written spelling of the class outside the repository that `owner`'s superclass chain ends in (`Story < ApplicationRecord
        < ActiveRecord::Base` -> "ActiveRecord::Base"); None when the chain is dynamic, ambiguous or ends in the implicit Object."""
        seen: Set[str] = set()
        while owner and owner not in seen:
            seen.add(owner)
            f = self.facts.get(owner)
            if f is None or not f.is_class:
                return None
            if f.superclass:
                owner = f.superclass
                continue
            return f.super_text
        return None

    def chain(self, owner: str, context: str) -> List[List[Any]]:
        key = (owner, context)
        hit = self._chains.get(key)
        if hit is None:
            if context == "instance":
                levels = self._instance_levels(owner, "own", set())
            else:
                levels = self._singleton_levels(owner, "own", set())
            seen: Set[Tuple[str, str]] = set()
            dup = False
            for lvl in levels:
                for el in lvl:
                    if el is OPEN:
                        continue
                    k = (el[0], el[1])
                    if k in seen:
                        dup = True
                    seen.add(k)
            if dup:
                # Ruby skips a module already in the ancestry; its real
                # position is not modeled, so the order is unknown.
                levels = [[el for lvl in levels for el in lvl]]
            hit = levels
            self._chains[key] = hit
        return hit

    # -- lookup -----------------------------------------------------------------

    def _probe(self, el: Tuple[str, str, str], method: str) -> Optional[Tuple[str, ...]]:
        owner, kind, via = el
        t = self.tables
        if kind == "module_function":
            f = self.facts.get(owner)
            if f is None or method not in f.module_function:
                return None
            fq, ctx, dyn_ctx = f"{owner}#{method}", "instance", "instance"
        elif kind == "instance":
            fq, ctx, dyn_ctx = f"{owner}#{method}", "instance", "instance"
        else:
            fq, ctx, dyn_ctx = f"{owner}.{method}", "singleton", "singleton"
        if method in t.dyn_names.get((owner, dyn_ctx), ()) or (owner, dyn_ctx) in t.dyn_unknown:
            # 2026-12-02: the name is only an `attr_*` accessor of this owner (no `def`, no computed definition):
            # the target is known, it is the generated accessor, which has no symbol to draw an edge to
            if ((owner, dyn_ctx) not in t.dyn_unknown and not t.fq_files.get(fq)
                    and t.dyn_vias.get((owner, dyn_ctx, method), set()) <= _ATTR_VIAS):
                return ("conflict", "ruby_generated_attribute_accessor")
            return ("conflict", "ruby_ancestor_dynamic_definition_conflict")
        files = t.fq_files.get(fq)
        if not files:
            return None
        if t.fq_contexts.get(fq, set()) != {ctx}:
            return ("conflict", "ruby_same_owner_context_conflict")
        if len(files) > 1:
            return ("conflict", "ruby_target_declared_in_multiple_files")
        return ("ok", fq, next(iter(files)), via)

    def lookup(self, owner: str, method: str, context: str) -> Optional[Verdict]:
        """Exact ancestry verdict for `method` sent to an instance of class
        `owner` (context "instance") or to the class/module `owner` itself
        ("singleton"); None when the chain reaches an OPEN ancestor before
        any definer, or the owner has no facts."""
        if not owner or not method or owner not in self.facts:
            return None
        if context == "instance" and not self.facts[owner].is_class:
            return None
        return self._decide(self.chain(owner, context), method)

    def _decide(self, levels: Sequence[Sequence[Any]], method: str) -> Optional[Verdict]:
        """`lookup`'s level walk over `levels` (PVIZ-223: shared with
        `super_lookup`)."""
        for lvl in levels:
            hits: List[Tuple[str, ...]] = []
            conflicts: List[str] = []
            open_here = False
            for el in lvl:
                if el is OPEN:
                    open_here = True
                    continue
                r = self._probe(el, method)
                if r is None:
                    continue
                if r[0] == "conflict":
                    conflicts.append(r[1])
                else:
                    hits.append(r)
            if conflicts:
                return CallStatus.AMBIGUOUS.value, conflicts[0], None, None, ""
            targets = {(h[1], h[2]) for h in hits}
            if len(targets) > 1 or (targets and open_here):
                return CallStatus.AMBIGUOUS.value, "ruby_ancestry_order_unknown", None, None, ""
            if targets:
                h = hits[0]
                return CallStatus.RESOLVED_INTERNAL.value, ANCESTRY_REASONS.get(h[3], "ruby_mixin_method_call"), h[1], h[2], h[3]
            if open_here:
                return None
        return None

    def super_lookup(self, owner: str, method: str, context: str) -> Optional[Tuple[str, str, Optional[str], Optional[str], List[str]]]:
        """PVIZ-223 (PASS-83): where `super` inside `owner`'s own `method`
        (Prism context "instance" / "singleton") dispatches -- the next
        definer AFTER the owner's own level of the chain, decided with
        `lookup`'s exact level rule. Returns (status, reason, target_fq,
        target_file, possible fqs) or None (no facts, an OPEN element first
        or in the owner's own level, no definer):

          - a class owner: its own instance / singleton chain (a subclass
            receiver shares the tail after the owner) -> RESOLVED
            `ruby_super_method_call`, or the chain's AMBIGUOUS conflict;
          - a module's instance method: the target depends on the includer,
            so every exact receiver chain (RubyAncestry.dispatch_receivers:
            includers, prepending classes, extenders) is decided and the
            exact targets become possible callees of an AMBIGUOUS
            `ruby_module_super_possible` -- never an edge.

        PVIZ-243 (PASS-93): a module's own singleton method (`def self.m` /
        `class << self`) walks the module's singleton chain after its own
        level (that level also holds its `module_function` copies --
        methods of the same singleton class): extended modules, then the
        OPEN Module/Object tail, decided with the same level rule. The
        `module_function` copy of an instance method and `extend self`
        sends are not modeled."""
        f = self.facts.get(owner)
        if f is None or not method or context not in ("instance", "singleton"):
            return None
        if not f.is_class and context == "singleton":
            levels = self.chain(owner, "singleton")
            for i, lvl in enumerate(levels):
                if any(el is not OPEN and el[0] == owner and el[1] == "singleton" for el in lvl):
                    if any(el is OPEN or el[0] != owner for el in lvl):
                        return None  # tainted or collapsed (order-unknown) level
                    v = self._decide(levels[i + 1:], method)
                    if v is None:
                        return None
                    status, reason, fq, file_id, _via = v
                    if status == CallStatus.RESOLVED_INTERNAL.value:
                        return status, "ruby_super_method_call", fq, file_id, []
                    return status, reason, None, None, []
            return None
        me = (owner, "instance" if not f.is_class else context)
        if f.is_class:
            v = self._super_in(self.chain(owner, context), me, method)
            if v is None:
                # 2026-12-02: no repository definer after the owner's level and the only open ancestor is the
                # external superclass (or Object): the `super` reaches external code. It was UNRESOLVED.
                if self._super_reaches_only_external(owner, context, me, method):
                    return CallStatus.EXTERNAL.value, "ruby_super_external_ancestor", None, None, []
                return None
            status, reason, fq, file_id, _via = v
            if status == CallStatus.RESOLVED_INTERNAL.value:
                return status, "ruby_super_method_call", fq, file_id, []
            return status, reason, None, None, []
        if context != "instance":
            return None
        targets: Set[str] = set()
        exact: Set[Tuple[str, str]] = set()
        every_receiver_decided = True
        receivers = self.dispatch_receivers(owner, "instance")
        for cls, ctx in receivers:
            v = self._super_in(self.chain(cls, ctx), me, method)
            if v is not None and v[0] == CallStatus.RESOLVED_INTERNAL.value and v[2]:
                targets.add(v[2])
                if v[3]:
                    exact.add((v[2], v[3]))
                else:
                    every_receiver_decided = False
            else:
                every_receiver_decided = False
        if not targets:
            return None
        # 2026-12-02: every receiver of the module decides its `super`, and they all reach the same method: that
        # method is the callee whichever receiver runs it. It was AMBIGUOUS with that one possible callee.
        if receivers and every_receiver_decided and len(exact) == 1:
            fq, file_id = next(iter(exact))
            return CallStatus.RESOLVED_INTERNAL.value, "ruby_module_super_sole_target", fq, file_id, []
        return CallStatus.AMBIGUOUS.value, "ruby_module_super_possible", None, None, sorted(targets)

    def _super_reaches_only_external(self, owner: str, context: str, me: Tuple[str, str], method: str) -> bool:
        """True when `super` in `owner`'s `method` can only reach code outside the repository: the levels after
        the owner's own (a single-element level) are all known, none defines `method` or conflicts, and the chain
        ends in the one OPEN level of a superclass chain whose last class has `super_external` (no stated
        superclass, or one no repository constant can denote)."""
        levels = self.chain(owner, context)
        for i, lvl in enumerate(levels):
            if any(el is not OPEN and (el[0], el[1]) == me for el in lvl):
                if len(lvl) != 1:
                    return False
                rest = levels[i + 1:]
                break
        else:
            return False
        if not rest or list(rest[-1]) != [OPEN] or any(el is OPEN for lvl in rest[:-1] for el in lvl):
            return False
        if self._decide(rest[:-1], method) is not None:
            return False
        seen: Set[str] = set()
        cur = self.facts.get(owner)
        while cur is not None and cur.is_class and cur.superclass and not cur.super_open and cur.owner not in seen:
            seen.add(cur.owner)
            cur = self.facts.get(cur.superclass)
        return bool(cur is not None and cur.is_class and cur.super_open and cur.super_external and not cur.tainted)

    def _super_in(self, levels: Sequence[Sequence[Any]], me: Tuple[str, str], method: str) -> Optional[Verdict]:
        for i, lvl in enumerate(levels):
            if any(el is not OPEN and (el[0], el[1]) == me for el in lvl):
                if len(lvl) != 1:
                    return None  # OPEN or a collapsed (order-unknown) level
                return self._decide(levels[i + 1:], method)
        return None

    def subclasses_of(self, owner: str) -> List[str]:
        """Internal classes whose resolved superclass chain reaches `owner`
        (owner itself excluded), sorted."""
        out: List[str] = []
        for fq in sorted(self.facts):
            seen: Set[str] = set()
            cur = self.facts[fq]
            while cur is not None and cur.is_class and cur.superclass and not cur.super_open and cur.owner not in seen:
                seen.add(cur.owner)
                if cur.superclass == owner:
                    out.append(fq)
                    break
                cur = self.facts.get(cur.superclass)
        return out

    # -- PASS-76 (PVIZ-208 / PVIZ-182) dispatch helpers -------------------------

    def prepend_dispatch(self, owner: str, method: str) -> Optional[Tuple[str, str, Optional[str], Optional[str], List[str]]]:
        """PVIZ-208: how modules prepended to class `owner` change an instance
        send of `method` that would otherwise reach the directly declared
        `owner#method`. None when no prepended level decides anything (no
        prepends, or none defines `method` and none is OPEN). Otherwise
        (status, reason, target_fq, target_file, shadowed) where `shadowed`
        lists the fqs a `super` chain may still reach (always `owner#m`;
        `super` calls are not modeled):

          - exactly one prepended definer in the first deciding level ->
            RESOLVED to it (`ruby_prepended_method_call`);
          - several definers / a definer beside an OPEN element ->
            AMBIGUOUS `ruby_ancestry_order_unknown` (definers added to
            `shadowed`), a dynamic definition -> its conflict reason;
          - an OPEN prepended module (external / unknown) before any definer
            -> AMBIGUOUS `ruby_prepended_ancestor_open`.

        A chain collapsed into one level (repeated module) decides only when
        another non-OPEN member defines `method` (order unknown)."""
        f = self.facts.get(owner)
        if f is None or not f.is_class or not f.prepends or not method:
            return None
        own_fq = f"{owner}#{method}"
        levels = self.chain(owner, "instance")
        for lvl in levels:
            own_here = any(el is not OPEN and el[0] == owner and el[1] == "instance" for el in lvl)
            hits: List[Tuple[str, ...]] = []
            conflicts: List[str] = []
            open_here = False
            for el in lvl:
                if el is OPEN:
                    open_here = True
                    continue
                if el[0] == owner and el[1] == "instance":
                    continue
                r = self._probe(el, method)
                if r is None:
                    continue
                if r[0] == "conflict":
                    conflicts.append(r[1])
                else:
                    hits.append(r)
            if own_here:
                if len(levels) == 1 and (hits or conflicts):
                    return (CallStatus.AMBIGUOUS.value, "ruby_ancestry_order_unknown", None, None,
                            sorted({own_fq} | {h[1] for h in hits}))
                return None
            if conflicts:
                return CallStatus.AMBIGUOUS.value, conflicts[0], None, None, sorted({own_fq} | {h[1] for h in hits})
            targets = {(h[1], h[2]) for h in hits}
            if len(targets) > 1 or (targets and open_here):
                return (CallStatus.AMBIGUOUS.value, "ruby_ancestry_order_unknown", None, None,
                        sorted({own_fq} | {h[1] for h in hits}))
            if targets:
                fq, file_id = next(iter(targets))
                return CallStatus.RESOLVED_INTERNAL.value, "ruby_prepended_method_call", fq, file_id, [own_fq]
            if open_here:
                return CallStatus.AMBIGUOUS.value, "ruby_prepended_ancestor_open", None, None, [own_fq]
        return None

    def _receivers_index(self) -> Dict[Tuple[str, str], List[Tuple[str, str]]]:
        idx = getattr(self, "_recv_idx", None)
        if idx is None:
            idx = {}
            for cls in sorted(self.facts):
                if not self.facts[cls].is_class:
                    continue
                for ctx in ("instance", "singleton"):
                    seen: Set[Tuple[str, str]] = set()
                    for lvl in self.chain(cls, ctx):
                        for el in lvl:
                            if el is OPEN or el[1] == "module_function":
                                continue
                            key = (el[0], el[1])
                            if key in seen or (el[0] == cls and el[1] == ctx):
                                continue
                            seen.add(key)
                            idx.setdefault(key, []).append((cls, ctx))
            self._recv_idx = idx
        return idx

    def dispatch_receivers(self, owner: str, context: str) -> List[Tuple[str, str]]:
        """PVIZ-208: the other (class, lookup context) receivers a bare/`self`
        send inside a method of `owner` (Prism context `context`) can run
        on: for a class, its internal subclasses (polymorphic `self`); for a
        module's instance methods, every internal class whose instance chain
        includes it and every class whose singleton chain extends it. Only
        statement-exact chain membership counts."""
        if context not in ("instance", "singleton") or owner not in self.facts:
            return []
        return list(self._receivers_index().get((owner, context), ()))

    def instance_copy_evidence(self, owner: str, method: str) -> bool:
        """PVIZ-182: static evidence that the instance method `owner#method`
        is also callable as `owner.method` -- `module_function` (named or
        section) or `extend self` on the module itself."""
        f = self.facts.get(owner)
        if f is None or f.is_class:
            return False
        return method in f.module_function or owner in f.extends


# ---------------------------------------------------------------------------
# PVIZ-065: Rails DSL runtime-hook metadata
# ---------------------------------------------------------------------------

RAILS_HOOK_METADATA_KIND = "rails_dsl"
_ROUTE_VERBS = frozenset({"get", "post", "put", "patch", "delete", "root"})
# PVIZ-224 (PASS-83): `match` routes exist only with a literal `via:`.
_MATCH_VIAS = frozenset({"get", "post", "put", "patch", "delete", "options", "head", "all"})
# `get "photos/search"` shorthand (Rails Mapper#using_match_shorthand?).
_ROUTE_SHORTHAND = re.compile(r"^/?[-\w]+/[-\w/]+$")
_ROUTE_PATH_ACTION = re.compile(r"^[-\w]+$")
_ROUTE_TO = re.compile(r"^([a-z][a-z0-9_]*(?:/[a-z][a-z0-9_]*)*)#([a-z_][a-zA-Z0-9_]*[!?]?)$")
_ROUTE_SEGMENTS = re.compile(r"^[a-z][a-z0-9_]*(?:/[a-z][a-z0-9_]*)*$")
_ROUTE_ACTION = re.compile(r"^[a-z_][a-zA-Z0-9_]*[!?]?$")
# PVIZ-209 (PASS-76): the conventional actions of `resources` / `resource`.
_RESOURCES_ACTIONS = ("index", "show", "new", "create", "edit", "update", "destroy")
_RESOURCE_ACTIONS = ("show", "new", "create", "edit", "update", "destroy")
# `skip_<kind>` removes an inherited `<kind>` registration (prepend_/append_
# variants register the same kind).
_SKIP_VERBS = {
    "skip_before_action": "before_action",
    "skip_after_action": "after_action",
    "skip_around_action": "around_action",
}


def _callback_kind(verb: str) -> str:
    for prefix in ("prepend_", "append_"):
        if verb.startswith(prefix):
            return verb[len(prefix):]
    return verb


def _camelize_segment(seg: str, acronyms: Mapping[str, str]) -> str:
    return "".join(acronyms.get(p.lower(), p[:1].upper() + p[1:]) for p in seg.split("_") if p)


def _camelize_controller(path: str, acronyms: Optional[Mapping[str, str]] = None) -> str:
    """`admin/user_roles` -> `Admin::UserRolesController`; with a declared
    inflection acronym (`inflect.acronym "API"`) a matching word is spelled
    as declared (`api/keys` -> `API::KeysController`)."""
    acr = acronyms or {}
    return "::".join(_camelize_segment(seg, acr) for seg in path.split("/")) + "Controller"


# PVIZ-224 (PASS-83): ActiveSupport's default English plural rules, in
# definition order (the LAST matching rule applies). PVIZ-244 (PASS-93):
# together with the default irregulars and uncountables they seed an exact
# port of ActiveSupport::Inflector#pluralize (`_Inflector`), to which an
# app's `config/initializers` inflection rules are applied.
_PLURAL_RULES = (
    (r"$", "s"),
    (r"s$", "s"),
    (r"^(ax|test)is$", r"\1es"),
    (r"(octop|vir)us$", r"\1i"),
    (r"(octop|vir)i$", r"\1i"),
    (r"(alias|status)$", r"\1es"),
    (r"(bu)s$", r"\1ses"),
    (r"(buffal|tomat)o$", r"\1oes"),
    (r"([ti])um$", r"\1a"),
    (r"([ti])a$", r"\1a"),
    (r"sis$", "ses"),
    (r"(?:([^f])fe|([lr])f)$", r"\1\2ves"),
    (r"(hive)$", r"\1s"),
    (r"([^aeiouy]|qu)y$", r"\1ies"),
    (r"(x|ch|ss|sh)$", r"\1es"),
    (r"(matr|vert|ind)(?:ix|ex)$", r"\1ices"),
    (r"^(m|l)ouse$", r"\1ice"),
    (r"^(m|l)ice$", r"\1ice"),
    (r"^(ox)$", r"\1en"),
    (r"^(oxen)$", r"\1"),
    (r"(quiz)$", r"\1zes"),
)
_DEFAULT_IRREGULARS = (
    ("person", "people"), ("man", "men"), ("child", "children"), ("sex", "sexes"), ("move", "moves"),
    ("zombie", "zombies"),
)
_DEFAULT_UNCOUNTABLES = (
    "equipment", "information", "rice", "money", "species", "series", "fish", "sheep", "jeans", "police",
)
_PLURAL_WORD = re.compile(r"^[a-z][a-z_]*$")
# Ruby regex sources this port translates: no inline groups other than
# `(?:`, no anchors / escapes outside this set, flags "" or "i".
_RUBY_RX_ESCAPES = set("wdsbWDSB.\\-()[]^$|?*+{}/")
_RUBY_RX_BAD = re.compile(r"\(\?(?!:)")


def _ruby_regex(source: str, flags: str) -> Optional["re.Pattern[str]"]:
    """A Python pattern equivalent to the Ruby regex literal `/source/flags`
    for single-line words, or None when outside the translated subset."""
    if flags not in ("", "i") or _RUBY_RX_BAD.search(source):
        return None
    i = 0
    out: List[str] = []
    while i < len(source):
        if source[i] == "\\":
            nxt = source[i + 1] if i + 1 < len(source) else ""
            if nxt in ("A", "z", "Z"):
                # string anchors, the usual way an inflection rule pins a whole word (`/\A(medi)um\z/`):
                # Ruby's `\z` is Python's `\Z`; Ruby's `\Z` differs only before a final newline, which a
                # word does not have
                out.append("\\A" if nxt == "A" else "\\Z")
                i += 2
                continue
            if not nxt or nxt not in _RUBY_RX_ESCAPES:
                return None
            out.append(source[i:i + 2])
            i += 2
            continue
        out.append(source[i])
        i += 1
    source = "".join(out)
    try:
        return re.compile(source, re.I if flags == "i" else 0)
    except re.error as _exc:
        swallowed("analyzer/ruby/ruby_ancestry:_ruby_regex", _exc)
        return None


def _ruby_replacement(text: str) -> Optional[str]:
    """Ruby `sub` replacement -> Python: `\\N` group references only."""
    out: List[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            if i + 1 < len(text) and text[i + 1].isdigit():
                out.append(f"\\g<{text[i + 1]}>")
                i += 2
                continue
            return None
        out.append(ch)
        i += 1
    return "".join(out)


class _Inflector:
    """PVIZ-244 (PASS-93): ActiveSupport::Inflector's English plural state
    (`plurals` newest first, `uncountables`) and `pluralize`."""

    def __init__(self) -> None:
        self.plurals: List[Tuple["re.Pattern[str]", str]] = []
        self.uncountables: List[str] = []
        for pattern, repl in _PLURAL_RULES:
            self._plural(re.compile(pattern, re.I if pattern != "$" else 0), repl, None)
        for singular, plural in _DEFAULT_IRREGULARS:
            self.irregular(singular, plural)
        self.uncountable(*_DEFAULT_UNCOUNTABLES)

    def _delete(self, word: Optional[str]) -> None:
        """Ruby `Array#delete`: every occurrence."""
        if word is not None:
            self.uncountables = [u for u in self.uncountables if u != word]

    def _plural(self, rx: "re.Pattern[str]", repl: str, string_rule: Optional[str]) -> None:
        self._delete(string_rule)
        self._delete(repl)
        self.plurals.insert(0, (rx, repl))

    def irregular(self, singular: str, plural: str) -> None:
        self._delete(singular)
        self._delete(plural)
        s0, srest, p0, prest = singular[:1], singular[1:], plural[:1], plural[1:]
        if s0.upper() == p0.upper():
            self._plural(re.compile(f"({s0}){srest}$", re.I), "\\g<1>" + prest, None)
            self._plural(re.compile(f"({p0}){prest}$", re.I), "\\g<1>" + prest, None)
        else:
            self._plural(re.compile(f"{s0.upper()}(?i:{srest})$"), p0.upper() + prest, None)
            self._plural(re.compile(f"{s0.lower()}(?i:{srest})$"), p0.lower() + prest, None)
            self._plural(re.compile(f"{p0.upper()}(?i:{prest})$"), p0.upper() + prest, None)
            self._plural(re.compile(f"{p0.lower()}(?i:{prest})$"), p0.lower() + prest, None)

    def uncountable(self, *words: str) -> None:
        self.uncountables.extend(w.lower() for w in words)

    def apply_rule(self, rule: Sequence[Any]) -> bool:
        """One rubyextract inflection rule; False when it cannot be ported."""
        kind = _s(rule[0]) if rule else ""
        if kind == "irregular" and len(rule) == 3 and _s(rule[1]) and _s(rule[2]):
            self.irregular(_s(rule[1]), _s(rule[2]))
            return True
        if kind == "uncountable" and len(rule) > 1 and all(_s(w) for w in rule[1:]):
            self.uncountable(*[_s(w) for w in rule[1:]])
            return True
        if kind == "plural" and len(rule) == 4:
            source, repl, flags = _s(rule[1]), _ruby_replacement(_s(rule[2])), _s(rule[3])
            if not source or repl is None:
                return False
            if flags == "string":
                self._plural(re.compile(re.escape(source)), repl, source)
                return True
            rx = _ruby_regex(source, flags)
            if rx is None:
                return False
            self._plural(rx, repl, None)
            return True
        return False

    def pluralize(self, word: str) -> str:
        if not word or any(re.search(rf"\b{re.escape(u)}\Z", word, re.I) for u in self.uncountables):
            return word
        for rx, repl in self.plurals:
            new, n = rx.subn(repl, word, count=1)
            if n:
                return new
        return word


def _rails_plural(word: str, inflector: Optional["_Inflector"] = None) -> Optional[str]:
    """PVIZ-209: plural of a singular `resource :name` for its controller.
    PVIZ-224 (PASS-83): the default inflector's regular plural rules.
    PVIZ-244 (PASS-93): an exact port of ActiveSupport's `pluralize` with
    the default irregulars / uncountables (before PASS-93 those were
    refused) and, given an app `inflector`, its initializer rules. Only
    lowercase `[a-z_]` words are pluralized (anything else -> None)."""
    w = word.lower()
    if not w or word != w or not _PLURAL_WORD.match(w):
        return None
    return (inflector or _DEFAULT_INFLECTOR).pluralize(w)


_DEFAULT_INFLECTOR = _Inflector()


def _rails_underscore(const: str) -> str:
    """ActiveSupport `underscore` of a constant path (`API::KeysController`
    -> `api/keys_controller`)."""
    s = const.replace("::", "/")
    s = re.sub(r"([A-Z\d]+)([A-Z][a-z])", r"\1_\2", s)
    s = re.sub(r"([a-z\d])([A-Z])", r"\1_\2", s)
    return s.replace("-", "_").lower()


def _route_join(scope_module: str, controller: str) -> str:
    if controller.startswith("/"):
        return controller.lstrip("/")
    return f"{scope_module}/{controller}" if scope_module else controller


def _resource_controller(spec: Mapping[str, Any], plural_ok: Any) -> Optional[str]:
    """Controller path (relative to the route's module scope) of a
    `resources` / `resource` spec, or None when it is not exact."""
    explicit = _s(spec.get("controller"))
    if explicit:
        return explicit
    name = _s(spec.get("name"))
    if not name:
        return None
    if _s(spec.get("kind")) == "resources":
        return name
    # PVIZ-244 (PASS-93): `plural_ok` is True (default inflector), an app
    # `_Inflector`, or falsy (no pluralization: unported inflection rules).
    if not plural_ok:
        return None
    return _rails_plural(name, plural_ok if isinstance(plural_ok, _Inflector) else None)


def _route_targets(route: Mapping[str, Any], plural_ok: Any) -> List[Tuple[str, str, str]]:
    """(controller path, action, leaf) pairs one `config/routes.rb` route
    item names exactly. Routes in an opaque scope (any block that is not
    draw / namespace / scope / controller / resources / resource /
    member / collection / constraints / defaults, or a scope argument that
    is not a literal) name nothing; payloads without scope facts keep the
    PASS-66 rule (unscoped `to:` only)."""
    kind = _s(route.get("kind"))
    has_scope_facts = "scope_module" in route or "scope_opaque" in route or "scope_controller" in route
    if route.get("scoped") and not has_scope_facts:
        return []
    if route.get("scope_opaque") or route.get("options_dynamic"):
        return []
    module = _s(route.get("scope_module"))
    scope_controller = route.get("scope_controller") if isinstance(route.get("scope_controller"), Mapping) else None
    out: List[Tuple[str, str, str]] = []

    if kind in ("resources", "resource"):
        names = [_s(n) for n in route.get("names") or () if _s(n)] or ([_s(route.get("name"))] if _s(route.get("name")) else [])
        actions = _RESOURCES_ACTIONS if kind == "resources" else _RESOURCE_ACTIONS
        only = route.get("only")
        except_ = set(_s(a) for a in route.get("except") or ())
        if only is not None:
            actions = tuple(a for a in actions if a in {_s(x) for x in only})
        actions = tuple(a for a in actions if a not in except_)
        mod = module
        if _s(route.get("module_option")):
            mod = _route_join(mod, _s(route.get("module_option")))
        for name in names:
            ctrl = _resource_controller({"kind": kind, "name": name, "controller": route.get("controller")}, plural_ok)
            if ctrl and _ROUTE_SEGMENTS.match(ctrl.lstrip("/")):
                out.extend((_route_join(mod, ctrl), a, "resource_route") for a in actions)
        return out

    if kind == "match":
        # PVIZ-224 (PASS-83): a `match` without a literal `via:` is no route.
        via = route.get("via")
        if not isinstance(via, list) or not via or not all(_s(v) in _MATCH_VIAS for v in via):
            return []
    elif kind not in _ROUTE_VERBS:
        return []
    to = _s(route.get("to"))
    m = _ROUTE_TO.match(to.lstrip("/")) if to else None
    if m:
        return [(_route_join(module, ("/" if to.startswith("/") else "") + m.group(1)), m.group(2), "route")]
    action = _s(route.get("action")) or (to if to and "#" not in to else "")
    controller = _s(route.get("controller"))
    if not action and not to and scope_controller is not None and _s(scope_controller.get("kind")) in ("resources", "resource"):
        # `get :preview` inside `resources :photos do (member/collection) ... end`.
        action = _s(route.get("name"))
    name = _s(route.get("name"))
    if (
        not action and not to and not controller and scope_controller is not None
        and _s(scope_controller.get("kind")) == "controller" and _ROUTE_PATH_ACTION.match(name)
    ):
        # PVIZ-224 (PASS-83): `get :about` / `get "about"` inside
        # `controller :pages do` -> pages#about (Rails' default action).
        action = name.replace("-", "_")
    if (
        not action and not to and not controller and scope_controller is None and kind != "root"
        and _ROUTE_SHORTHAND.match(name) and not route.get("name_symbol")
    ):
        # PVIZ-224 (PASS-83): `get "photos/search"` -> photos#search.
        seg = name.strip("/").replace("-", "_")
        controller, _, action = seg.rpartition("/")
    if not action or not _ROUTE_ACTION.match(action):
        return []
    if not controller and scope_controller is not None:
        kind_c = _s(scope_controller.get("kind"))
        if kind_c == "controller":
            controller = _s(scope_controller.get("name"))
        elif kind_c in ("resources", "resource"):
            # The extractor folds a resource's `module:` into scope_module.
            controller = _resource_controller(scope_controller, plural_ok) or ""
    if not controller or not _ROUTE_SEGMENTS.match(controller.lstrip("/")):
        return []
    return [(_route_join(module, controller), action, "route")]


def ruby_rails_hook_metadata(
    analysis: Any, ancestry: Optional[RubyAncestry] = None, events: Optional[List[Dict[str, Any]]] = None,
) -> Dict[Tuple[str, str], Tuple[str, ...]]:
    """(declaring file, exact method fq) -> sorted DSL leaves that register it.

    FW-04 (campaign PVIZ-FRAMEWORK-20261020, pass F01): when `events` is a
    list, every successful credit is also appended to it as one registration
    event (target file/fq, leaf, and the registering site: callback verb +
    registering class + file/line, or the route item + controller#action).
    analyzer/framework/rails_adapter.py turns them into framework facts; the
    returned leaf map -- the method_ownership raw_metadata view -- is the
    projection of exactly these credits and is unchanged by recording them.

    Callback/validation verbs (`before_action :a, :b, if: :c`) written as
    direct class-body statements of class C name methods resolved through
    the instance ancestry of C AND of every internal subclass of C (the
    callback runs on subclass instances, where an override wins). Condition
    symbols get the leaf "callback_condition".

    PVIZ-209 (PASS-76):
      - a module's registration-only `included do ... end` block (Concern
        style) registers its verbs on every internal class whose own body
        `include`s / `prepend`s that module (statement-exact, resolved),
        and on their subclasses -- the same rule as a class-body verb;
      - `skip_<kind> :n` (unconditional: no only/except/if/unless) on class
        S removes the credit an ANCESTOR's `<kind> :n` registration would
        give through S and S's subclasses; condition symbols of any
        `skip_*` are `callback_condition`s;
      - routes: `to: "c#a"` / hash-rocket `"path" => "c#a"` / `root "c#a"`
        / `action:` + `controller:` options, with the controller path
        prefixed by enclosing `namespace` / `scope module:` blocks;
        `controller :c do ... end` and `resources` / `resource` blocks name
        the controller of their member routes; `resources :x` (7) /
        `resource :x` (6) conventional actions, honoring literal `only:` /
        `except:` / `controller:` / `module:`. Controller constants use
        declared `inflect.acronym` spellings; a singular `resource`
        pluralizes only by the certain `+s` rule and never when the app
        declares custom inflection rules. Leaves "route" / "resource_route".

    PVIZ-224 (PASS-83):
      - routes files of every Rails app root (`<root>config/routes.rb`, see
        RailsDslExtractor.routes_file_info) are credited, each app with its
        own inflection acronyms / custom rules (the inflections file's
        nearest app root);
      - `draw(:name)` expands the app's `config/routes/<name>.rb` routes in
        the draw call's scope (an undrawn file names nothing);
        `concern :c do ... end` templates expand where `concerns: [...]` /
        `concerns :c` use them (templates alone name nothing);
      - `match` routes with a literal `via:`; `get :about` / `get "about"`
        in a `controller :pages` block; the `get "photos/search"` path
        shorthand; `shallow do` blocks; the default inflector's regular
        plural rules for singular resources;
      - an unconditional `skip_<kind> :n` in the registering class itself
        removes that class's own registration when it follows it (a later
        line of the same file, or another file -- Rails rejects skipping a
        callback not yet defined).

    Only a public instance method resolved through the exactly declared
    controller class's ancestry counts as a route action. Only exact
    ancestry verdicts produce metadata -- never a bare method name, never a
    file/role convention."""
    files = _files_of(analysis)
    anc = ancestry or RubyAncestry(analysis)
    out: Dict[Tuple[str, str], Set[str]] = {}

    def credit(cls: str, name: str, leaf: str, public_only: bool = False, ctx: Optional[Dict[str, Any]] = None) -> None:
        v = anc.lookup(cls, name, "instance")
        if v is None or v[0] != CallStatus.RESOLVED_INTERNAL.value or not v[2] or not v[3]:
            return
        if public_only and anc.tables.fq_visibility.get(v[2], set()) != {"public"}:
            return
        out.setdefault((v[3], v[2]), set()).add(leaf)
        if events is not None and ctx is not None:
            events.append({**ctx, "file": v[3], "fq": v[2], "leaf": leaf, "receiver_class": cls, "name": name})

    # registering class -> hooks; module -> includer-block hooks; class ->
    # unconditional skips {(kind, name)}.
    class_hooks: List[Tuple[str, Mapping[str, Any], str]] = []
    module_hooks: Dict[str, List[Tuple[Mapping[str, Any], str]]] = {}
    # class -> {(kind, name): [(file, line), ...]} of unconditional skips.
    skips: Dict[str, Dict[Tuple[str, str], List[Tuple[str, int]]]] = {}
    # PVIZ-224 (PASS-83): per inflections file; resolved per app root below.
    inflection_files: List[Tuple[str, Mapping[str, Any]]] = []
    routes: List[Mapping[str, Any]] = []

    for file_id in sorted(files.keys()):
        pf = files[file_id]
        a = getattr(pf, "ancestry", None)
        if isinstance(a, Mapping):
            for rec in a.get("declarations") or ():
                if not isinstance(rec, Mapping):
                    continue
                owner = _s(rec.get("owner"))
                if not owner or owner not in anc.facts:
                    continue
                kind = _s(rec.get("kind"))
                hooks = [h for h in rec.get("hooks") or () if isinstance(h, Mapping)]
                if kind == "class":
                    class_hooks.extend((owner, h, file_id) for h in hooks)
                inc_hooks = [h for h in rec.get("includer_hooks") or () if isinstance(h, Mapping)]
                if kind == "module" and inc_hooks:
                    module_hooks.setdefault(owner, []).extend((h, file_id) for h in inc_hooks)

        dsl = getattr(getattr(pf, "rails", None), "dsl", None) or {}
        if isinstance(dsl, Mapping):
            infl = dsl.get("inflections")
            if isinstance(infl, Mapping):
                inflection_files.append((file_id, infl))
            routes.extend(
                (r if events is None else {**r, "_site_file": file_id})
                for r in dsl.get("routes") or () if isinstance(r, Mapping)
            )

    # Concern includer-block hooks become hooks of each direct includer.
    for cls in sorted(anc.facts):
        f = anc.facts[cls]
        if not f.is_class:
            continue
        for m in f.includes + f.prepends:
            if m is not OPEN and m in module_hooks:
                class_hooks.extend((cls, h, hf) for h, hf in module_hooks[m])

    for owner, h, hf in class_hooks:
        verb = _s(h.get("verb"))
        if verb in _SKIP_VERBS and not h.get("partial"):
            for n in h.get("names") or ():
                if _s(n):
                    skips.setdefault(owner, {}).setdefault((_SKIP_VERBS[verb], _s(n)), []).append(
                        (hf, int(h.get("line") or 0)),
                    )

    def skipped(cls: str, registrar: str, kind: str, name: str, reg_at: Tuple[str, int]) -> bool:
        cur: Optional[str] = cls
        seen: Set[str] = set()
        while cur and cur != registrar and cur not in seen:
            seen.add(cur)
            if (kind, name) in skips.get(cur, {}):
                return True
            f = anc.facts.get(cur)
            cur = f.superclass if f is not None and not f.super_open else None
        if cur == registrar:
            # PVIZ-224 (PASS-83): the registering class's own skip after
            # the registration (P76-OBS-5). PVIZ-244 (PASS-93): across files
            # the order is Zeitwerk load order -- the class's canonical file
            # (`app/<dir>/[concerns/]<underscore>.rb`) loads before any file
            # reopening it, so a skip in the canonical file precedes a
            # registration elsewhere (no effect); any other cross-file pair
            # keeps the conservative "skipped" answer.
            for sf, sl in skips.get(registrar, {}).get((kind, name), ()):
                if sf == reg_at[0]:
                    if sl > reg_at[1]:
                        return True
                    continue
                if _zeitwerk_canonical(sf, registrar) and not _zeitwerk_canonical(reg_at[0], registrar):
                    continue
                return True
        return False

    for owner, h, hf in sorted(class_hooks, key=lambda x: (x[0], _s(x[1].get("verb")), int(x[1].get("line") or 0), x[2])):
        verb = _s(h.get("verb"))
        receivers = [owner] + anc.subclasses_of(owner)
        is_skip = verb in _SKIP_VERBS
        kind = _callback_kind(verb)
        site = {"source": "callback", "verb": verb, "registrar_class": owner, "site_file": hf,
                "line": int(h.get("line") or 0)}
        for cls in receivers:
            ran = is_skip or not (h.get("names") or ())
            if not is_skip:
                for name in h.get("names") or ():
                    if not skipped(cls, owner, kind, _s(name), (hf, int(h.get("line") or 0))):
                        credit(cls, _s(name), verb, ctx=site)
                        ran = True
            # the `if:` / `unless:` of a callback is evaluated only where the callback still runs: a class
            # that skips every callback of this declaration does not receive its condition either
            if ran:
                for name in h.get("conditions") or ():
                    credit(cls, _s(name), "callback_condition", ctx=site)

    # PVIZ-224 (PASS-83): per Rails app root. PVIZ-244 (PASS-93): engine
    # route sets (`<Engine>.routes.draw` items) are credited apart.
    app_items = [r for r in routes if not _s(r.get("engine"))]
    engine_items = [r for r in routes if _s(r.get("engine"))]
    app_roots = sorted({_s(r.get("app_root")) for r in routes} | {""}, key=len, reverse=True)
    inflectors = _app_inflectors(inflection_files, app_roots)
    for app in sorted(app_roots):
        app_routes = [r for r in app_items if _s(r.get("app_root")) == app]
        acronyms, plural = inflectors.get(app, ({}, True))
        for route in _expand_app_routes(app_routes):
            for path, action, leaf in _route_targets(route, plural):
                controller = _camelize_controller(path, acronyms)
                if anc._kind(controller) != "class":
                    continue
                credit(controller, action, leaf, public_only=True, ctx={
                    "source": "route", "route": route, "controller_path": path, "action": action,
                    "app_root": app, "plural": plural,
                })

    for engine, (prefix, mount_app) in sorted(_mounted_engines(files, app_items, anc).items()):
        mine = [r for r in engine_items if _s(r.get("engine")).lstrip(":") == engine]
        engine_apps = {_s(r.get("app_root")) for r in mine}
        if len(engine_apps) != 1:
            continue
        acronyms, plural = _merged_inflection(inflectors, mount_app, next(iter(engine_apps)))
        items = []
        for r in mine:
            r2 = {k: v for k, v in r.items() if k != "engine"}
            if prefix:
                r2["scoped"] = True
                r2["scope_module"] = "/".join(x for x in (prefix, _s(r.get("scope_module"))) if x)
                r2.setdefault("scope_opaque", False)
            items.append(r2)
        for route in _expand_app_routes(items):
            for path, action, leaf in _route_targets(route, plural):
                controller = _camelize_controller(path, acronyms)
                if anc._kind(controller) != "class":
                    continue
                credit(controller, action, leaf, public_only=True, ctx={
                    "source": "route", "route": route, "controller_path": path, "action": action,
                    "engine": engine, "engine_prefix": prefix, "plural": plural,
                })

    return {k: tuple(sorted(v)) for k, v in out.items()}


_MAX_DRAW_DEPTH = 8

_ZEITWERK_FILE = re.compile(r"^(?:.*/)?app/[^/]+/(?:concerns/)?(.+)\.rb$")


def _zeitwerk_canonical(file_id: str, const: str) -> bool:
    """PVIZ-244 (PASS-93): `file_id` is the file Zeitwerk autoloads for
    `const` (`app/<dir>/[concerns/]<underscored path>.rb` of any app root)."""
    m = _ZEITWERK_FILE.match(file_id)
    return bool(m) and m.group(1) == _rails_underscore(const)


def _app_inflectors(
    inflection_files: Sequence[Tuple[str, Mapping[str, Any]]], app_roots: Sequence[str],
) -> Dict[str, Tuple[Dict[str, str], Any]]:
    """PVIZ-244 (PASS-93): per app root (longest-prefix owner of each
    inflections file) its acronyms and pluralization: an `_Inflector` with
    the ported rules applied in load order (initializer path order, then
    statement order), True when the app declares none, False when any rule
    cannot be ported (`custom_rules`)."""
    by_app: Dict[str, List[Tuple[str, Mapping[str, Any]]]] = {}
    for file_id, infl in sorted(inflection_files, key=lambda x: x[0]):
        app = next(a for a in app_roots if file_id.startswith(a))
        by_app.setdefault(app, []).append((file_id, infl))
    out: Dict[str, Tuple[Dict[str, str], Any]] = {}
    for app, entries in by_app.items():
        acronyms: Dict[str, str] = {}
        rules: List[Any] = []
        custom = False
        for _file, infl in entries:
            for acr in infl.get("acronyms") or ():
                if _s(acr):
                    acronyms[_s(acr).lower()] = _s(acr)
            custom = custom or bool(infl.get("custom_rules"))
            rules.extend(r for r in infl.get("rules") or () if isinstance(r, list))
        plural: Any = True
        if custom:
            plural = False
        elif rules:
            inflector = _Inflector()
            plural = inflector if all(inflector.apply_rule(r) for r in rules) else False
        out[app] = (acronyms, plural)
    return out


def _merged_inflection(
    inflectors: Mapping[str, Tuple[Dict[str, str], Any]], mount_app: str, engine_app: str,
) -> Tuple[Dict[str, str], Any]:
    """An engine runs in its host's process: the host app's and the
    engine's own inflection initializers both apply. Their relative order is
    unknown, so pluralization survives only when at most one of them
    declares plural rules."""
    host = inflectors.get(mount_app, ({}, True))
    own = inflectors.get(engine_app, ({}, True)) if engine_app != mount_app else ({}, True)
    acronyms = {**own[0], **host[0]}
    if host[1] is True:
        return acronyms, own[1]
    if own[1] is True:
        return acronyms, host[1]
    return acronyms, False


def _mounted_engines(
    files: Mapping[str, Any], app_items: Sequence[Mapping[str, Any]], anc: "RubyAncestry",
) -> Dict[str, Tuple[str, str]]:
    """PVIZ-244 (PASS-93): engine fq -> (controller module prefix, mounting
    app root) for every engine whose route set may be
    credited: a declared `class E < Rails::Engine` (one declaration, no
    dynamic `isolate_namespace`), mounted by a literal `mount E` in the
    application route set of exactly one app root. `isolate_namespace M`
    scopes the engine's controllers under M (`M::PostsController`);
    without it they are top-level -- Rails resolves an engine's
    controllers from its own route set, so the mount site's enclosing
    `namespace` / `scope` does not prefix them."""
    decls: Dict[str, List[Tuple[str, Mapping[str, Any]]]] = {}
    for file_id in sorted(files.keys()):
        dsl = getattr(getattr(files[file_id], "rails", None), "dsl", None) or {}
        for e in (dsl.get("engines") or ()) if isinstance(dsl, Mapping) else ():
            if isinstance(e, Mapping) and _s(e.get("owner")):
                decls.setdefault(_s(e.get("owner")), []).append((file_id, e))
    mounts: Dict[str, Set[str]] = {}
    for r in app_items:
        target = _s(r.get("mount_target")).lstrip(":")
        if _s(r.get("kind")) == "mount" and target and not r.get("scope_opaque"):
            mounts.setdefault(target, set()).add(_s(r.get("app_root")))
    out: Dict[str, Tuple[str, str]] = {}
    for engine, entries in decls.items():
        isolates = {_s(e.get("isolate")) for _f, e in entries}
        if len(isolates) != 1 or anc._kind(engine) != "class" or len(mounts.get(engine, ())) != 1:
            continue
        iso = next(iter(isolates))
        prefix = ""
        if iso:
            if iso == "<dynamic>":
                continue
            mod = anc.tables.resolve_constant(iso, engine)
            if not mod or anc._kind(mod) != "module":
                continue
            prefix = _rails_underscore(mod)
        out[engine] = (prefix, next(iter(mounts[engine])))
    return out


def _route_ctx(route: Mapping[str, Any]) -> Tuple[str, Optional[Mapping[str, Any]], bool]:
    """(scope module, scope controller, opaque) a route item's position
    gives the routes expanded there; a legacy scoped item without scope
    facts is opaque."""
    has_facts = "scope_module" in route or "scope_opaque" in route or "scope_controller" in route
    opaque = bool(route.get("scope_opaque")) or bool(route.get("scoped") and not has_facts)
    ctrl = route.get("scope_controller") if isinstance(route.get("scope_controller"), Mapping) else None
    return _s(route.get("scope_module")), ctrl, opaque


def _in_ctx(route: Mapping[str, Any], ctx: Tuple[str, Optional[Mapping[str, Any]], bool],
            scoped: bool = True) -> Dict[str, Any]:
    """`route` (relative to a drawn file / concern template) placed in
    `ctx`. `scoped` False: the place is the top level of the routes file (a `draw(:name)` outside every
    scope), so the route keeps its own path; it was marked scoped, which made its path PARTIAL `{?}/..`."""
    module, ctrl, opaque = ctx
    inner_module, inner_ctrl, inner_opaque = _route_ctx(route)
    r = {k: v for k, v in route.items() if k not in ("draw_file", "concern")}
    r["scoped"] = bool(scoped or route.get("scoped"))
    joined = "/".join(x for x in (module, inner_module) if x)
    if joined:
        r["scope_module"] = joined
    else:
        r.pop("scope_module", None)
    ctrl_out = inner_ctrl if inner_ctrl is not None else ctrl
    if ctrl_out is not None:
        r["scope_controller"] = ctrl_out
    r["scope_opaque"] = opaque or inner_opaque
    return r


def _expand_app_routes(routes: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    """PVIZ-224 (PASS-83): one app's route items with `draw(:name)` files
    expanded in their draw call's scope and `concern` templates expanded at
    every `concerns:` / `concerns` use; templates, undrawn files and the
    draw / concerns calls themselves are not returned."""
    drawn: Dict[str, List[Mapping[str, Any]]] = {}
    main: List[Mapping[str, Any]] = []
    for r in routes:
        if _s(r.get("draw_file")):
            drawn.setdefault(_s(r.get("draw_file")), []).append(r)
        else:
            main.append(r)

    flat: List[Mapping[str, Any]] = []

    def visit(items: Sequence[Mapping[str, Any]], ctx: Optional[Tuple[str, Optional[Mapping[str, Any]], bool]],
              depth: int, stack: Tuple[str, ...], scoped: bool = True) -> None:
        for r in items:
            rr = _in_ctx(r, ctx, scoped) if ctx is not None and not _s(r.get("concern")) else r
            if _s(r.get("kind")) == "draw":
                if rr.get("options_dynamic") or depth >= _MAX_DRAW_DEPTH:
                    continue
                for n in r.get("names") or ():
                    if _s(n) and _s(n) not in stack:
                        visit(drawn.get(_s(n), ()), _route_ctx(rr), depth + 1, stack + (_s(n),),
                              bool(rr.get("scoped") or rr.get("scope_module") or rr.get("scope_controller")
                                   or rr.get("scope_opaque")))
                continue
            flat.append(rr)

    visit(main, None, 0, ())

    templates: Dict[str, List[Mapping[str, Any]]] = {}
    for r in flat:
        if _s(r.get("concern")):
            templates.setdefault(_s(r.get("concern")), []).append(r)
    out: List[Mapping[str, Any]] = []

    def emit(r: Mapping[str, Any], depth: int, stack: Tuple[str, ...]) -> None:
        """PVIZ-244 (PASS-93): a template item placed at a use site may
        itself use templates (`concerns :b` / `concerns: [:b]` inside
        `concern :a`): expanded recursively, cycles and depth bounded."""
        kind = _s(r.get("kind"))
        uses: List[str] = []
        use_ctx = None
        if kind == "concerns" and not r.get("options_dynamic"):
            uses = [_s(n) for n in r.get("names") or () if _s(n)]
            use_ctx = _route_ctx(r)
        elif kind in ("resources", "resource") and isinstance(r.get("concerns"), list) and not r.get("options_dynamic"):
            names = [_s(n) for n in r.get("names") or () if _s(n)]
            if len(names) == 1:
                uses = [_s(n) for n in r["concerns"] if _s(n)]
                module, _ctrl, opaque = _route_ctx(r)
                if _s(r.get("module_option")):
                    module = _route_join(module, _s(r.get("module_option")))
                use_ctx = (module, {"kind": kind, "name": names[0], "controller": r.get("controller")}, opaque)
        if kind != "concerns":
            out.append(r)
        for n in uses:
            if n in stack or depth >= _MAX_DRAW_DEPTH:
                continue
            for t in templates.get(n, ()):
                emit(_in_ctx(t, use_ctx), depth + 1, stack + (n,))

    for r in flat:
        if not _s(r.get("concern")):
            emit(r, 0, ())
    return out
