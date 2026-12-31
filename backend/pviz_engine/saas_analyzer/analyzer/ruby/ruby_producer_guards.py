# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ruby/ruby_producer_guards.py
"""
PVIZ-222 (PASS-93): repository-level guards for rubyextract producer hints
that are exact only under facts no single method body shows.

`kernel_loop` -- the hint's value flows through a receiver-less
`loop do ... end` (ProducerExtractor.loop_leaves). It is Kernel#loop only
when the repository defines no method named `loop` (any owner, any
context, `define_method` / `alias` / `attr_*` names included).

`ivar_guard` -- the hint's tail is `@x ||= X.new`, whose value is the
current `@x` when truthy. The hint is kept only when, for every guarded
`@x`:

  - every write of `@x` anywhere in the analyzed files
    (`RubyParsedFile.ivar_writes`, any owner, any scope) is a plain /
    `||=` / `&&=` assignment of a constructed `C.new` whose constant
    resolves (the producer type rule, from the write's own lexical owner)
    to the producer's class, or of a nil / false literal;
  - no `instance_variable_set` names `@x` or a non-literal name (direct or
    through a literal `send(:instance_variable_set, ...)`), and no
    `attr_writer` / `attr_accessor` / `attr` defines `x=` or a non-literal
    name;
  - every class / module whose code can run with the producer's `self`
    (its instance chain, or for a singleton method its singleton chain;
    the subclasses and their chains; for a module method, every exact
    includer / extender) is internal and statically known: no OPEN mixin,
    no external or dynamic superclass (the implicit Object tail is
    allowed), no unmodeled inclusion / inherited hook, no dynamic mixins.

Every payload must carry `ivar_writes` (older payloads prove nothing).
External code writing the ivar of a repository object (gems calling
`instance_variable_set`, subclasses outside the scan) and a `send` whose
method name is not a literal are outside this closed-world check (P93
residual).
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional, Set, Tuple

from analyzer.ruby.ruby_ancestry import OPEN, RubyAncestry, _files_of, _RubyOwnerTables, _s

_ATTR_WRITERS = frozenset({"attr_writer", "attr_accessor", "attr"})
_VALUE_WRITES = frozenset({"write", "or_write", "and_write"})


class RubyProducerGuards:
    def __init__(
        self, analysis: Any, owner_tables: Optional[_RubyOwnerTables] = None,
        ancestry: Optional[RubyAncestry] = None,
        resolve_type: Optional[Callable[[Any, str], Optional[str]]] = None,
    ) -> None:
        self._analysis = analysis
        self._tables = owner_tables
        self._ancestry = ancestry
        self._resolve_type = resolve_type
        files = _files_of(analysis)
        self.loop_defined = False
        self.writes: Dict[str, List[Mapping[str, Any]]] = {}
        self.ivar_set_names: Set[str] = set()
        self.ivar_set_dynamic = False
        self.attr_writer_names: Set[str] = set()
        self.attr_dynamic = False
        self.payload_complete = True
        for file_id in sorted(files.keys()):
            pf = files[file_id]
            for m in getattr(pf, "methods", None) or ():
                if _s(getattr(m, "name", None)) == "loop":
                    self.loop_defined = True
            for d in getattr(pf, "dynamic_method_defs", None) or ():
                name = _s(d.get("name"))
                if name == "loop":
                    self.loop_defined = True
                if _s(d.get("via")) in _ATTR_WRITERS:
                    if name:
                        self.attr_writer_names.add(name.rstrip("="))
                    else:
                        self.attr_dynamic = True
            writes = getattr(pf, "ivar_writes", None)
            if writes is None:
                if getattr(pf, "ok", False):
                    self.payload_complete = False
                continue
            for w in writes:
                kind = _s(w.get("kind"))
                name = _s(w.get("name"))
                if kind == "ivar_set":
                    if name:
                        self.ivar_set_names.add(name)
                    else:
                        self.ivar_set_dynamic = True
                    continue
                if name:
                    self.writes.setdefault(name, []).append(w)
        self._verdicts: Dict[Tuple[str, str, str], bool] = {}

    # -- lazily built shared facts -------------------------------------------

    def _anc(self) -> RubyAncestry:
        if self._ancestry is None:
            if self._tables is None:
                self._tables = _RubyOwnerTables(self._analysis)
            self._ancestry = RubyAncestry(self._analysis, self._tables)
        return self._ancestry

    # -- public ----------------------------------------------------------------

    def producer(self, m: Any) -> Optional[Mapping[str, Any]]:
        """The method's producer evidence if every guard holds, else None."""
        p = getattr(m, "producer", None)
        if not p:
            return p
        if p.get("kernel_loop") and self.loop_defined:
            return None
        guards = p.get("ivar_guard")
        if guards:
            for name in guards:
                if not self._ivar_ok(m, p, _s(name)):
                    return None
        return p

    # -- ivar guard --------------------------------------------------------------

    def _ivar_ok(self, m: Any, p: Mapping[str, Any], name: str) -> bool:
        owner = _s(getattr(m, "owner", None))
        context = _s(getattr(m, "owner_context", None))
        type_simple = _s(p.get("type_simple"))
        if not name or not owner or context not in ("instance", "singleton") or not type_simple:
            return False
        if self._resolve_type is None:
            return False
        key = (owner, context, name)
        hit = self._verdicts.get(key)
        if hit is None:
            hit = self._ivar_facts_ok(name) and self._closed(owner, context)
            self._verdicts[key] = hit
        if not hit:
            return False
        want = self._resolve_type(owner, type_simple)
        if not want:
            return False
        for w in self.writes.get(name, ()):
            value = w.get("value") if isinstance(w.get("value"), Mapping) else None
            if _s(w.get("kind")) not in _VALUE_WRITES or value is None:
                return False
            if _s(value.get("kind")) == "falsy":
                continue
            if _s(value.get("kind")) != "new":
                return False
            if self._resolve_type(w.get("owner"), _s(value.get("type_simple"))) != want:
                return False
        return True

    def _ivar_facts_ok(self, name: str) -> bool:
        if not self.payload_complete or self.ivar_set_dynamic or name in self.ivar_set_names:
            return False
        return not (self.attr_dynamic or name[1:] in self.attr_writer_names)

    def _closed(self, owner: str, context: str) -> bool:
        """Every owner whose code can run with the producer's `self` is
        internal and statically known (see the module doc)."""
        anc = self._anc()
        start = anc.facts.get(owner)
        if start is None:
            return False
        work: List[Tuple[str, str, bool]] = [(owner, context, True)]
        seen: Set[Tuple[str, str]] = set()
        while work:
            o, ctx, expand = work.pop()
            if (o, ctx) in seen:
                continue
            seen.add((o, ctx))
            f = anc.facts.get(o)
            if f is None or f.tainted:
                return False
            if f.is_class:
                if ctx == "instance":
                    entries = list(f.prepends) + list(f.includes)
                else:
                    entries = list(f.singleton_extends if f.singleton_extends is not None else f.extends)
                    if anc._mixes_in_singleton_hook(o):
                        return False
                for e in entries:
                    if e is OPEN:
                        return False
                    work.append((e, "mixin", False))
                if f.superclass and not f.super_open:
                    sup = anc.facts.get(f.superclass)
                    if sup is None or sup.taints_subclasses:
                        return False
                    work.append((f.superclass, ctx, False))
                elif getattr(f, "super_written", False):
                    return False  # external / dynamic superclass
                for sub in anc.subclasses_of(o):
                    work.append((sub, ctx, True))
            else:
                if ctx == "singleton":
                    entries = list(f.singleton_extends if f.singleton_extends is not None else f.extends)
                    if anc._mixes_in_singleton_hook(o):
                        return False
                else:
                    if f.taints_includers:
                        return False
                    entries = list(f.prepends) + list(f.includes)
                for e in entries:
                    if e is OPEN:
                        return False
                    work.append((e, "mixin", False))
                if expand and ctx == "instance":
                    for cls, rctx in anc.dispatch_receivers(o, "instance"):
                        work.append((cls, rctx, True))
        return True


def producer_guards(
    analysis: Any, fq_decl_to_file: Mapping[str, str], owner_tables: Optional[_RubyOwnerTables] = None,
    ancestry: Optional[RubyAncestry] = None,
) -> RubyProducerGuards:
    """Guards whose constant rule is the producer type rule over
    `fq_decl_to_file` (ruby_call_graph._resolve_ruby_producer_type_fq)."""
    from analyzer.ruby.ruby_call_graph import _resolve_ruby_producer_type_fq

    def resolve(owner: Any, type_simple: str) -> Optional[str]:
        hit = _resolve_ruby_producer_type_fq(owner=owner, type_simple=type_simple, fq_decl_to_file=fq_decl_to_file)
        return hit[0] if hit else None

    return RubyProducerGuards(analysis, owner_tables, ancestry, resolve)
