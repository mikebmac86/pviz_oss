# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ruby/ruby_call_graph.py
"""
Ruby function-level call graph projection (PVIZ-005 PASS-7).

Ruby already computes caller+callee FUNCTION identity internally
(`ruby_call_index.build_call_edges` -> `CallEdge.source_method` /
`CallEdge.target`), but `ruby_build_artifacts.build_edges_from_folder_index`
collapses that into file-level `call` edges for the existing file-graph
contract (`CallEdge.source_method` is discarded there; `CallEdge.target` is
kept only as a display `label`).

This module re-uses the same `build_call_edges` computation (so results are
bit-for-bit consistent with the file-level `call` edges already shipped) and
additionally classifies raw call evidence that `build_call_edges` had to drop
(dynamic calls, ambiguous constant receivers) into UNRESOLVED / AMBIGUOUS
records, so the limitation is explicit in the canonical call graph artifact
rather than silently absent.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer.ruby.parse_ruby.models import RubyAnalysis, RubyReceiverBindRef
from analyzer.ruby.ruby_call_index import (
    CallEdge,
    _as_nonempty_str,
    _iter_indexed_calls,
    _iter_parsed_file_calls,
    _looks_like_constant,
    _unique_declaring_file,
    build_call_edges,
    build_method_declarers,
    build_method_fq_to_file,
)
from analyzer_store.call_graph_types import CallStatus, ResolvedCall, make_symbol_id
from analyzer_store.producer_chaining import (
    PRODUCER_CHAIN_CONFIDENCE, PRODUCER_CHAIN_EVIDENCE_KIND, UNKNOWN_LEAF, producer_leaf, resolve_producer_chains,
    type_leaf,
)
# PASS-66: the owner tables live in ruby_ancestry (shared with the Ruby
# ownership builder); re-exported here for existing importers.
from analyzer.ruby.ruby_ancestry import RubyAncestry, _RubyOwnerTables  # noqa: F401



# Accuracy overhaul (DYNAMIC): `send` / `public_send` / `__send__` / `const_get` whose FIRST argument is a literal symbol or
# string (`send(:save, x)`, `const_get("Foo")`, `send :save`) name their target in the source; `"Foo".constantize` names
# it in its receiver. Anything else computes the name at run time.
_RUBY_LITERAL_NAME_ARG = re.compile(r"""(?:send|public_send|__send__|const_get)\s*\(?\s*(?::[A-Za-z_]\w*[?!=]?|:?["'][^"'#]*["'])\s*[,)]?""")
_RUBY_LITERAL_RECEIVER = re.compile(r"""^\s*["'][^"'#]*["']\s*\.\s*(?:safe_)?constantize\b""")


def _ruby_computed_name_call(method: str, raw: Any) -> bool:
    """`method` (one of the extractor's dynamic calls) names its target only at run time -- its raw text shows no
    literal name. `method_missing` and calls whose text is unknown are not claimed."""
    text = str(raw or "")
    if not text or method not in ("send", "public_send", "__send__", "const_get", "constantize", "safe_constantize"):
        return False
    if method in ("constantize", "safe_constantize"):
        return not _RUBY_LITERAL_RECEIVER.search(text)
    return not _RUBY_LITERAL_NAME_ARG.search(text)

def _test_framework_pack() -> Tuple[frozenset, frozenset, frozenset, frozenset, frozenset]:
    """(names, roots, constants) of the test frameworks (RSpec, Minitest) over all frameworks of the pack
    (accuracy overhaul L2; ruby_test_api.json, built by dev/overhaul/build_ruby_test_pack.py from the gems' sources)."""
    from diagnostics.logging import load_pack

    data = load_pack(Path(__file__).parent / "ruby_test_api.json", "ruby_test_api", language="ruby")
    if data is None:
        return frozenset(), frozenset(), frozenset(), frozenset(), frozenset()
    from analyzer.dependency_gate import declares

    names, roots, consts, rnames, rroots = set(), set(), set(), set(), set()
    from analyzer.dependency_gate import declared_names

    _gems = declared_names("gem") or set()
    rails_app = bool(_gems & {"rails", "railties", "actionpack", "activerecord"})
    for fw in (data.get("frameworks") or {}).values():
        req = fw.get("requires") or {}
        if req and not declares(str(req.get("ecosystem") or "gem"), req.get("any") or ()):
            continue  # the repository's gems do not include this framework: its DSL is not what the names mean
        # a Rails application's specs and tests cannot reach the application's own methods by a receiverless call (they do not include
        # the controllers or models), so RSpec / Minitest names are judged against the test files' own declarations there too; the Rails
        # gems must be named by the repository (a repository without a Gemfile is not taken for one)
        relaxed = bool(fw.get("relaxed_declared")) or rails_app
        (rnames if relaxed else names).update(fw.get("names") or ())
        (rroots if relaxed else roots).update(fw.get("roots") or ())
        consts.update(fw.get("constants") or ())
    return frozenset(names), frozenset(roots), frozenset(consts), frozenset(rnames), frozenset(rroots)


def _core_classes() -> Mapping[str, Any]:
    """Ruby core classes / modules of the core pack (ruby_core_api.json, built by dev/overhaul/build_ruby_core_pack.py from the
    rbs gem's core signatures): {name: {kind, superclass, includes, instance: {method: return class | "self" | None}, ..}}."""
    from diagnostics.logging import load_pack

    data = load_pack(Path(__file__).parent / "ruby_core_api.json", "ruby_core_api", language="ruby")
    return (data or {}).get("classes") or {}


def _core_ancestors(cls: str, classes: Mapping[str, Any]) -> List[str]:
    """Ruby's lookup order over the core classes: the class, its included modules (the last included first, each with its own
    includes), then the superclass's order."""
    out: List[str] = []

    def add_module(m: str) -> None:
        rec = classes.get(m)
        if rec is None or m in out:
            return
        out.append(m)
        for inc in reversed(rec.get("includes") or ()):
            add_module(inc)

    cur: Optional[str] = cls
    seen: Set[str] = set()
    while cur and cur not in seen and cur in classes:
        seen.add(cur)
        rec = classes[cur]
        out.append(cur)
        for inc in reversed(rec.get("includes") or ()):
            add_module(inc)
        cur = rec.get("superclass")
    return out


def _core_dispatch(cls: str, method: str, classes: Mapping[str, Any], repo_fqs: Mapping[str, Any]) -> Optional[Tuple[str, str, Any]]:
    """Where `method` sent to an instance of core class `cls` runs: ("repo", "<Owner>#m", None) when the repository defines it on
    the first ancestor that has it (a reopened core class: `class String; def x`), ("core", owner, return) when Ruby core does,
    None when neither (a gem's extension, method_missing): left open."""
    for a in _core_ancestors(cls, classes):
        if f"{a}#{method}" in repo_fqs:
            return "repo", f"{a}#{method}", None
        table = classes[a].get("instance") or {}
        if method in table:
            return "core", a, table[method]
    return None


def _core_receiver_class(core_recv: Any, classes: Mapping[str, Any], repo_fqs: Mapping[str, Any],
                         repo_const_leaves: Set[str]) -> Optional[str]:
    """The core class of a receiver identity {"root", "chain", "via"?} (extractor core_typing.rb): the root class, then each
    chain link's core return class. None when the root is no core class, a `X.new` root names a constant the repository also
    declares, or any link is not a core method with ONE return class (a repository method, a union, untyped ...)."""
    if not isinstance(core_recv, Mapping):
        return None
    cls = _as_nonempty_str(core_recv.get("root"))
    if not cls or cls not in classes:
        return None
    if core_recv.get("via") == "new" and cls in repo_const_leaves:
        return None
    for link in core_recv.get("chain") or ():
        hit = _core_dispatch(cls, str(link), classes, repo_fqs)
        if hit is None or hit[0] != "core" or not hit[2]:
            return None
        cls = cls if hit[2] == "self" else str(hit[2])
        if cls not in classes:
            return None
    return cls


@lru_cache(maxsize=None)
def _gem_constant_table() -> Mapping[str, Tuple[str, ...]]:
    """Top-level constants whose gem is not named after them (ruby_gem_constants.json): the Rails family, FactoryBot, RSpec, ..."""
    from diagnostics.logging import load_pack

    data = load_pack(Path(__file__).parent / "ruby_gem_constants.json", "ruby_gem_constants", language="ruby")
    if data is None:
        return {}
    return {str(k): tuple(str(g).lower() for g in v) for k, v in (data.get("constants") or {}).items()}


def _framework_pack() -> Mapping[str, Tuple[frozenset, Tuple[str, ...], frozenset]]:
    """root class spelling -> (inherited names, dynamic-finder prefixes), for the roots whose gems the repository declares
    (ruby_framework_api.json, built by dev/overhaul/build_ruby_framework_pack.py from the gems' sources)."""
    from analyzer.dependency_gate import declares

    from diagnostics.logging import load_pack

    data = load_pack(Path(__file__).parent / "ruby_framework_api.json", "ruby_framework_api", language="ruby")
    if data is None:
        return {}
    out = {}
    for root, spec in (data.get("roots") or {}).items():
        req = spec.get("requires") or {}
        if req and not declares(str(req.get("ecosystem") or "gem"), req.get("any") or ()):
            continue
        out[str(root)] = (frozenset(spec.get("names") or ()), tuple(spec.get("dynamic_prefixes") or ()), frozenset(spec.get("chain_roots") or ()))
    return out


def _gem_backed_constant(head: str) -> bool:
    """Is the top-level constant `head` the namespace of a gem the repository's Gemfile / lock names (dependency_gate)? By the
    table of exceptions, else by Ruby's naming convention: the gem's name, or its first `-` segment, without `-` and `_`,
    equals the constant's name lower-cased (`SolidQueue` <- solid_queue, `Rack::MiniProfiler` <- rack-mini-profiler)."""
    from analyzer.dependency_gate import declared_names

    gems = declared_names("gem")
    if not gems or not head:
        return False
    listed = _gem_constant_table().get(head)
    if listed is not None:
        return any(g in gems for g in listed)
    flat = re.sub(r"[^a-z0-9]", "", head.lower())
    for g in gems:
        if re.sub(r"[^a-z0-9]", "", g) == flat or re.sub(r"[^a-z0-9]", "", g.split("-", 1)[0]) == flat:
            return True
    return False


# ActiveRecord class methods whose result is ONE record of the receiving class (Rails guides, "Active Record Query Interface" and
# "Active Record Basics"): a local bound to one of these holds an instance of that class. `new` is handled as a construction.
_AR_INSTANCE_FINDERS = frozenset({
    "find", "find_by", "find_by!", "first", "first!", "last", "last!", "take", "take!", "sole", "second", "third", "fourth", "fifth",
    "second_to_last", "third_to_last", "create", "create!", "find_or_create_by", "find_or_create_by!", "find_or_initialize_by",
    "build", "instantiate",
})


# Enumerable / relation iterators whose block parameter is ONE record of the iterated relation
_AR_ITERATORS = frozenset({
    "each", "find_each", "each_with_index", "map", "flat_map", "select", "filter", "reject", "detect", "find_all", "filter_map",
    "group_by", "sort_by", "partition", "index_by", "each_entry",
})


_TEST_FILE = re.compile(r"(^|/)(spec|specs|test|tests)/|_(spec|test)\.rb$")
_LEADING_IDENT = re.compile(r"^[a-z_][A-Za-z0-9_]*[?!]?")


def _symbol_id(file_id: str, fq_name: str) -> str:
    fq = fq_name or "<file>"
    return make_symbol_id(file_id, name=fq) if fq == "<file>" else f"{file_id}#{fq}"


class _ConstantReceiverGuard:
    """CR01-B: a class-constant edge (`ruby_constant_receiver_exact`,
    `ruby_lexical_constant_receiver_exact`) says "this call depends on the
    receiver's repository declaration". That holds only when the declaration
    can supply behaviour. Two shapes cannot:
      - a VALUE constant (`NEW_USER_DAYS = 70`; `REASONS = {..}`) that owns no
        methods: `C::X.days` calls the value's class, not repository code;
      - a namespace-only MODULE: every repository declaration of it is a
        `module` that declares no method, no dynamic method and no `extend`,
        so it only wraps nested constants -- typically a framework / gem
        module reopened in the repository (`module Rails; module
        ConsoleMethods ...`). Its singleton methods come from elsewhere.
    Such sites become UNRESOLVED with an explicit reason instead of an edge to
    the wrapper file. Classes, and modules that own any member, keep the edge.
    Evidence: the parsed declarations and method facts already in the owner
    tables; nothing is inferred from names."""

    def __init__(self, analysis: Any, tables: Any) -> None:
        self._kinds = tables.constant_kinds
        owners: Set[str] = set()
        for fq in tables.fq_files:
            cut = max(fq.rfind("#"), fq.rfind("."))
            if cut > 0:
                owners.add(fq[:cut])
        for (owner, _ctx) in list(getattr(tables, "dyn_names", {}) or {}) + list(getattr(tables, "dyn_unknown", ()) or ()):
            if owner:
                owners.add(owner)
        for pf in (getattr(analysis, "files", None) or {}).values():
            for d in getattr(pf, "declarations", None) or ():
                if getattr(d, "extends", None):
                    fq = _as_nonempty_str(getattr(d, "fq_name", None)) or _as_nonempty_str(getattr(d, "name", None))
                    if fq:
                        owners.add(fq)
        self._owners = owners

    def reason(self, const: str) -> Optional[str]:
        kinds = self._kinds.get(const) or set()
        if not kinds or const in self._owners:
            return None
        if kinds == {"constant"}:
            return "ruby_call_on_constant_value"
        if kinds == {"module"}:
            return "ruby_constant_receiver_namespace_only_module"
        return None


_SAME_OWNER_CONTEXTS = {"instance": "#", "singleton": "."}

# PVIZ-141 (PASS-42): Ruby operator methods. An operator applied to a
# local, ivar, literal or call-result value (`n * x`, `n <= 1`,
# `@items << v`, `a[i]`) names no analyzable target, so it is not surfaced
# as an EXTERNAL call diagnostic. `self` and constant receivers keep their
# normal treatment (a user-defined operator may resolve there).
RUBY_OPERATOR_METHODS = frozenset({
    "+", "-", "*", "/", "%", "**", "==", "!=", "<", ">", "<=", ">=", "<=>",
    "===", "=~", "!~", "!", "&", "|", "^", "~", "<<", ">>", "[]", "[]=",
    "+@", "-@",
})
_OPERATOR_KEPT_RECEIVER_KINDS = {"self", "constant", "const", "class", "module"}


def _is_value_operator_call(method: str, receiver: Any, receiver_kind: Any) -> bool:
    if method not in RUBY_OPERATOR_METHODS:
        return False
    kind = _as_nonempty_str(receiver_kind)
    if kind:
        return kind not in _OPERATOR_KEPT_RECEIVER_KINDS
    # Payloads without receiver_kind: keep self/constant-looking receivers.
    receiver_str = _as_nonempty_str(receiver)
    return receiver_str != "self" and not _looks_like_constant(receiver_str)


def _is_bare_call(receiver: Any, receiver_kind: Any) -> bool:
    """No receiver at all. A literal/expression receiver (`"a".upcase`)
    also has no receiver name but carries a receiver_kind."""
    return receiver is None and not _as_nonempty_str(receiver_kind)


def _raw_call_key(file_id: str, caller_fq: str, receiver: Any, receiver_kind: Any, method: str) -> Tuple[str, str, str, str, str]:
    """PVIZ-144 (PASS-42): raw-diagnostic identity. Receiver text and kind
    are part of the key, so `m`, `self.m`, `obj.m` and `Const.m` from one
    caller are distinct diagnostics instead of collapsing on
    (file, caller, method)."""
    return (file_id, caller_fq, _as_nonempty_str(receiver), _as_nonempty_str(receiver_kind), method)


def _resolve_ruby_same_file_calls(
    analysis: RubyAnalysis,
) -> Tuple[List[ResolvedCall], Set[Tuple[str, str, str]], Set[Tuple[str, str, str]]]:
    """PVIZ-040 (PASS-39): same-file, same-owner Ruby method calls.

    `build_call_edges` skips any target in the caller's own file (the
    file graph has no self-loops), so `foo` / `self.foo` calls between
    methods of one class never reached the function-level graph. This pass
    resolves exactly those calls from Prism evidence:

      - only bare calls and explicit `self.` receivers;
      - the caller's lexical owner and `owner_context` decide the target:
        an instance method's `self` is an instance (`Owner#m`), a singleton
        method's `self` (`def self.x`, `class << self`) is the owner (`Owner.m`);
        nested classes/modules are distinct owners by fq;
      - the target fq must be declared in the caller's own file with the
        same context. Ancestors, mixins and other files are not consulted here;
      - a target fq also declared in another file (reopened class) is
        AMBIGUOUS, as is one the owner also (re)defines via
        define_method/alias/attr_* or via a non-literal dynamic definition;
      - calls inside `self`-rebinding blocks or nested scopes are not
        resolved;
      - send/public_send/method_missing stay dynamic; unmatched bare calls
        (Rails/DSL helpers, inherited methods) emit nothing new;
      - pre-PASS-39 payloads (no `owner_context` or no `dynamic_method_defs`)
        are not resolved here.

    Returns (records, handled call keys, stale cross-file edge keys). Handled
    keys are `_raw_call_key` shapes for the raw-diagnostic suppression.
    Stale keys are `(file, caller_fq, target_fq)` for which a resolved
    cross-file edge must be dropped, because the same fq is also declared
    in the caller's file.
    """
    fq_files: Dict[str, Set[str]] = {}
    dyn_names: Dict[Tuple[str, str], Set[str]] = {}
    dyn_unknown: Set[Tuple[str, str]] = set()
    for file_id in sorted(analysis.files.keys()):
        pf = analysis.files[file_id]
        for m in getattr(pf, "methods", None) or ():
            fq = _as_nonempty_str(getattr(m, "fq_name", None))
            if fq:
                fq_files.setdefault(fq, set()).add(file_id)
        for d in getattr(pf, "dynamic_method_defs", None) or ():
            owner = _as_nonempty_str(d.get("owner"))
            context = _as_nonempty_str(d.get("context"))
            name = _as_nonempty_str(d.get("name"))
            if not owner or not context:
                continue
            if name:
                dyn_names.setdefault((owner, context), set()).add(name)
            else:
                dyn_unknown.add((owner, context))

    out: List[ResolvedCall] = []
    handled: Set[Tuple[str, str, str]] = set()
    stale: Set[Tuple[str, str, str]] = set()
    emitted: Set[Tuple[str, str, str, str]] = set()

    for file_id in sorted(analysis.files.keys()):
        pf = analysis.files[file_id]
        if not getattr(pf, "ok", False) or getattr(pf, "dynamic_method_defs", None) is None:
            continue
        contexts_by_fq: Dict[str, Set[str]] = {}
        for m in getattr(pf, "methods", None) or ():
            fq = _as_nonempty_str(getattr(m, "fq_name", None))
            if fq:
                contexts_by_fq.setdefault(fq, set()).add(_as_nonempty_str(getattr(m, "owner_context", None)))

        for m in getattr(pf, "methods", None) or ():
            caller_fq = _as_nonempty_str(getattr(m, "fq_name", None))
            owner = _as_nonempty_str(getattr(m, "owner", None))
            context = _as_nonempty_str(getattr(m, "owner_context", None))
            sep = _SAME_OWNER_CONTEXTS.get(context)
            if not caller_fq or not owner or not sep:
                continue
            caller_symbol = _symbol_id(file_id, caller_fq)

            for call in getattr(m, "calls", None) or ():
                method = _as_nonempty_str(getattr(call, "method", None))
                receiver = getattr(call, "receiver", None)
                receiver_kind = getattr(call, "receiver_kind", None)
                if not method or bool(getattr(call, "dynamic", False)):
                    continue
                if _is_bare_call(receiver, receiver_kind):
                    reason = "ruby_same_file_bare_method_call"
                elif receiver == "self" and receiver_kind == "self":
                    reason = "ruby_same_file_self_method_call"
                else:
                    continue

                target_fq = f"{owner}{sep}{method}"
                if contexts_by_fq.get(target_fq) is None:
                    continue  # not a same-file same-owner method: leave to the other paths.

                if getattr(call, "self_rebound", False):
                    status, conf, reason = CallStatus.UNRESOLVED.value, 0.0, "ruby_self_rebound_scope_call"
                elif contexts_by_fq[target_fq] != {context}:
                    # e.g. `def obj.m` reported under the owner's legacy fq.
                    status, conf, reason = CallStatus.AMBIGUOUS.value, 0.0, "ruby_same_owner_context_conflict"
                elif fq_files.get(target_fq, set()) - {file_id}:
                    status, conf, reason = (
                        CallStatus.AMBIGUOUS.value, 0.0, "ruby_same_owner_method_reopened_in_other_file",
                    )
                    stale.add((file_id, caller_fq, target_fq))
                elif method in dyn_names.get((owner, context), ()) or (owner, context) in dyn_unknown:
                    status, conf, reason = (
                        CallStatus.AMBIGUOUS.value, 0.0, "ruby_same_owner_dynamic_definition_conflict",
                    )
                else:
                    status, conf = CallStatus.RESOLVED_INTERNAL.value, 0.85

                handled.add(_raw_call_key(file_id, caller_fq, receiver, receiver_kind, method))
                key = (file_id, caller_fq, target_fq, status)
                if key in emitted:
                    continue
                emitted.add(key)
                resolved = status == CallStatus.RESOLVED_INTERNAL.value
                out.append(
                    ResolvedCall(
                        language="ruby",
                        caller_file=file_id,
                        caller_symbol=caller_symbol,
                        status=status,
                        confidence=conf,
                        reason=reason,
                        callee_file=file_id if resolved else None,
                        callee_symbol=_symbol_id(file_id, target_fq) if resolved else None,
                        callee_name=target_fq if resolved else method,
                        receiver=_as_nonempty_str(receiver) or None,
                        line=getattr(getattr(call, "loc", None), "line", None),
                    )
                )

    return out, handled, stale


_FILE_CALLER = "<file>"


def _ruby_call_scopes(pf: Any) -> List[Tuple[str, str, str, Sequence[Any], Tuple[str, ...]]]:
    """(caller_fq, lexical owner, owner_context, calls, lexical nesting) per
    method, plus the file's script scope as (`<file>`, "", "toplevel",
    file-level calls, ()). PVIZ-223 (PASS-83): the nesting is the def's
    written cref list (`RubyMethod.lexical_nesting`, () when unknown)."""
    scopes: List[Tuple[str, str, str, Sequence[Any], Tuple[str, ...]]] = []
    for m in getattr(pf, "methods", None) or ():
        caller_fq = _as_nonempty_str(getattr(m, "fq_name", None)) or _as_nonempty_str(getattr(m, "name", None))
        if caller_fq:
            scopes.append((
                caller_fq,
                _as_nonempty_str(getattr(m, "owner", None)),
                _as_nonempty_str(getattr(m, "owner_context", None)),
                getattr(m, "calls", None) or (),
                tuple(getattr(m, "lexical_nesting", None) or ()),
            ))
    scopes.append((_FILE_CALLER, "", "toplevel", getattr(pf, "calls", None) or (), ()))
    return scopes


def _resolve_ruby_bounded_owner_calls(
    analysis: RubyAnalysis, tables: Optional[_RubyOwnerTables] = None,
    ancestry: Optional[RubyAncestry] = None,
) -> Tuple[List[ResolvedCall], Set[Tuple[str, str, str, str, str]]]:
    """PASS-56 bounded owner calls (PVIZ-178/179/180).

      - PVIZ-178: `X.new(...).m` / `new(...).m` (singleton context) targets
        the instance method `X#m` of the exactly-constructed class, and the
        construction `X.new(...)` itself credits `X#initialize` when
        declared. Instance identity only: never `X.m`.
      - PVIZ-179: a constant receiver `C.m` whose constant resolves exactly
        (lexical lookup, see `resolve_constant`) to a class/module whose
        singleton method `C.m` is declared in the caller's own file and in
        no other file. Cross-file targets stay with `build_call_edges`.
      - PVIZ-180: in a file's script scope (caller `<file>`, self = main), a
        bare or `self.` call to a top-level def declared in the same file.

    PASS-66 (PVIZ-143): with `ancestry`, a constructed-receiver method or
    `initialize` not declared on the exact class itself is looked up
    through the class's exact instance ancestry (inherited / mixin).

    Payloads without `dynamic_method_defs` (pre-PASS-39) are skipped, like
    the same-file pass. Returns (records, handled raw-call keys)."""
    t = tables or _RubyOwnerTables(analysis)
    out: List[ResolvedCall] = []
    handled: Set[Tuple[str, str, str, str, str]] = set()
    emitted: Set[Tuple[str, str, str, str]] = set()

    def emit(file_id: str, caller_fq: str, call: Any, target_fq: str, verdict: Tuple[str, str, Optional[str]],
             resolved_reason: str, callee_name_if_unresolved: str) -> None:
        status, conflict_reason, target_file = verdict
        resolved = status == CallStatus.RESOLVED_INTERNAL.value
        line = getattr(getattr(call, "loc", None), "line", None)
        key = (file_id, caller_fq, target_fq, status)
        if key in emitted:
            return
        emitted.add(key)
        out.append(
            ResolvedCall(
                language="ruby",
                caller_file=file_id,
                caller_symbol=_symbol_id(file_id, caller_fq),
                status=status,
                confidence=0.85 if resolved else 0.0,
                reason=resolved_reason if resolved else conflict_reason,
                callee_file=target_file if resolved else None,
                callee_symbol=_symbol_id(target_file, target_fq) if resolved and target_file else None,
                callee_name=target_fq if resolved else callee_name_if_unresolved,
                receiver=_as_nonempty_str(getattr(call, "receiver", None)) or None,
                line=line,
            )
        )

    for file_id in sorted(analysis.files.keys()):
        pf = analysis.files[file_id]
        if not getattr(pf, "ok", False) or getattr(pf, "dynamic_method_defs", None) is None:
            continue
        for caller_fq, owner, context, calls, nesting in _ruby_call_scopes(pf):
            for call in calls:
                method = _as_nonempty_str(getattr(call, "method", None))
                if not method or bool(getattr(call, "dynamic", False)):
                    continue
                receiver = getattr(call, "receiver", None)
                receiver_kind = getattr(call, "receiver_kind", None)
                kind = _as_nonempty_str(receiver_kind)
                rebound = bool(getattr(call, "self_rebound", False))
                raw_key = _raw_call_key(file_id, caller_fq, receiver, receiver_kind, method)

                constructed = getattr(call, "receiver_constructed", None)
                if constructed and kind == "call_result":
                    # PVIZ-178: method on a constructed instance.
                    cls = t.constructible_class(constructed, owner, context, rebound)
                    if not cls:
                        continue
                    handled.add(raw_key)
                    target_fq = f"{cls}#{method}"
                    verdict = t.classify(target_fq, cls, "instance")
                    resolved_reason = "ruby_constructed_receiver_call"
                    if verdict is None and ancestry is not None:
                        # PVIZ-143: inherited / mixin method of the exact class.
                        hit = ancestry.lookup(cls, method, "instance")
                        if hit is not None:
                            target_fq = hit[2] or target_fq
                            verdict, resolved_reason = (hit[0], hit[1], hit[3]), hit[1]
                    if verdict is None:
                        # External (or open-ancestry) method of an exact class.
                        verdict = (CallStatus.UNRESOLVED.value, "ruby_constructed_receiver_method_not_declared", None)
                    emit(file_id, caller_fq, call, target_fq, verdict, resolved_reason, method)
                    continue

                if method == "new":
                    # PVIZ-178: the construction credits `initialize`.
                    if kind == "constant":
                        cls = t.constructible_class(receiver, owner, context, rebound)
                    elif _is_bare_call(receiver, receiver_kind) or (receiver == "self" and kind == "self"):
                        cls = t.constructible_class("self", owner, context, rebound)
                    else:
                        cls = None
                    if not cls:
                        continue
                    handled.add(raw_key)
                    target_fq = f"{cls}#initialize"
                    verdict = t.classify(target_fq, cls, "instance")
                    resolved_reason = "ruby_constructor_initialize"
                    if verdict is None and ancestry is not None:
                        # PVIZ-143: `initialize` inherited from an exact ancestor.
                        hit = ancestry.lookup(cls, "initialize", "instance")
                        if hit is not None:
                            target_fq = hit[2] or target_fq
                            verdict, resolved_reason = (hit[0], hit[1], hit[3]), "ruby_constructor_inherited_initialize"
                    if verdict is not None:
                        emit(file_id, caller_fq, call, target_fq, verdict, resolved_reason, "initialize")
                    continue

                if kind == "constant":
                    # PVIZ-179: same-file singleton method of an exact constant.
                    const = t.resolve_constant(receiver, owner, nesting)
                    if not const or t.constant_kinds.get(const) not in ({"class"}, {"module"}):
                        continue
                    target_fq = f"{const}.{method}"
                    if t.fq_files.get(target_fq) != {file_id}:
                        continue  # declared elsewhere (or nowhere): build_call_edges' domain.
                    handled.add(raw_key)
                    emit(file_id, caller_fq, call, target_fq, t.classify(target_fq, const, "singleton"),
                         "ruby_same_file_constant_receiver_call", method)
                    continue

                if (caller_fq == _FILE_CALLER or (context == "toplevel" and not owner)) and not rebound and (
                    _is_bare_call(receiver, receiver_kind) or (receiver == "self" and kind == "self")
                ):
                    # PVIZ-180: script scope -> same-file top-level def. Accuracy overhaul (2026-12-11): also from a top-level
                    # def (a Rakefile's `def prev_version` calling `source_version`): its self is the main object too.
                    if file_id not in t.fq_files.get(method, set()):
                        continue
                    handled.add(raw_key)
                    emit(file_id, caller_fq, call, method, t.classify(method, "", "toplevel"),
                         "ruby_same_file_toplevel_def_call", method)

    return out, handled


def _call_site(file_id: str, caller_fq: str, receiver: Any, method: str, line: Any) -> Tuple[str, str, str, str, int]:
    try:
        ln = int(line or 0)
    except (TypeError, ValueError):
        ln = 0
    return (file_id, caller_fq, _as_nonempty_str(receiver), method, ln)


def _resolve_ruby_ancestry_calls(
    analysis: RubyAnalysis, tables: _RubyOwnerTables, ancestry: RubyAncestry,
) -> Tuple[
    List[ResolvedCall], Set[Tuple[str, str, str, str, str]], Set[Tuple[str, str, str, str, int]],
    Set[Tuple[str, str, str]],
]:
    """PASS-66 (PVIZ-143): calls whose target is not declared on the owner
    they are sent to, resolved through that owner's exact ancestry
    (ruby_ancestry.RubyAncestry):

      - a bare / `self.` call in a method of class C (instance context) or
        of class/module C (singleton context) whose same-owner fq `C#m` /
        `C.m` is declared nowhere and is not a define_method/attr_* name of
        C -> inherited, mixin, `extend`/`extend self` or `module_function`
        definer. Calls in self-rebinding scopes are not resolved;
      - a constant receiver `C.m` (own constant or any other) whose constant
        resolves exactly by lexical lookup to a class/module C while `C.m`
        itself is declared nowhere -> C's singleton chain (`module_function`
        / `extend self` copies, extended modules, inherited class methods).

    PASS-76:
      - PVIZ-183: a constant receiver written relative to the caller's
        namespace (`Svc.build` inside `module Tool` meaning `Tool::Svc`)
        whose exact `C.m` is declared in another file resolves to it
        (`ruby_lexical_constant_receiver_call`) instead of keeping the
        extractor's unverified spelled candidate; with no internal target
        at all it gets the same class-constant edge an exactly spelled
        receiver gets (`ruby_lexical_constant_receiver_exact`);
      - PVIZ-182: when both `C.m` and the instance method `C#m` are
        declared, a `C.m` call is decided as `C.m` only. When only `C#m`
        is declared and the singleton chain gives no answer, the spelled
        `C#m` candidate stands only with `module_function` / `extend self`
        evidence; otherwise the site is UNRESOLVED
        `ruby_constant_receiver_singleton_not_declared`;
      - PVIZ-208: a bare / `self.` instance call whose target `C#m` is
        declared directly first consults the modules prepended to C
        (RubyAncestry.prepend_dispatch): a single prepended definer is the
        target (`ruby_prepended_method_call`), order conflicts / an OPEN
        prepended module are AMBIGUOUS. `C#m` (reachable only through an
        unmodeled `super`) is listed in `possible_callee_symbols` of an
        AMBIGUOUS `ruby_prepend_super_chain_possible` /  conflict record;
      - PVIZ-208: every non-rebound bare / `self.` site also lists, as
        possible callees of an AMBIGUOUS `ruby_self_call_possible_override`
        record, the exact targets the same send reaches on the other
        receivers `self` can be (RubyAncestry.dispatch_receivers:
        subclasses overriding the method, and for a module's instance
        methods every exact includer / extender). Never an edge.

    Only exact verdicts resolve; order conflicts and dynamic definitions in
    the deciding ancestor level are AMBIGUOUS; an OPEN ancestor before any
    definer leaves the site to the existing diagnostics. Returns (records,
    handled raw-call keys, handled call sites, prepend-shadowed
    (file, caller_symbol, callee) keys whose same-file records must go)."""
    const_guard = _ConstantReceiverGuard(analysis, tables)
    out: List[ResolvedCall] = []
    handled: Set[Tuple[str, str, str, str, str]] = set()
    sites: Set[Tuple[str, str, str, str, int]] = set()
    shadowed: Set[Tuple[str, str, str]] = set()
    emitted: Set[Tuple[str, ...]] = set()
    t = tables

    def symbols_of(fqs: Sequence[str]) -> List[str]:
        return sorted({_symbol_id(f, fq) for fq in fqs for f in t.fq_files.get(fq, ())})

    def emit(file_id: str, caller_fq: str, call: Any, status: str, reason: str, target_fq: Optional[str],
             target_file: Optional[str], method: str, possible: Optional[List[str]] = None, tag: str = "") -> None:
        resolved = status == CallStatus.RESOLVED_INTERNAL.value
        key = (tag, file_id, caller_fq, target_fq if resolved else method, status)
        if key in emitted:
            return
        emitted.add(key)
        out.append(
            ResolvedCall(
                language="ruby",
                caller_file=file_id,
                caller_symbol=_symbol_id(file_id, caller_fq),
                status=status,
                confidence=0.8 if resolved else 0.0,
                reason=reason,
                callee_file=target_file if resolved else None,
                callee_symbol=_symbol_id(target_file, target_fq) if resolved and target_file and target_fq else None,
                callee_name=target_fq if resolved else method,
                receiver=_as_nonempty_str(getattr(call, "receiver", None)) or None,
                line=getattr(getattr(call, "loc", None), "line", None),
                possible_callee_symbols=possible or None,
            )
        )

    for file_id in sorted(analysis.files.keys()):
        pf = analysis.files[file_id]
        if not getattr(pf, "ok", False) or getattr(pf, "dynamic_method_defs", None) is None:
            continue
        for caller_fq, owner, context, calls, nesting in _ruby_call_scopes(pf):
            if caller_fq == _FILE_CALLER:
                continue
            caller_symbol = _symbol_id(file_id, caller_fq)
            for call in calls:
                method = _as_nonempty_str(getattr(call, "method", None))
                if not method or method == "new" or bool(getattr(call, "dynamic", False)):
                    continue
                receiver = getattr(call, "receiver", None)
                receiver_kind = getattr(call, "receiver_kind", None)
                kind = _as_nonempty_str(receiver_kind)
                rebound = bool(getattr(call, "self_rebound", False))
                line = getattr(getattr(call, "loc", None), "line", None)
                raw_key = _raw_call_key(file_id, caller_fq, receiver, receiver_kind, method)
                site = _call_site(file_id, caller_fq, receiver, method, line)
                if kind == "constant":
                    const = t.resolve_constant(receiver, owner, nesting)
                    if not const or t.constant_kinds.get(const) not in ({"class"}, {"module"}):
                        continue
                    single, inst = f"{const}.{method}", f"{const}#{method}"
                    relative = _as_nonempty_str(receiver).lstrip(":") != const
                    if single in t.fq_files:
                        if t.fq_files[single] == {file_id}:
                            continue  # PVIZ-179: the same-file constant-receiver pass owns it.
                        if not relative and inst not in t.fq_files:
                            continue  # exact spelling, single candidate: build_call_edges' edge stands.
                        status, conflict, target_file = t.classify(single, const, "singleton")
                        verdict = (status, conflict or "ruby_lexical_constant_receiver_call", single, target_file, "own")
                    else:
                        verdict = ancestry.lookup(const, method, "singleton")
                        if (
                            verdict is None and inst in t.fq_files and const in ancestry.facts
                            and not ancestry.instance_copy_evidence(const, method)
                        ):
                            # PVIZ-182: an instance method is not a `C.m` target.
                            verdict = (CallStatus.UNRESOLVED.value, "ruby_constant_receiver_singleton_not_declared",
                                       None, None, "")
                        elif verdict is None and relative and inst not in t.fq_files:
                            # PVIZ-183: same class-constant edge as an exact spelling.
                            files = t.constant_files.get(const, set())
                            if len(files) != 1 or files == {file_id}:
                                continue
                            why = const_guard.reason(const)  # CR01-B
                            verdict = (
                                (CallStatus.UNRESOLVED.value, why, None, None, "") if why else
                                (CallStatus.RESOLVED_INTERNAL.value, "ruby_lexical_constant_receiver_exact",
                                 const, next(iter(files)), "")
                            )
                elif not rebound and (
                    _is_bare_call(receiver, receiver_kind) or (receiver == "self" and kind == "self")
                ):
                    sep = _SAME_OWNER_CONTEXTS.get(context)
                    if not sep or not owner:
                        continue
                    own_fq = f"{owner}{sep}{method}"
                    base: Set[str] = set()
                    decided = False
                    if own_fq in t.fq_files:
                        base.add(own_fq)
                        pd = ancestry.prepend_dispatch(owner, method) if context == "instance" else None
                        if pd is not None:
                            # PVIZ-208: a prepended module wins over the directly declared method.
                            status, reason, target_fq, target_file, shadow = pd
                            decided = True
                            handled.add(raw_key)
                            sites.add(site)
                            shadowed.add((file_id, caller_symbol, own_fq))
                            shadowed.add((file_id, caller_symbol, method))
                            if status == CallStatus.RESOLVED_INTERNAL.value:
                                base = {target_fq} if target_fq else set()
                                emit(file_id, caller_fq, call, status, reason, target_fq, target_file, method)
                                emit(file_id, caller_fq, call, CallStatus.AMBIGUOUS.value,
                                     "ruby_prepend_super_chain_possible", None, None, method,
                                     symbols_of(shadow), tag="prepend")
                            else:
                                base = set()
                                emit(file_id, caller_fq, call, status, reason, None, None, method,
                                     symbols_of(shadow), tag="prepend")
                    elif not (method in t.dyn_names.get((owner, context), ()) or (owner, context) in t.dyn_unknown):
                        v = ancestry.lookup(owner, method, context)
                        if v is not None:
                            decided = True
                            status, reason, target_fq, target_file, _via = v
                            handled.add(raw_key)
                            sites.add(site)
                            emit(file_id, caller_fq, call, status, reason, target_fq, target_file, method)
                            if status == CallStatus.RESOLVED_INTERNAL.value and target_fq:
                                base.add(target_fq)
                    # PVIZ-208: polymorphic `self` -- other receivers' exact targets.
                    others: Set[Tuple[str, str]] = set()
                    for cls, ctx in ancestry.dispatch_receivers(owner, context):
                        ov = ancestry.lookup(cls, method, ctx)
                        if ov is not None and ov[0] == CallStatus.RESOLVED_INTERNAL.value and ov[2] and ov[3] \
                                and ov[2] not in base:
                            others.add((ov[3], ov[2]))
                    if others:
                        if not decided and own_fq not in t.fq_files:
                            handled.add(raw_key)
                        emit(file_id, caller_fq, call, CallStatus.AMBIGUOUS.value, "ruby_self_call_possible_override",
                             None, None, method, sorted(_symbol_id(f, fq) for f, fq in others), tag="poly")
                    continue
                else:
                    continue
                if verdict is None:
                    continue
                status, reason, target_fq, target_file, _via = verdict
                handled.add(raw_key)
                sites.add(site)
                emit(file_id, caller_fq, call, status, reason, target_fq, target_file, method)
    return out, handled, sites, shadowed


def _resolve_ruby_super_calls(analysis: RubyAnalysis, ancestry: RubyAncestry) -> List[ResolvedCall]:
    """PVIZ-223 (PASS-83): one record per `super` site of a def
    (`RubyMethod.super_calls`, rubyextract CallExtractor.extract_super_sites)
    decided by `RubyAncestry.super_lookup`: RESOLVED
    `ruby_super_method_call` to the next exact definer after the def's own
    owner level, the chain's AMBIGUOUS conflict, or (a module's instance
    method) AMBIGUOUS `ruby_module_super_possible` listing every includer's
    exact target as possible callees.

    PVIZ-243 (PASS-93): an undecided site is no longer silent -- it gets
    an UNRESOLVED record (no callee, never credit): `ruby_super_undecided`
    when the def's owner is known but its chain reaches an OPEN (external /
    unknown) ancestor first or has no further definer, and
    `ruby_super_context_unsupported` for defs whose `super` target is not
    modeled (top-level / foreign defs, defs of owners without ancestry
    facts)."""
    out: List[ResolvedCall] = []
    for file_id in sorted(analysis.files.keys()):
        pf = analysis.files[file_id]
        if not getattr(pf, "ok", False):
            continue
        for m in getattr(pf, "methods", None) or ():
            sites = getattr(m, "super_calls", None) or ()
            owner = _as_nonempty_str(getattr(m, "owner", None))
            context = _as_nonempty_str(getattr(m, "owner_context", None))
            name = _as_nonempty_str(getattr(m, "name", None))
            caller_fq = _as_nonempty_str(getattr(m, "fq_name", None)) or name
            if not sites or not name or not caller_fq:
                continue
            modeled = bool(owner) and context in ("instance", "singleton") and owner in ancestry.facts
            verdict = ancestry.super_lookup(owner, name, context) if modeled else None
            if verdict is not None and verdict[0] == CallStatus.RESOLVED_INTERNAL.value and not (verdict[2] and verdict[3]):
                verdict = None
            if verdict is None:
                verdict = (CallStatus.UNRESOLVED.value,
                           "ruby_super_undecided" if modeled else "ruby_super_context_unsupported", None, None, [])
            status, reason, target_fq, target_file, possible = verdict
            resolved = status == CallStatus.RESOLVED_INTERNAL.value
            possible_symbols = sorted(
                {_symbol_id(f, fq) for fq in possible for f in ancestry.tables.fq_files.get(fq, ())}
            ) if not resolved else []
            for loc in sites:
                out.append(ResolvedCall(
                    language="ruby",
                    caller_file=file_id,
                    caller_symbol=_symbol_id(file_id, caller_fq),
                    status=status,
                    confidence=0.8 if resolved else 0.0,
                    reason=reason,
                    callee_file=target_file if resolved else None,
                    callee_symbol=_symbol_id(target_file, target_fq) if resolved else None,
                    callee_name=target_fq if resolved else name,
                    receiver="super",
                    line=getattr(loc, "line", None),
                    possible_callee_symbols=possible_symbols or None,
                ))
    return out


def _superseded_candidate_edges(
    analysis: RubyAnalysis, handled_sites: Set[Tuple[str, str, str, str, int]],
) -> Set[Tuple[str, str, str]]:
    """(file, caller, candidate) keys whose EVERY indexed call site was
    decided by the ancestry pass. Their extractor-candidate edges (e.g. the
    spelled `C#m` candidate of a `C.m` call that actually reaches a
    module_function copy or an inherited class method) are dropped so one
    site never carries two contradictory targets."""
    by_key: Dict[Tuple[str, str, str], Set[Tuple[str, str, str, str, int]]] = {}
    for caller_fq, file_id, call in _iter_indexed_calls(analysis):
        if not file_id:
            continue
        site = _call_site(
            file_id, caller_fq, call.get("receiver"), _as_nonempty_str(call.get("method")),
            (call.get("loc") or {}).get("line") if isinstance(call.get("loc"), Mapping) else None,
        )
        for c in call.get("target_candidates") or ():
            cand = _as_nonempty_str(c)
            if cand:
                by_key.setdefault((file_id, caller_fq, cand), set()).add(site)
    return {k for k, s in by_key.items() if s and s <= handled_sites}


def _build_ruby_producer_by_fq(analysis: RubyAnalysis, guards: Any = None) -> Dict[str, Tuple[str, str, str]]:
    """PVIZ-071 (PASS-21) producer symbol lookup (section 12): indexed
    `fq_name -> (declaring_file_id, type_simple, evidence_kind)` join built
    once, O(producers), over the exact same canonical `producer` evidence
    `build_ruby_producers` already consumes -- no duplicate factory
    inference. A method name resolving to more than one DIFFERING produced
    type maps to a sentinel (empty type_simple) -- ambiguous resolution
    creates no binding. PVIZ-222 (PASS-93): `guards`
    (ruby_producer_guards) drops hints whose repository-level guards fail."""
    out: Dict[str, Tuple[str, str, str]] = {}
    for file_id in sorted(analysis.files.keys()):
        pf = analysis.files[file_id]
        for m in getattr(pf, "methods", None) or ():
            producer = guards.producer(m) if guards is not None else getattr(m, "producer", None)
            if not producer:
                continue
            fq_name = getattr(m, "fq_name", None) or getattr(m, "name", None)
            type_simple = str(producer.get("type_simple") or "")
            evidence_kind = str(producer.get("evidence_kind") or "")
            if not fq_name or not type_simple or evidence_kind not in _PRODUCER_KIND_CONFIDENCE:
                continue
            key = str(fq_name)
            if key in out:
                existing = out[key]
                if existing[1] != type_simple:
                    out[key] = ("", "", "")  # conflicting producer evidence -- ambiguous.
                continue
            out[key] = (file_id, type_simple, evidence_kind)
    return out


def _ar_record_class(
    *, owner_tables: Any, ancestry: Any, roots: Mapping[str, Any], method_fq_to_file: Mapping[str, str], receiver: Any, owner: Any,
    nesting: Any, method: str, chain: Sequence[str], scopes: Optional[Mapping[str, frozenset]] = None,
) -> Optional[Tuple[str, str]]:
    """(class fq, framework root) when `Receiver[.chain..].method` -- or, for method `__element__`, the block parameter of the iterator that
    ends `chain` -- is one record of a class whose superclass chain ends in a framework root the repository's gems provide: every call
    between the constant and the finder / iterator is a name that root defines and the class declares none of them (nor the finder)."""
    if not receiver or owner_tables is None or ancestry is None or not roots:
        return None
    if method != "__element__" and method not in _AR_INSTANCE_FINDERS and method != "new":
        return None
    c0 = owner_tables.resolve_constant(receiver, owner, nesting)
    if not c0 or owner_tables.constant_kinds.get(c0) != {"class"} or (c0, "singleton") in owner_tables.dyn_unknown:
        return None
    root = ancestry.external_root(c0)
    if root not in roots:
        return None
    names = roots[root][0]

    def own(m: str) -> bool:
        return f"{c0}.{m}" in method_fq_to_file or m in owner_tables.dyn_names.get((c0, "singleton"), ())

    chain = tuple(chain)
    if method == "new" and chain:
        return None

    def relation_call(m: str) -> bool:
        # a name the framework root defines, or one of this class's own scopes (`scope :active, -> { where(..) }`): both return a relation
        return (m in names and not own(m)) or m in (scopes or {}).get(c0, ())

    if method == "__element__":
        ok = bool(chain) and chain[-1] in _AR_ITERATORS and not own(chain[-1]) and all(relation_call(m) for m in chain[:-1])
    else:
        ok = not own(method) and all(relation_call(m) for m in chain)
    return (c0, root) if ok else None


_SCHEMA_TABLE = re.compile(r'^\s*create_table\s+"(\w+)"')
_SCHEMA_COLUMN = re.compile(r'^\s*t\.(\w+)\s+"(\w+)"')
_SCHEMA_REFS = re.compile(r'^\s*t\.(?:references|belongs_to)\s+"(\w+)"')


def _plural(word: str) -> str:
    if re.search(r"[^aeiou]y$", word):
        return word[:-1] + "ies"
    if re.search(r"(s|x|z|ch|sh)$", word):
        return word + "es"
    return word + "s"


def _singular(word: str) -> str:
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith("ses") or word.endswith("xes"):
        return word[:-2]
    return word[:-1] if word.endswith("s") and not word.endswith("ss") else word


def _underscore(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name.split("::")[-1]).lower()


def _schema_tables(root: Any) -> Dict[str, List[str]]:
    """table -> column names of db/schema.rb (`create_table "stories"` .. `t.string "title"`, `t.references "user"` -> user_id); {} when absent."""
    try:
        text = (Path(root) / "db" / "schema.rb").read_text(encoding="utf-8", errors="ignore")
    except (OSError, TypeError) as _exc:
        swallowed("analyzer/ruby/ruby_call_graph:_schema_tables", _exc)
        return {}
    tables: Dict[str, List[str]] = {}
    cur: Optional[List[str]] = None
    for line in text.splitlines():
        m = _SCHEMA_TABLE.match(line)
        if m:
            cur = tables.setdefault(m.group(1), [])
            continue
        if cur is None:
            continue
        if line.strip() == "end":
            cur = None
            continue
        r = _SCHEMA_REFS.match(line)
        if r:
            cur.append(r.group(1) + "_id")
            continue
        c = _SCHEMA_COLUMN.match(line)
        if c and c.group(1) not in ("index", "check_constraint", "foreign_key"):
            cur.append(c.group(2))
        elif line.strip().startswith("t.timestamps"):
            cur += ["created_at", "updated_at"]
    return tables


def _attribute_names(col: str) -> List[str]:
    return [col, col + "=", col + "?", col + "_was", col + "_changed?", col + "_before_type_cast", col + "_in_database",
            col + "_change", col + "_will_change!", col + "_came_from_user?", "saved_change_to_" + col, "saved_change_to_" + col + "?",
            col + "_previously_changed?", col + "_previously_was", "restore_" + col + "!", "clear_" + col + "_change"]


def _association_names(kind: str, name: str) -> List[str]:
    if kind in ("has_many", "has_and_belongs_to_many"):
        one = _singular(name)
        return [name, name + "=", one + "_ids", one + "_ids="]
    return [name, name + "=", "build_" + name, "create_" + name, "create_" + name + "!", "reload_" + name, name + "_changed?"]


def _generated_members(analysis: Any, owner_tables: Any, ancestry: Any, roots: Mapping[str, Any]) -> Tuple[Dict[str, frozenset], Dict[str, frozenset]]:
    """(instance members, class members) the framework generates for each class of the repository whose chain ends in a framework root:
    association readers / writers / builders (`belongs_to :user`), scopes (class members), and the attribute readers, writers and
    predicates of the table's columns (db/schema.rb; table = the pluralised underscored class name)."""
    inst: Dict[str, frozenset] = {}
    klass: Dict[str, frozenset] = {}
    if not roots:
        return inst, klass
    from analyzer.dependency_gate import scan_root

    tables = _schema_tables(scan_root())
    rails = ((getattr(analysis, "indexes", None) or {}).get("rails") or {})
    by_file_assoc = rails.get("associations") or {}
    by_file_scope = rails.get("scopes") or {}
    for fq in sorted(owner_tables.constant_kinds):
        if owner_tables.constant_kinds.get(fq) != {"class"} or ancestry.external_root(fq) not in roots:
            continue
        files = owner_tables.constant_files.get(fq, set())
        names: set = set()
        scopes: set = set()
        for f in files:
            for a in by_file_assoc.get(f) or ():
                if isinstance(a, Mapping) and a.get("name"):
                    names.update(_association_names(str(a.get("kind") or ""), str(a["name"])))
            for sc in by_file_scope.get(f) or ():
                n = sc.get("name") if isinstance(sc, Mapping) else sc
                if n:
                    scopes.add(str(n))
        base = _underscore(fq)
        for table in (_plural(base), base):
            for col in tables.get(table, ()):
                names.update(_attribute_names(col))
        if names:
            inst[fq] = frozenset(names)
        if scopes:
            klass[fq] = frozenset(scopes)
    return inst, klass


def _ar_record_class_all(*, primary: Tuple[Any, str, Sequence[str]], alts: Sequence[Mapping[str, Any]], **kw: Any) -> Optional[Tuple[str, str]]:
    """_ar_record_class for a producer and the other producers every write agrees on: one class for all of them, else None."""
    receiver, method, chain = primary
    hit = _ar_record_class(receiver=receiver, method=method, chain=chain, **kw)
    if hit is None:
        return None
    for a in alts or ():
        other = _ar_record_class(receiver=a.get("receiver"), method=str(a.get("method") or ""), chain=tuple(a.get("chain") or ()), **kw)
        if other is None or other[0] != hit[0]:
            return None
    return hit


def _method_record_types(analysis: Any, owner_tables: Any, ancestry: Any, roots: Mapping[str, Any],
                         method_fq_to_file: Mapping[str, str], scopes: Optional[Mapping[str, frozenset]] = None) -> Dict[Tuple[str, str], str]:
    """(owner class, method name) -> class fq, for the instance methods of the repository every returned value of which is one record of a
    framework class (`def find_story; Story.where(..).first; end`; the extractor's `returns` fact)."""
    out: Dict[Tuple[str, str], str] = {}
    if not roots:
        return out
    for pf in analysis.files.values():
        for m in getattr(pf, "methods", None) or ():
            r = getattr(m, "returns", None)
            owner = _as_nonempty_str(getattr(m, "owner", None))
            name = _as_nonempty_str(getattr(m, "name", None))
            if not (r and owner and name and r.get("receiver") and r.get("method")) or _as_nonempty_str(getattr(m, "owner_context", None)) != "instance":
                continue
            hit = _ar_record_class_all(
                primary=(r["receiver"], str(r["method"]), tuple(r.get("chain") or ())), alts=r.get("alts") or (),
                owner_tables=owner_tables, ancestry=ancestry, roots=roots, method_fq_to_file=method_fq_to_file,
                owner=owner, nesting=tuple(getattr(m, "lexical_nesting", None) or ()), scopes=scopes,
            )
            if hit and hit[1] is not None:
                out[(owner, name)] = hit[0]
    return out


def _owner_chain(ancestry: Any, owner: str) -> List[str]:
    """`owner` and its repository superclasses, nearest first."""
    out, seen, cur = [], set(), owner
    while cur and cur not in seen:
        seen.add(cur)
        out.append(cur)
        f = ancestry.facts.get(cur) if ancestry is not None else None
        cur = f.superclass if f is not None and f.is_class else None
    return out


def _owner_chain_with_modules(ancestry: Any, owner: str) -> List[str]:
    """`owner`, its repository superclasses, and every repository module any of them includes or prepends (transitively)."""
    out: List[str] = []
    seen: set = set()
    stack = list(_owner_chain(ancestry, owner))
    while stack:
        cur = stack.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        out.append(cur)
        f = ancestry.facts.get(cur)
        if f is not None:
            for e in list(getattr(f, "includes", ()) or ()) + list(getattr(f, "prepends", ()) or ()):
                if isinstance(e, str):
                    stack.append(e)
    return out


def _class_ivar_records(analysis: Any, owner_tables: Any, ancestry: Any, roots: Mapping[str, Any],
                        method_fq_to_file: Mapping[str, str], method_types: Mapping[Tuple[str, str], str],
                        scopes: Optional[Mapping[str, frozenset]] = None) -> Dict[Tuple[str, str], str]:
    """(class, "@name") -> class fq, for the instance variables every write of which -- in the class's body and in its repository superclasses
    (a controller's `@user` set in ApplicationController) and in the repository modules they include (a concern's `@story = find_story`), any
    method, block or class level -- is one record of the same framework class (`@story = Story.find(..)` in one action, `= find_story` in
    another). Any other write, a write at the top level of a file, a dynamic `instance_variable_set`, or two classes leaves the name untyped."""
    out: Dict[Tuple[str, str], str] = {}
    if not roots or ancestry is None:
        return out
    writes_by: Dict[Tuple[str, str], List[Optional[str]]] = {}
    tainted: set = set()
    for file_id in sorted(analysis.files.keys()):
        writes = getattr(analysis.files[file_id], "ivar_writes", None)
        if writes is None:
            continue
        for w in writes:
            name, owner = _as_nonempty_str(w.get("name")), _as_nonempty_str(w.get("owner"))
            if w.get("kind") == "ivar_set":
                if not name:
                    return {}  # a dynamic name anywhere: any instance variable may be set
                tainted.add(name)
                continue
            if not name or not owner:
                continue
            if owner not in ancestry.facts:
                tainted.add(name)  # written at the top level of a file: where it lands is not known
                continue
            f = w.get("finder")
            cls = None
            if isinstance(f, Mapping) and not f.get("receiver") and f.get("method"):
                # `@story = find_story`: a bare call of a method of this class (or a repository superclass) that returns one record
                for o in _owner_chain(ancestry, owner):
                    cls = method_types.get((o, str(f["method"])))
                    if cls:
                        break
            elif isinstance(f, Mapping) and f.get("receiver") and f.get("method"):
                hit = _ar_record_class_all(
                    primary=(f["receiver"], str(f["method"]), tuple(f.get("chain") or ())), alts=f.get("alts") or (),
                    owner_tables=owner_tables, ancestry=ancestry, roots=roots, method_fq_to_file=method_fq_to_file,
                    owner=owner, nesting=(), scopes=scopes,
                )
                cls = hit[0] if hit else None
            writes_by.setdefault((owner, name), []).append(cls)
    if not writes_by:
        return out
    names_of: Dict[str, set] = {}
    for (o, n) in writes_by:
        names_of.setdefault(o, set()).add(n)
    for cls_fq, facts in ancestry.facts.items():
        if not facts.is_class:
            continue
        chain = _owner_chain_with_modules(ancestry, cls_fq)
        for n in set().union(*(names_of.get(o, set()) for o in chain)) - tainted:
            classes = [c for o in chain for c in writes_by.get((o, n), [])]
            if classes and None not in classes and len(set(classes)) == 1:
                out[(cls_fq, n)] = classes[0]
    return out


def _resolve_ruby_receiver_binds(
    *,
    analysis: RubyAnalysis,
    method_fq_to_file: Mapping[str, str],
    fq_decl_to_file: Mapping[str, str],
    method_declarers: Optional[Mapping[str, Sequence[str]]] = None,
    owner_tables: Optional[_RubyOwnerTables] = None,
    ancestry: Optional[RubyAncestry] = None,
) -> Tuple[List[ResolvedCall], set]:
    """PVIZ-071 (PASS-21): resolve `local.method(...)` call sites whose
    receiver is bound (by rubyextract's ReceiverBindExtractor) to the
    result of a canonical, already-proven producer call. Reuses the exact
    same bare-call/constant-receiver owner cascade `ruby_call_index.py`'s
    `CallIndex.candidates_for` already uses for ordinary calls, and the
    exact same lexical constant lookup `build_ruby_producers` uses to
    resolve a produced type -- never a second, independent resolution
    scheme. Returns (new resolved-call records, suppression keys) where a
    suppression key is `(file_id, caller_fq, receiver_name, method)` for
    every call site this join successfully resolved, so the raw/dropped-
    evidence pass below does not also emit a contradictory diagnostic for
    the same call site.
    """
    from analyzer.ruby.ruby_producer_guards import producer_guards

    guards = producer_guards(analysis, fq_decl_to_file, owner_tables, ancestry)
    producer_by_fq = _build_ruby_producer_by_fq(analysis, guards)
    # PVIZ-207 (PASS-75): proven producer chains.
    chains = (
        _RubyProducerTable(analysis, fq_decl_to_file, owner_tables, ancestry).chains
        if owner_tables is not None and ancestry is not None else {}
    )
    out: List[ResolvedCall] = []
    suppress: set = set()
    _fw_roots_for_binds = _framework_pack()
    _gen_inst, _gen_cls = _generated_members(analysis, owner_tables, ancestry, _fw_roots_for_binds) if owner_tables is not None and ancestry is not None else ({}, {})
    _method_types = _method_record_types(analysis, owner_tables, ancestry, _fw_roots_for_binds, method_fq_to_file, _gen_cls)
    _ivar_records = _class_ivar_records(analysis, owner_tables, ancestry, _fw_roots_for_binds, method_fq_to_file, _method_types, _gen_cls)

    for file_id in sorted(analysis.files.keys()):
        pf = analysis.files[file_id]
        # PVIZ-180 (PASS-56): the script scope's binds join as `<file>`.
        bind_scopes = [
            (
                getattr(m, "fq_name", None) or getattr(m, "name", None),
                _as_nonempty_str(getattr(m, "owner", None)),
                _as_nonempty_str(getattr(m, "owner_context", None)),
                getattr(m, "receiver_binds", None) or (),
                tuple(getattr(m, "lexical_nesting", None) or ()),
            )
            for m in getattr(pf, "methods", None) or ()
        ]
        if _ivar_records:
            # class-wide typed instance variables: the calls on `@name` in every method of the owning class
            extended = []
            for fq_, owner_, ctx_, binds_, nest_ in bind_scopes:
                have = {(getattr(b, "line", None), b.receiver_name, b.method) for b in binds_}
                extra = []
                m_obj = next((m for m in getattr(pf, "methods", None) or () if (getattr(m, "fq_name", None) or getattr(m, "name", None)) == fq_), None)
                for call in (getattr(m_obj, "calls", None) or ()) if m_obj is not None else ():
                    rname = _as_nonempty_str(getattr(call, "receiver", None))
                    cls_ = _ivar_records.get((owner_ or "", rname)) if rname and rname.startswith("@") else None
                    cmeth = _as_nonempty_str(getattr(call, "method", None))
                    cline = getattr(getattr(call, "loc", None), "line", None)
                    if cls_ and cmeth and (cline, rname, cmeth) not in have:
                        have.add((cline, rname, cmeth))
                        extra.append(RubyReceiverBindRef(receiver_name=rname, method=cmeth, producer_method="find",
                                                         producer_receiver="::" + cls_, line=cline))
                extended.append((fq_, owner_, ctx_, tuple(binds_) + tuple(extra), nest_))
            bind_scopes = extended
        bind_scopes.append((_FILE_CALLER, "", "toplevel", getattr(pf, "receiver_binds", None) or (), ()))
        for caller_fq, caller_owner, caller_context, binds, caller_nesting in bind_scopes:
            if not caller_fq:
                continue
            caller_symbol = _symbol_id(file_id, str(caller_fq))

            for bind in binds:
                receiver_name = _as_nonempty_str(getattr(bind, "receiver_name", None))
                method_name = _as_nonempty_str(getattr(bind, "method", None))
                producer_method = _as_nonempty_str(getattr(bind, "producer_method", None))
                if not receiver_name or not method_name or not producer_method:
                    continue

                producer_receiver = getattr(bind, "producer_receiver", None)
                # PVIZ-178 (PASS-56): `s = X.new(...); s.m` -> `X#m` of the
                # exactly-constructed class (instance identity only). An
                # overridden `X.new` is not a construction and falls through
                # to the producer join below.
                cls = None
                finder_root = None
                if producer_method == "new" and owner_tables is not None:
                    cls = owner_tables.constructible_class(
                        producer_receiver or "self", caller_owner, caller_context, False,
                    )
                    if cls and ancestry is not None and _fw_roots_for_binds and ancestry.external_root(cls) in _fw_roots_for_binds:
                        finder_root = ancestry.external_root(cls)  # `story = Story.new`: a record; the framework's names apply to it
                elif producer_receiver is None and producer_method and _method_types and caller_owner:
                    # `story = find_story`: a bare call of a method that returns one record (see _method_record_types)
                    for o in _owner_chain(ancestry, caller_owner):
                        c1 = _method_types.get((o, producer_method))
                        if c1:
                            cls, finder_root = c1, ancestry.external_root(c1)
                            break
                elif (producer_method in _AR_INSTANCE_FINDERS or producer_method == "__element__") and producer_receiver:
                    # accuracy overhaul (Ruby local typing): `story = Story.find(..)`, `@story = Story.where(..).first`, the block parameter
                    # of `Story.where(..).each { |s| .. }`: a record of Story (see _ar_record_class).
                    hit = _ar_record_class_all(
                        primary=(producer_receiver, producer_method, tuple(getattr(bind, "producer_chain", ()) or ())),
                        alts=getattr(bind, "producer_alts", ()) or (),
                        owner_tables=owner_tables, ancestry=ancestry, roots=_fw_roots_for_binds, method_fq_to_file=method_fq_to_file,
                        owner=caller_owner, nesting=caller_nesting, scopes=_gen_cls,
                    )
                    if hit:
                        cls, finder_root = hit
                if (tuple(getattr(bind, "producer_chain", ()) or ()) or producer_method == "__element__") and not finder_root:
                    continue  # a chain or an iterated element is only ever typed by the framework rule above
                if cls:
                    target_fq = f"{cls}#{method_name}"
                    verdict = owner_tables.classify(target_fq, cls, "instance")
                    bind_reason = "ruby_constructed_local_receiver_call"
                    if verdict is None and ancestry is not None:
                        # PVIZ-143 (PASS-66): inherited / mixin method.
                        hit = ancestry.lookup(cls, method_name, "instance")
                        if hit is not None and hit[2]:
                            target_fq, verdict, bind_reason = hit[2], (hit[0], hit[1], hit[3]), hit[1]
                    if (
                        finder_root and (verdict is None or verdict[0] != CallStatus.RESOLVED_INTERNAL.value)
                        and (method_name in _fw_roots_for_binds[finder_root][0] or method_name.startswith(_fw_roots_for_binds[finder_root][1])
                             or method_name in _gen_inst.get(cls, ()))
                        and method_name not in owner_tables.dyn_names.get((cls, "instance"), ())
                        and (cls, "instance") not in owner_tables.dyn_unknown
                    ):
                        # the record answers a name the framework root defines and nothing of the repository's chain claims
                        suppress.add((file_id, str(caller_fq), receiver_name, method_name))
                        out.append(
                            ResolvedCall(
                                language="ruby", caller_file=file_id, caller_symbol=caller_symbol, status=CallStatus.EXTERNAL.value,
                                confidence=0.6, reason="ruby_framework_inherited_call", callee_name=method_name,
                                receiver=receiver_name, line=getattr(bind, "line", None),
                            )
                        )
                        continue
                    if verdict is None or verdict[0] != CallStatus.RESOLVED_INTERNAL.value:
                        continue  # undeclared/ambiguous target -- the raw diagnostic stays.
                    target_file = verdict[2]
                    suppress.add((file_id, str(caller_fq), receiver_name, method_name))
                    out.append(
                        ResolvedCall(
                            language="ruby",
                            caller_file=file_id,
                            caller_symbol=caller_symbol,
                            status=CallStatus.RESOLVED_INTERNAL.value,
                            confidence=0.8,
                            reason=bind_reason,
                            callee_file=target_file,
                            callee_symbol=_symbol_id(target_file, target_fq),
                            callee_name=target_fq,
                            receiver=receiver_name,
                            line=getattr(bind, "line", None),
                        )
                    )
                    continue

                const = (
                    owner_tables.resolve_constant(producer_receiver, caller_owner, caller_nesting)
                    if producer_receiver and owner_tables is not None else None
                )
                if const and owner_tables.constant_kinds.get(const) in ({"class"}, {"module"}):
                    # PVIZ-182/183 (PASS-76, P75-OBS-3): `Const.m` names the
                    # exact lexical constant's singleton `C.m` (or the
                    # singleton-chain definer: module_function / extend self
                    # / inherited class method), never the instance `C#m`.
                    producer_matches = []
                    if f"{const}.{producer_method}" in method_fq_to_file:
                        producer_matches = [f"{const}.{producer_method}"]
                    elif ancestry is not None:
                        pv = ancestry.lookup(const, producer_method, "singleton")
                        if pv is not None and pv[0] == CallStatus.RESOLVED_INTERNAL.value and pv[2]:
                            producer_matches = [pv[2]]
                elif producer_receiver:
                    candidates = [f"{producer_receiver}.{producer_method}", f"{producer_receiver}#{producer_method}"]
                    producer_matches = [c for c in candidates if c in method_fq_to_file]
                else:
                    owner = _ruby_caller_owner(caller_fq)
                    if not owner:
                        continue
                    candidates = [f"{owner}#{producer_method}", f"{owner}.{producer_method}"]
                    producer_matches = [c for c in candidates if c in method_fq_to_file]
                if len(producer_matches) != 1:
                    continue  # unknown or ambiguous producer call -- no binding.
                producer_fq = producer_matches[0]

                hit = producer_by_fq.get(producer_fq)
                chained = chains.get(producer_fq) if hit is None else None
                if hit is None and chained is None:
                    continue  # not a canonical producer -- no binding.
                if chained is not None:
                    # PVIZ-207 (PASS-75): the chain's exact class fq; a
                    # produced value is an instance.
                    type_simple, produced_file = chained.produced
                    target_candidates = [f"{type_simple}#{method_name}"]
                else:
                    _producer_file, type_simple, _evidence_kind = hit
                    if not type_simple:
                        continue  # conflicting producer evidence -- ambiguous.

                    produced = _resolve_ruby_producer_type_fq(
                        owner=_ruby_caller_owner(producer_fq), type_simple=type_simple,
                        fq_decl_to_file=fq_decl_to_file,
                    )
                    if not produced:
                        continue

                    target_candidates = [f"{type_simple}#{method_name}", f"{type_simple}.{method_name}"]
                    if owner_tables is not None:
                        # PASS-76 (P75-OBS-3): the produced class's exact fq
                        # (`Shop::Widget`, not the spelling `Widget`); a
                        # produced value is an instance.
                        type_simple = produced[0]
                        target_candidates = [f"{type_simple}#{method_name}"]
                target_matches = [c for c in target_candidates if c in method_fq_to_file]
                if not target_matches and owner_tables is not None and ancestry is not None:
                    # PASS-76: inherited / mixin method of the produced class.
                    av = ancestry.lookup(type_simple, method_name, "instance")
                    if av is not None and av[0] == CallStatus.RESOLVED_INTERNAL.value and av[2]:
                        target_matches = [av[2]]
                if len(target_matches) != 1:
                    continue  # ambiguous or unresolved owner method -- leave unresolved.
                target_fq = target_matches[0]
                if method_declarers is not None and len(method_declarers.get(target_fq, ())) > 1:
                    continue  # PVIZ-140: reopened owner, no single declaring file.
                target_file = method_fq_to_file[target_fq]

                suppress.add((file_id, str(caller_fq), receiver_name, method_name))
                out.append(
                    ResolvedCall(
                        language="ruby",
                        caller_file=file_id,
                        caller_symbol=caller_symbol,
                        status=CallStatus.RESOLVED_INTERNAL.value,
                        confidence=0.75 if chained is not None else 0.8,
                        reason="ruby_chained_factory_receiver_call" if chained is not None else "ruby_factory_receiver_call",
                        callee_file=target_file,
                        callee_symbol=_symbol_id(target_file, target_fq),
                        callee_name=target_fq,
                        receiver=receiver_name,
                        line=getattr(bind, "line", None),
                    )
                )

    return out, suppress


# Fork patch 0108: constants of Ruby core and of the standard / default libraries.
_RUBY_CORE_AND_STDLIB_CONSTANTS = frozenset(
    """Object BasicObject Module Class Kernel Comparable Enumerable Enumerator Array Hash String Symbol Integer Float Numeric
    Rational Complex Range Regexp MatchData Struct Time Proc Method UnboundMethod Binding Exception StandardError
    RuntimeError ArgumentError NameError NoMethodError TypeError IOError EOFError Errno ThreadError FrozenError KeyError
    StopIteration Math Process Signal GC ObjectSpace Marshal Random Fiber Thread Mutex Queue ConditionVariable IO File Dir
    FileTest Encoding NilClass TrueClass FalseClass Data Ractor ENV ARGV RbConfig Set JSON YAML Psych ERB FileUtils
    Tempfile Tmpdir Pathname URI Net OpenSSL Digest Base64 Logger StringIO Timeout CGI Open3 Shellwords Forwardable
    Singleton Observable Benchmark Date DateTime BigDecimal SecureRandom Zlib Socket TCPSocket TCPServer UDPSocket PP
    Find Etc OptionParser OpenStruct""".split()
)


def build_ruby_call_graph(
    *,
    analysis: RubyAnalysis,
    tables: Any,
    min_confidence: float = 0.6,
    consume_producer_receivers: bool = True,
) -> List[ResolvedCall]:
    """`consume_producer_receivers=False` is the PVIZ-071 (PASS-21) ablation
    switch (section 16): bypasses the receiver-binds join entirely so tests
    can prove the newly-resolved `ruby_factory_receiver_call` edges
    disappear when this consumption step is disabled."""
    method_fq_to_file = build_method_fq_to_file(analysis)
    method_declarers = build_method_declarers(analysis=analysis, method_fq_to_file=method_fq_to_file)
    constant_fq_to_file = dict(getattr(tables, "fq_decl_to_file", {}) or {})
    constant_fq_to_files = dict(getattr(tables, "fq_decl_to_files", {}) or {})
    # Fork patch 0108 (CALLGRAPH-01): the last segment of every constant the repository declares (class, module, value).
    declared_constant_leaves: Set[str] = {
        str(fq).rsplit("::", 1)[-1] for fq in list(constant_fq_to_file) + list(constant_fq_to_files)
    }
    # Only constants Ruby itself ships are taken as external: a repository can also define a constant in a file the
    # analyzer does not parse (`.thor` fixtures, generated code), which a name absent from the tables cannot tell apart
    # from a gem constant.
    core_constants = _RUBY_CORE_AND_STDLIB_CONSTANTS
    # Fork patch 0126: the name of every method the repository declares (`A::B#m`, `A::B.m` -> `m`), with
    # the names it defines without a `def`: `alias` / `alias_method`, `attr_*`, `define_method` with a
    # literal name. A definition whose name is computed (`define_method(name)`) leaves the name set
    # incomplete: nothing can then be called "declared nowhere".
    declared_method_leaves: Set[str] = {
        (str(fq).rsplit("#", 1)[-1] if "#" in str(fq) else str(fq).rsplit(".", 1)[-1])
        for fq in list(method_fq_to_file) + list(method_declarers or ())
    }
    declared_names_complete = True
    # accuracy overhaul: in a spec / test file a receiverless call cannot reach a method of the application's own code (`def create` of a
    # controller), only what the test files themselves declare (spec/support helpers); the test frameworks' names are judged against those.
    _test_declared_leaves: Set[str] = {
        (str(fq).rsplit("#", 1)[-1] if "#" in str(fq) else str(fq).rsplit(".", 1)[-1])
        for fq, _f in method_fq_to_file.items() if _TEST_FILE.search(str(_f))
    }
    _file_declared_leaves: Dict[str, Set[str]] = {}
    for fq, _f in method_fq_to_file.items():
        _file_declared_leaves.setdefault(str(_f), set()).add(
            str(fq).rsplit("#", 1)[-1] if "#" in str(fq) else str(fq).rsplit(".", 1)[-1])
    _tf_names, _tf_roots, _tf_constants, _tf_rnames, _tf_rroots = _test_framework_pack()
    _fw_roots = _framework_pack()
    _core_cls_table = _core_classes()
    for _fid in sorted(analysis.files.keys()):
        for _d in getattr(analysis.files[_fid], "dynamic_method_defs", None) or ():
            _dn = _as_nonempty_str(_d.get("name")) if isinstance(_d, Mapping) else None
            if _dn:
                declared_method_leaves.add(_dn)
                if _d.get("via") in ("attr_writer", "attr_accessor", "attr"):
                    declared_method_leaves.add(_dn + "=")
            elif isinstance(_d, Mapping) and _d.get("dynamic_name"):
                declared_names_complete = False

    # PVIZ-139 (PASS-42): one edge per calling method. The file graph keeps
    # its own per-(file, file, target) dedup in ruby_build_artifacts.
    resolved_edges: Sequence[CallEdge] = build_call_edges(
        analysis=analysis,
        method_fq_to_file=method_fq_to_file,
        constant_fq_to_file=constant_fq_to_file,
        constant_fq_to_files=constant_fq_to_files,
        min_confidence=min_confidence,
        per_caller=True,
    )

    out: List[ResolvedCall] = []
    # (file, caller_fq, target) handled by a typed record below; a raw call
    # is suppressed only when one of ITS OWN target candidates (or its own
    # constant receiver) is in here (PVIZ-144).
    handled_targets: Set[Tuple[str, str, str]] = set()

    # PVIZ-040 (PASS-39): same-file same-owner calls, which build_call_edges
    # (shared with the no-self-loop file graph) never emits.
    same_file_calls, same_file_handled, same_file_stale = _resolve_ruby_same_file_calls(analysis)

    owner_tables = _RubyOwnerTables(analysis)
    _repo_const_leaves: Set[str] = {str(c).rsplit("::", 1)[-1] for c in (getattr(owner_tables, "constant_kinds", None) or {})}
    ancestry = RubyAncestry(analysis, owner_tables)
    _gen_inst_main, _gen_cls_main = _generated_members(analysis, owner_tables, ancestry, _framework_pack())
    _pre_calls, _pre_handled, ancestry_sites, prepend_shadowed = _resolve_ruby_ancestry_calls(
        analysis, owner_tables, ancestry,
    )
    superseded = _superseded_candidate_edges(analysis, ancestry_sites)

    multi_declarer_emitted: Set[Tuple[str, str, str]] = set()
    const_guard = _ConstantReceiverGuard(analysis, owner_tables)
    for ce in resolved_edges:
        if not ce.source_file or not ce.target_file:
            continue
        edge_key = (ce.source_file, ce.source_method, ce.target)
        if edge_key in superseded:
            continue  # PASS-66: the ancestry pass decided every such site.
        handled_targets.add(edge_key)
        if (ce.reason or "").startswith("ruby_constant_receiver_exact:"):
            why = const_guard.reason(ce.target)
            if why == "ruby_constant_receiver_namespace_only_module" and _gem_backed_constant(ce.target.split("::", 1)[0]):
                # accuracy overhaul L1 -> L4: the module is a locked gem's namespace the repository reopens (`module Rails; ..`): its
                # singleton methods (`Rails.application`, `.env`, `.root`) are the gem's.
                label = (ce.reason or "").split(":", 1)[1]
                out.append(
                    ResolvedCall(
                        language="ruby", caller_file=ce.source_file, caller_symbol=_symbol_id(ce.source_file, ce.source_method),
                        status=CallStatus.EXTERNAL.value, confidence=0.6, reason="ruby_gem_constant_call",
                        callee_name=label[len(ce.target) + 1:] if label.startswith(ce.target + ".") else None, receiver=ce.target,
                    )
                )
                continue
            if why:
                # CR01-B: no edge to a wrapper / value declaration (see _ConstantReceiverGuard).
                label = (ce.reason or "").split(":", 1)[1]
                out.append(
                    ResolvedCall(
                        language="ruby",
                        caller_file=ce.source_file,
                        caller_symbol=_symbol_id(ce.source_file, ce.source_method),
                        status=CallStatus.UNRESOLVED.value,
                        confidence=0.0,
                        reason=why,
                        callee_name=label[len(ce.target) + 1:] if label.startswith(ce.target + ".") else None,
                        receiver=ce.target,
                    )
                )
                continue
        if edge_key in same_file_stale:
            # The fq is also declared in the caller's own file; the
            # same-file pass already emitted the AMBIGUOUS record.
            continue
        caller_symbol = _symbol_id(ce.source_file, ce.source_method)
        if len(method_declarers.get(ce.target, ())) > 1:
            # PVIZ-140 (PASS-42): a reopened owner declares this exact fq in
            # several files; which definition runs depends on load order,
            # so no declarer is picked.
            if edge_key in multi_declarer_emitted:
                continue
            multi_declarer_emitted.add(edge_key)
            out.append(
                ResolvedCall(
                    language="ruby",
                    caller_file=ce.source_file,
                    caller_symbol=caller_symbol,
                    status=CallStatus.AMBIGUOUS.value,
                    confidence=0.0,
                    reason="ruby_target_declared_in_multiple_files",
                    callee_name=ce.target,
                )
            )
            continue
        out.append(
            ResolvedCall(
                language="ruby",
                caller_file=ce.source_file,
                caller_symbol=caller_symbol,
                status=CallStatus.RESOLVED_INTERNAL.value,
                confidence=float(ce.confidence),
                reason=ce.reason or "ruby_call_edge_resolved",
                callee_file=ce.target_file,
                callee_symbol=_symbol_id(ce.target_file, ce.target),
                callee_name=ce.target,
            )
        )

    # PVIZ-208 (PASS-76): a prepended module decided these same-owner sites.
    out.extend(
        c for c in same_file_calls
        if c.status == CallStatus.UNRESOLVED.value
        or (c.caller_file, c.caller_symbol, c.callee_name or "") not in prepend_shadowed
    )

    # PASS-56 (PVIZ-178/179/180): constructed receivers + `initialize`,
    # same-file constant receivers, script-scope calls to top-level defs.
    # PASS-66 (PVIZ-143): exact ancestry for targets not declared on the
    # receiving owner itself.
    owner_calls, owner_handled = _resolve_ruby_bounded_owner_calls(analysis, owner_tables, ancestry)
    out.extend(owner_calls)
    out.extend(_pre_calls)
    # PVIZ-223 (PASS-83): `super` sites.
    out.extend(_resolve_ruby_super_calls(analysis, ancestry))
    ancestry_handled = _pre_handled
    owner_handled = owner_handled | ancestry_handled

    # PVIZ-071 (PASS-21): producer-receiver join, built once.
    receiver_bind_suppress: set = set()
    if consume_producer_receivers:
        bind_resolved, receiver_bind_suppress = _resolve_ruby_receiver_binds(
            analysis=analysis, method_fq_to_file=method_fq_to_file, fq_decl_to_file=constant_fq_to_file,
            method_declarers=method_declarers, owner_tables=owner_tables, ancestry=ancestry,
        )
        out.extend(bind_resolved)

    # Surface evidence that build_call_edges had to drop, so the limitation
    # is explicit rather than silently invisible.
    seen_raw: set = set()
    for caller_fq, source_file, call in list(_iter_indexed_calls(analysis)) + list(
        _iter_parsed_file_calls(analysis)
    ):
        method = _as_nonempty_str(call.get("method"))
        if not method:
            continue
        file_id = (
            _as_nonempty_str(call.get("file")) or source_file
            or _unique_declaring_file(method_declarers, caller_fq)
        )
        if not file_id:
            continue  # PVIZ-176 (PASS-66): no file identity -- never a guessed one.
        receiver = call.get("receiver")
        receiver_kind = call.get("receiver_kind")
        key = _raw_call_key(file_id, caller_fq, receiver, receiver_kind, method)
        # accuracy overhaul (2026-12-11): a call made directly in an RSpec group body and one of the same name inside another block
        # of the same caller are decided apart (the group rule applies to the first only), so they are two diagnostics
        seen_key = key + (bool(call.get("rspec_group")),)
        if seen_key in seen_raw or (
            # the typed-file fallback (_iter_parsed_file_calls, after every indexed call) carries no location and no group
            # flag: it repeats a site already seen under either key
            not call.get("loc") and (key + (False,) in seen_raw or key + (True,) in seen_raw)
        ):
            continue
        seen_raw.add(seen_key)
        if key in same_file_handled or key in owner_handled:
            continue
        own_targets = [_as_nonempty_str(c) for c in (call.get("target_candidates") or ())]
        if _looks_like_constant(_as_nonempty_str(receiver)):
            own_targets.append(_as_nonempty_str(receiver))  # constant-receiver fallback target.
        if any((file_id, caller_fq, t) in handled_targets for t in own_targets if t):
            continue
        if _is_value_operator_call(method, receiver, receiver_kind):
            continue

        caller_symbol = _symbol_id(file_id, caller_fq)
        if (file_id, caller_fq, _as_nonempty_str(receiver), method) in receiver_bind_suppress:
            # PVIZ-071 (PASS-21): this exact call site was already resolved
            # by the producer-receiver join above -- do not also emit a
            # contradictory unresolved/ambiguous/external diagnostic for it.
            continue

        if bool(call.get("dynamic")):
            # accuracy overhaul (owner decision 2026-12-10): `send(name)` / `const_get(name)` with a name computed at
            # run time is DYNAMIC; with a literal (`send(:save)`) the name is in the source -- left UNRESOLVED
            computed = _ruby_computed_name_call(method, call.get("raw"))
            out.append(
                ResolvedCall(
                    language="ruby",
                    caller_file=file_id,
                    caller_symbol=caller_symbol,
                    status=CallStatus.DYNAMIC.value if computed else CallStatus.UNRESOLVED.value,
                    confidence=0.8 if computed else 0.0,
                    reason="ruby_dynamic_call",
                    callee_name=method,
                    receiver=_as_nonempty_str(receiver) or None,
                    line=(call.get("loc") or {}).get("line") if isinstance(call.get("loc"), Mapping) else None,
                    dynamic_kind="computed_name" if computed else None,
                )
            )
            continue

        if bool(call.get("receiver_block_param")):
            # accuracy overhaul (DYNAMIC calls): `blk.call(..)` on the def's own `&blk` parameter, never rebound or
            # shadowed in the body (the extractor proves it) -- the block the caller passed
            _bl = call.get("loc")
            out.append(
                ResolvedCall(
                    language="ruby", caller_file=file_id, caller_symbol=caller_symbol, status=CallStatus.DYNAMIC.value,
                    confidence=0.8, reason="ruby_block_parameter_call", callee_name=method,
                    receiver=_as_nonempty_str(receiver) or None,
                    line=_bl.get("line") if isinstance(_bl, Mapping) else None, dynamic_kind="parameter",
                )
            )
            continue

        _core_cls = (_core_receiver_class(call.get("core_recv"), _core_cls_table, method_fq_to_file, _repo_const_leaves)
                     if call.get("core_recv") and _core_cls_table else None)
        _core_hit = _core_dispatch(_core_cls, method, _core_cls_table, method_fq_to_file) if _core_cls else None
        if _core_hit is not None:
            # accuracy overhaul (Ruby core typing, 2026-12-11): the receiver is a core value the code shows (a literal, `Hash.new`,
            # a local every write of which is one, a chain of core calls with one return class each): Ruby core runs the method
            # (EXTERNAL), or the repository's reopening of that core class does (an edge). A method neither defines stays open.
            _cl = call.get("loc")
            _cline = _cl.get("line") if isinstance(_cl, Mapping) else None
            if _core_hit[0] == "repo":
                _tfile = method_fq_to_file.get(_core_hit[1])
                out.append(ResolvedCall(
                    language="ruby", caller_file=file_id, caller_symbol=caller_symbol, status=CallStatus.RESOLVED_INTERNAL.value,
                    confidence=0.85, reason="ruby_core_class_reopened_method_call", callee_file=_tfile,
                    callee_symbol=_symbol_id(_tfile, _core_hit[1]) if _tfile else None, callee_name=method,
                    receiver=_as_nonempty_str(receiver) or None, line=_cline,
                ))
            else:
                out.append(ResolvedCall(
                    language="ruby", caller_file=file_id, caller_symbol=caller_symbol, status=CallStatus.EXTERNAL.value,
                    confidence=0.85, reason="ruby_core_method_call", callee_name=method,
                    receiver=_as_nonempty_str(receiver) or None, line=_cline,
                ))
            continue

        candidates = [c for c in (call.get("target_candidates") or ()) if _as_nonempty_str(c)]
        receiver_str = _as_nonempty_str(receiver)
        _loc = call.get("loc") if isinstance(call, Mapping) else None
        _line = (call.get("line") if isinstance(call, Mapping) else None) or (
            _loc.get("line") if isinstance(_loc, Mapping) else None)
        _line = _line if isinstance(_line, int) else None
        if len(candidates) > 1:
            out.append(
                ResolvedCall(
                    language="ruby",
                    caller_file=file_id,
                    caller_symbol=caller_symbol,
                    status=CallStatus.AMBIGUOUS.value,
                    confidence=0.0,
                    reason="ruby_multiple_target_candidates",
                    callee_name=method,
                    receiver=receiver_str or None,
                    line=_line,
                )
            )
        elif receiver_str == "self" and _as_nonempty_str(receiver_kind) in ("", "self") and (
            _fw_roots and (caller_fq.rpartition("#")[0] or caller_fq.rpartition(".")[0]) in ancestry.facts
            and ancestry.external_root(caller_fq.rpartition("#")[0] or caller_fq.rpartition(".")[0]) in _fw_roots
            and (
                method in _fw_roots[ancestry.external_root(caller_fq.rpartition("#")[0] or caller_fq.rpartition(".")[0])][0]
                or method.startswith(_fw_roots[ancestry.external_root(caller_fq.rpartition("#")[0] or caller_fq.rpartition(".")[0])][1])
                or method in _gen_inst_main.get(caller_fq.rpartition("#")[0] or caller_fq.rpartition(".")[0], ())
                or method in _gen_cls_main.get(caller_fq.rpartition("#")[0] or caller_fq.rpartition(".")[0], ())
            )
            and not any(method in owner_tables.dyn_names.get((caller_fq.rpartition("#")[0] or caller_fq.rpartition(".")[0], c_), ())
                        or ((caller_fq.rpartition("#")[0] or caller_fq.rpartition(".")[0]), c_) in owner_tables.dyn_unknown
                        for c_ in ("instance", "singleton"))
        ):
            # accuracy overhaul: `self.banned_at = ..`, `self.id`, `self.errors` in a model: a name the framework root defines or the
            # class's own generated association / scope / column member (see _generated_members)
            out.append(
                ResolvedCall(
                    language="ruby", caller_file=file_id, caller_symbol=caller_symbol, status=CallStatus.EXTERNAL.value,
                    confidence=0.6, reason="ruby_framework_inherited_call", callee_name=method, receiver=receiver_str, line=_line,
                )
            )
        elif receiver_str == "self" and _as_nonempty_str(receiver_kind) in ("", "self"):
            # PASS-42 (PVIZ-144): with receiver-precise keys an unresolved
            # `self.m` is no longer hidden behind a same-caller bare `m`; it
            # names the caller's own object (inherited/mixin/dynamic target),
            # so it is UNRESOLVED, not an EXTERNAL receiver.
            out.append(
                ResolvedCall(
                    language="ruby",
                    caller_file=file_id,
                    caller_symbol=caller_symbol,
                    status=CallStatus.UNRESOLVED.value,
                    confidence=0.0,
                    reason="ruby_self_receiver_unresolved",
                    callee_name=method,
                    receiver=receiver_str,
                    line=_line,
                )
            )
        elif receiver_str and _looks_like_constant(receiver_str):
            head = receiver_str.lstrip(":").split("::", 1)[0].split(".", 1)[0]
            _top = receiver_str.lstrip(":").split("::", 1)[0].split(".", 1)[0]
            _fw_root = ancestry.external_root(_top) if _fw_roots and _top in ancestry.facts else None
            if _fw_root in _fw_roots and method not in owner_tables.dyn_names.get((_top, "singleton"), ())                     and (_top, "singleton") not in owner_tables.dyn_unknown and (
                method in _fw_roots[_fw_root][0] or method.startswith(_fw_roots[_fw_root][1])
                or method in _gen_cls_main.get(_top, ())
            ):
                # accuracy overhaul L2 -> L4: a class of the repository whose superclass chain ends in a framework root the repository's gems
                # provide (`Story < ApplicationRecord < ActiveRecord::Base`), called, or chained, with a name that root defines and no
                # declaration of the repository's chain claims (the ancestry pass above has already taken every exact one).
                out.append(
                    ResolvedCall(
                        language="ruby", caller_file=file_id, caller_symbol=caller_symbol, status=CallStatus.EXTERNAL.value,
                        confidence=0.6, reason="ruby_framework_inherited_call", callee_name=method, receiver=receiver_str, line=_line,
                    )
                )
                continue
            if head not in _tf_constants and (
                _top not in declared_constant_leaves or const_guard.reason(_top) == "ruby_constant_receiver_namespace_only_module"
            ) and _gem_backed_constant(_top):
                # accuracy overhaul L1 -> L4: a call, or a chain, rooted at a constant that is a locked gem's namespace and that no class
                # or module of the repository owns (or the repository only reopens as a namespace): the gem's, whatever the chain.
                out.append(
                    ResolvedCall(
                        language="ruby", caller_file=file_id, caller_symbol=caller_symbol, status=CallStatus.EXTERNAL.value,
                        confidence=0.6, reason="ruby_gem_constant_call", callee_name=method, receiver=receiver_str, line=_line,
                    )
                )
                continue
            if head in _tf_constants and head not in declared_constant_leaves:
                # accuracy overhaul L2: `RSpec.describe`, `Minitest::Test`: the test framework's own constant, which no
                # class or module of the repository declares.
                out.append(
                    ResolvedCall(
                        language="ruby", caller_file=file_id, caller_symbol=caller_symbol,
                        status=CallStatus.EXTERNAL.value, confidence=0.6, reason="ruby_test_framework_api_call",
                        callee_name=method, receiver=receiver_str, line=_line,
                    )
                )
                continue
            if head in core_constants and receiver_str.rsplit("::", 1)[-1] not in declared_constant_leaves:
                # Fork patch 0108: the receiver's root constant ships with Ruby (core or standard library) and no class,
                # module or value of the repository carries that constant's name (`File.expand_path`, `Dir.glob`): the
                # call reaches Ruby's own object, EXTERNAL, not "ambiguous".
                out.append(
                    ResolvedCall(
                        language="ruby",
                        caller_file=file_id,
                        caller_symbol=caller_symbol,
                        status=CallStatus.EXTERNAL.value,
                        confidence=0.6,
                        reason="ruby_constant_receiver_not_declared_in_repository",
                        callee_name=method,
                        receiver=receiver_str,
                        line=_line,
                    )
                )
                continue
            out.append(
                ResolvedCall(
                    language="ruby",
                    caller_file=file_id,
                    caller_symbol=caller_symbol,
                    status=CallStatus.AMBIGUOUS.value,
                    confidence=0.0,
                    reason="ruby_ambiguous_constant_receiver_ownership",
                    callee_name=method,
                    receiver=receiver_str,
                    line=_line,
                )
            )
        elif receiver_str:
            # Fork patch 0126: the receiver (a local, an instance variable, a call result) has no known
            # type. Every such call used to be EXTERNAL (`ruby_unresolved_receiver_external_or_unknown`,
            # confidence 0.0), also when a class of the repository declares a method of that name; in the
            # accuracy sample of sinatra 6 of 25 EXTERNAL answers were calls of repository methods
            # (`@hash.slice` on Sinatra::IndifferentHash, `app.instrument`). As for the other languages:
            # a name the repository declares nowhere can only reach Ruby or a gem (EXTERNAL); a name it
            # does declare is not provably external (UNRESOLVED).
            _declared = method in declared_method_leaves
            _recv_owner = (caller_fq.rpartition("#")[0] or caller_fq.rpartition(".")[0]) if caller_fq != _FILE_CALLER else ""
            _recv_root = ancestry.external_root(_recv_owner) if _fw_roots and _recv_owner in ancestry.facts else None
            _head = _LEADING_IDENT.match(receiver_str)
            if _recv_root in _fw_roots and _head and _head.group(0) in _fw_roots[_recv_root][2] and not any(
                f"{_o}#{_head.group(0)}" in method_fq_to_file or f"{_o}.{_head.group(0)}" in method_fq_to_file
                or _head.group(0) in owner_tables.dyn_names.get((_o, "instance"), ())
                for _o in _owner_chain(ancestry, _recv_owner)
            ):
                # accuracy overhaul (Rails controllers): a call chain rooted at one of the framework's own objects (`params[:id].to_s`,
                # `session.keys`, `cookies.delete`, `request.remote_ip`), none of which the controller's chain redefines: the framework's
                out.append(
                    ResolvedCall(
                        language="ruby", caller_file=file_id, caller_symbol=caller_symbol, status=CallStatus.EXTERNAL.value,
                        confidence=0.6, reason="ruby_framework_object_call", callee_name=method, receiver=receiver_str, line=_line,
                    )
                )
                continue
            _root_m = _LEADING_IDENT.match(receiver_str) if _TEST_FILE.search(file_id) else None
            if _root_m and method in (_tf_names | _tf_rnames) and (
                (_root_m.group(0) in _tf_roots and _root_m.group(0) not in declared_method_leaves)
                or (_root_m.group(0) in _tf_rroots and _root_m.group(0) not in _test_declared_leaves)
            ):
                # accuracy overhaul L2: a chain rooted at the test framework's own entry call (`expect(x).to ..`,
                # `allow(x).to receive(..).and_return(..)`) stays inside the framework, whatever the repository declares
                # under the name of a link (`to`).
                out.append(
                    ResolvedCall(
                        language="ruby", caller_file=file_id, caller_symbol=caller_symbol,
                        status=CallStatus.EXTERNAL.value, confidence=0.6, reason="ruby_test_framework_api_call",
                        callee_name=method, receiver=receiver_str, line=_line,
                    )
                )
                continue
            out.append(
                ResolvedCall(
                    language="ruby",
                    caller_file=file_id,
                    caller_symbol=caller_symbol,
                    status=CallStatus.UNRESOLVED.value if _declared else CallStatus.EXTERNAL.value,
                    # the repository also defines methods under computed names (`define_method(name)`):
                    # "declared nowhere" is then weaker evidence, and says so (own reason, lower confidence)
                    confidence=0.1 if _declared else (0.6 if declared_names_complete else 0.3),
                    reason=("ruby_unknown_receiver_method_declared_in_repository" if _declared
                            else "ruby_method_not_declared_in_repository" if declared_names_complete
                            else "ruby_method_not_declared_in_repository_computed_names_exist"),
                    callee_name=method,
                    receiver=receiver_str,
                    line=_line,
                )
            )
        else:
            # A call WITHOUT a receiver that no rule above settled (`audit(entry)`, `label` in a class whose
            # ancestors are open, `puts`). It had no branch here: such a call was in no row and in no count.
            # The same rule as for an unknown receiver: a name the repository declares nowhere can only reach
            # Ruby itself or a gem (EXTERNAL); a name it does declare is not provably external (UNRESOLVED).
            _declared = method in declared_method_leaves
            _own_owner = (caller_fq.rpartition("#")[0] or caller_fq.rpartition(".")[0]) if caller_fq != _FILE_CALLER else ""
            _own_root = ancestry.external_root(_own_owner) if _fw_roots and _own_owner in ancestry.facts else None
            if _own_root in _fw_roots and (
                method in _fw_roots[_own_root][0] or method.startswith(_fw_roots[_own_root][1])
                or method in _gen_inst_main.get(_own_owner, ()) or method in _gen_cls_main.get(_own_owner, ())
            ) and not any(method in owner_tables.dyn_names.get((_own_owner, c_), ()) or (_own_owner, c_) in owner_tables.dyn_unknown
                          for c_ in ("instance", "singleton")):
                # accuracy overhaul: a receiverless call inside a class whose chain ends in a framework root (`id`, `save`, `errors` in a
                # model) with a name the root defines, or the class's own associations / scopes / columns (see _generated_members)
                out.append(
                    ResolvedCall(
                        language="ruby", caller_file=file_id, caller_symbol=caller_symbol, status=CallStatus.EXTERNAL.value,
                        confidence=0.6, reason="ruby_framework_inherited_call", callee_name=method, receiver=None, line=_line,
                    )
                )
                continue
            if _TEST_FILE.search(file_id) and (
                (method in _tf_names and not _declared) or (method in _tf_rnames and method not in _test_declared_leaves)
                # accuracy overhaul (2026-12-11): made directly in an RSpec example-group body (`RSpec.describe X do it .. end`,
                # the extractor's rspec_group) the name is the group's DSL, whatever another file declares under it (a Minitest
                # helper's `it`, the app DSL's `before`) -- unless this file itself defines it
                or (bool(call.get("rspec_group")) and method in (_tf_names | _tf_rnames)
                    and method not in _file_declared_leaves.get(file_id, ())
                    # a group-level `extend` of anything but a module Ruby ships may bring the name into the group body
                    and all(str(x).lstrip(":") in core_constants for x in call.get("rspec_group_extends") or ()))
            ):
                # accuracy overhaul L2: a receiverless call of the test framework's DSL (`describe`, `it`, `let`, `eq`,
                # `assert_equal`) in a test file; no class of the repository declares the name.
                out.append(
                    ResolvedCall(
                        language="ruby", caller_file=file_id, caller_symbol=caller_symbol,
                        status=CallStatus.EXTERNAL.value, confidence=0.6, reason="ruby_test_framework_api_call",
                        callee_name=method, receiver=None, line=_line,
                    )
                )
                continue
            out.append(
                ResolvedCall(
                    language="ruby",
                    caller_file=file_id,
                    caller_symbol=caller_symbol,
                    status=CallStatus.UNRESOLVED.value if _declared else CallStatus.EXTERNAL.value,
                    confidence=0.1 if _declared else (0.6 if declared_names_complete else 0.3),
                    reason=("ruby_unqualified_call_unresolved" if _declared
                            else "ruby_method_not_declared_in_repository" if declared_names_complete
                            else "ruby_method_not_declared_in_repository_computed_names_exist"),
                    callee_name=method,
                    receiver=None,
                    line=_line,
                )
            )

    # Finding M18 (owner decision 2026-11-12): `@app.call(env)`, `builder.use(..)` on a receiver of unknown
    # type stay UNRESOLVED; when the repository declares exactly ONE method of that name, that method is
    # offered as a candidate (analyzer_store/candidate_edges.py). Names the repository also defines without
    # a `def` (attr_*, alias, define_method) are left out: the one `def` may not be the one that runs.
    from analyzer_store.candidate_edges import attach_unique_name_candidates, unique_name_index

    def _method_declarations():
        fq_files = getattr(tables, "fq_files", None) or {}
        for _fq, _file in method_fq_to_file.items():
            _fqs = str(_fq)
            _leaf = _fqs.rsplit("#", 1)[-1] if "#" in _fqs else _fqs.rsplit(".", 1)[-1]
            for _f in sorted(fq_files.get(_fq) or {_file}):
                yield _leaf, str(_f), _symbol_id(str(_f), _fqs)

    _undeclared_definitions = set()
    for _fid in analysis.files.keys():
        for _d in getattr(analysis.files[_fid], "dynamic_method_defs", None) or ():
            _dn = _as_nonempty_str(_d.get("name")) if isinstance(_d, Mapping) else None
            if _dn:
                _undeclared_definitions.update((_dn, _dn + "="))
    attach_unique_name_candidates(
        out, unique_name_index(_method_declarations()), language="ruby",
        reasons=frozenset({"ruby_unknown_receiver_method_declared_in_repository"}),
        excluded_names=_undeclared_definitions,
    )

    out.sort(
        key=lambda c: (
            c.caller_file,
            c.caller_symbol,
            c.callee_name or "",
            c.status,
            c.callee_file or "",
            c.receiver or "",
            c.line or 0,
        )
    )
    return out


_PRODUCER_KIND_CONFIDENCE: Dict[str, float] = {
    "direct_return": 0.85,
    "local_constructed_return": 0.8,
    "branch_agreement": 0.75,
}


def _resolve_ruby_producer_type_fq(
    *, owner: Any, type_simple: str, fq_decl_to_file: Mapping[str, str],
) -> Optional[Tuple[str, str]]:
    """(declared fq, declaring file) a bare/qualified `type_simple`
    constant name denotes, via real Ruby lexical constant lookup (search
    enclosing namespaces outward, most specific first), or None."""
    if "::" in type_simple:
        hit = fq_decl_to_file.get(type_simple)
        return (type_simple, hit) if hit else None
    owner_parts = owner.split("::") if owner else []
    for i in range(len(owner_parts), 0, -1):
        candidate = "::".join(owner_parts[:i]) + f"::{type_simple}"
        hit = fq_decl_to_file.get(candidate)
        if hit:
            return candidate, hit
    hit = fq_decl_to_file.get(type_simple)
    return (type_simple, hit) if hit else None


def _resolve_ruby_producer_type(
    *, owner: Any, type_simple: str, fq_decl_to_file: Mapping[str, str],
) -> Any:
    """Resolve a bare/qualified `type_simple` constant name to a concrete
    declaring file, via real Ruby lexical constant lookup (search enclosing
    namespaces outward, most specific first) -- reused identically by
    `build_ruby_producers` (PVIZ-067) and the PVIZ-071 (PASS-21)
    receiver-binding join, never a repository-global same-name join."""
    hit = _resolve_ruby_producer_type_fq(owner=owner, type_simple=type_simple, fq_decl_to_file=fq_decl_to_file)
    return hit[1] if hit else None


class _RubyProducerTable:
    """PVIZ-207 (PASS-75): proven producer chains
    (analyzer_store.producer_chaining) over rubyextract's `producer`
    evidence. A direct producer's class is its constant resolved by the
    lexical lookup above (fq identity). A `producer_chain` value-site call
    resolves through the exact PASS-66 ancestry lookup only: a bare call
    to the caller's own owner in its Prism context (instance /
    singleton), a constant-qualified call to that constant's singleton
    chain. Anything not RESOLVED there is unknown and stops the chain."""

    def __init__(
        self, analysis: RubyAnalysis, fq_decl_to_file: Mapping[str, str],
        owner_tables: _RubyOwnerTables, ancestry: RubyAncestry,
    ) -> None:
        from analyzer.ruby.ruby_producer_guards import producer_guards

        guards = producer_guards(analysis, fq_decl_to_file, owner_tables, ancestry)
        direct: Dict[str, Optional[Tuple[str, str]]] = {}
        chain_methods: Dict[str, List[Any]] = {}
        self.files: Dict[str, str] = {}
        for file_id in sorted(analysis.files.keys()):
            for m in getattr(analysis.files[file_id], "methods", None) or ():
                producer = guards.producer(m)
                fq = str(getattr(m, "fq_name", None) or getattr(m, "name", None) or "")
                if not producer or not fq:
                    continue
                evidence_kind = str(producer.get("evidence_kind") or "")
                if evidence_kind in _PRODUCER_KIND_CONFIDENCE and producer.get("type_simple"):
                    resolved = _resolve_ruby_producer_type_fq(
                        owner=getattr(m, "owner", None), type_simple=str(producer["type_simple"]),
                        fq_decl_to_file=fq_decl_to_file,
                    )
                    if fq in direct and direct[fq] != resolved:
                        resolved = None  # conflicting producer evidence -- ambiguous.
                    direct[fq] = resolved
                elif evidence_kind == PRODUCER_CHAIN_EVIDENCE_KIND:
                    chain_methods.setdefault(fq, []).append(m)
                else:
                    continue
                self.files.setdefault(fq, file_id)
        leaves_by_fq = {}
        for fq, methods in chain_methods.items():
            leaves_by_fq[fq] = (
                self._leaves(fq, methods[0], fq_decl_to_file, owner_tables, ancestry)
                if len(methods) == 1 else [UNKNOWN_LEAF]
            )
        self.chains = resolve_producer_chains(direct, leaves_by_fq)

    @staticmethod
    def _leaves(fq, m, fq_decl_to_file, owner_tables, ancestry):
        owner = _ruby_caller_owner(fq)
        context = _as_nonempty_str(getattr(m, "owner_context", None))
        leaves = []
        for site in (getattr(m, "producer", None) or {}).get("value_sites") or ():
            if site.get("kind") == "new":
                leaves.append(type_leaf(_resolve_ruby_producer_type_fq(
                    owner=getattr(m, "owner", None), type_simple=str(site.get("type_simple") or ""),
                    fq_decl_to_file=fq_decl_to_file,
                )))
                continue
            method = _as_nonempty_str(site.get("method"))
            receiver = _as_nonempty_str(site.get("receiver"))
            verdict = None
            if method and receiver:
                cls = owner_tables.resolve_constant(receiver, owner, getattr(m, "lexical_nesting", None))
                verdict = ancestry.lookup(cls, method, "singleton") if cls else None
            elif method and owner and context in ("instance", "singleton"):
                verdict = ancestry.lookup(owner, method, context)
            ok = verdict is not None and verdict[0] == CallStatus.RESOLVED_INTERNAL.value and verdict[2]
            leaves.append(producer_leaf(verdict[2]) if ok else UNKNOWN_LEAF)
        return leaves or [UNKNOWN_LEAF]


def _ruby_caller_owner(fq: Any) -> Any:
    s = str(fq or "")
    if "#" in s:
        return s.split("#", 1)[0]
    if "." in s:
        return s.split(".", 1)[0]
    return None


def build_ruby_producers(*, analysis: RubyAnalysis, tables: Any) -> List[Dict[str, Any]]:
    """PVIZ-067 (PASS-19): canonical producer evidence for Ruby, normalized
    into the same language-neutral shape Python's `producers[]` already
    uses. The structural proof (every reachable return agrees on one
    `Constant.new(...)` type) is done in rubyextract's
    `ProducerExtractor`; PVIZ-207 (PASS-75) adds proven `producer_chain`
    entries (`chained_from`, `chain_depth`). This function only resolves the proven bare/
    qualified constant name to a concrete owned type, reusing the exact
    same `fq_decl_to_file` index `build_ruby_call_graph` already uses for
    constant-receiver call resolution (PVIZ-067 section 10: never a
    repository-global simple-name join).
    """
    fq_decl_to_file: Mapping[str, str] = getattr(tables, "fq_decl_to_file", {}) or {}
    out: List[Dict[str, Any]] = []
    # PVIZ-222 (PASS-93): repository-level producer guards.
    from analyzer.ruby.ruby_producer_guards import producer_guards

    owner_tables = _RubyOwnerTables(analysis)
    ancestry = RubyAncestry(analysis, owner_tables)
    guards = producer_guards(analysis, fq_decl_to_file, owner_tables, ancestry)

    for file_id, pf in analysis.files.items():
        for m in getattr(pf, "methods", None) or ():
            producer = guards.producer(m)
            if not producer:
                continue
            type_simple = str(producer.get("type_simple") or "")
            evidence_kind = str(producer.get("evidence_kind") or "")
            fq_name = getattr(m, "fq_name", None) or getattr(m, "name", None)
            if not type_simple or not fq_name or evidence_kind not in _PRODUCER_KIND_CONFIDENCE:
                continue

            owner = getattr(m, "owner", None)
            produced_file = _resolve_ruby_producer_type(
                owner=owner, type_simple=type_simple, fq_decl_to_file=fq_decl_to_file,
            )
            if not produced_file:
                continue

            out.append(
                {
                    "producer_file": file_id,
                    "producer_symbol": _symbol_id(file_id, str(fq_name)),
                    "produced_file": produced_file,
                    "produced_class": type_simple.rsplit("::", 1)[-1],
                    "evidence_kind": evidence_kind,
                    "confidence": _PRODUCER_KIND_CONFIDENCE[evidence_kind],
                }
            )

    # PVIZ-207 (PASS-75): proven producer chains (see _RubyProducerTable).
    table = _RubyProducerTable(analysis, fq_decl_to_file, owner_tables, ancestry)
    for fq in sorted(table.chains):
        hit = table.chains[fq]
        produced_fq, produced_file = hit.produced
        file_id = table.files[fq]
        out.append(
            {
                "producer_file": file_id,
                "producer_symbol": _symbol_id(file_id, fq),
                "produced_file": produced_file,
                "produced_class": produced_fq.rsplit("::", 1)[-1],
                "evidence_kind": PRODUCER_CHAIN_EVIDENCE_KIND,
                "confidence": PRODUCER_CHAIN_CONFIDENCE,
                "chained_from": [_symbol_id(table.files[k], k) for k in hit.chained_from],
                "chain_depth": hit.depth,
            }
        )

    out.sort(key=lambda e: (e["producer_file"], e["producer_symbol"], e["produced_file"], e["produced_class"]))
    return out
