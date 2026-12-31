# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/dead_code.py
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None
import ast
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Sequence, Set, Tuple, Optional, Iterable

# Runtime-layout compatibility:
# - production VM imports this package as top-level `analyzer` / `adapters`
# - source/reference layouts may import it beneath `saas_analyzer`
try:
    from .module_resolve import absolutize_module, drop_init_suffix
    from .ast_common import ModuleIndexCollector, collect_class_usages
except ImportError:
    from analyzer.module_resolve import absolutize_module, drop_init_suffix
    from analyzer.ast_common import ModuleIndexCollector, collect_class_usages

try:
    from adapters.canonical import to_posix, canon_file_id, canon_module_id
except ImportError:
    from saas_analyzer.adapters.canonical import to_posix, canon_file_id, canon_module_id

try:
    from .l2_method_usage import find_bound_method_usages
except ImportError:
    from analyzer.l2_method_usage import find_bound_method_usages

try:
    from .occurrence_comments import strip_comments_for_occurrences
except ImportError:
    from analyzer.occurrence_comments import strip_comments_for_occurrences

from analyzer_store.method_ownership import OwnershipIndex, build_ownership_index
from analyzer_store.kotlin_symbol_identity import signature_base
from analyzer_store.framework_facts import FrameworkLiveness

try:
    from .runtime_hook_policy import cross_language_runtime_hook_reason
except ImportError:
    from analyzer.runtime_hook_policy import cross_language_runtime_hook_reason
try:
    from .go.go_dead_code_identity import (
        SOURCE_FILES_KEY as _GO_SOURCE_FILES_KEY,
        go_exported_method_api_reason,
        go_file_is_test,
        go_method_uncertainty_reason,
        go_node_test_like,
        go_runtime_hook_reason,
        go_symbol_site,
        go_unresolved_call_names,
        prepare_go_dead_code_inputs,
    )
except ImportError:  # pragma: no cover
    from analyzer.go.go_dead_code_identity import (
        SOURCE_FILES_KEY as _GO_SOURCE_FILES_KEY,
        go_exported_method_api_reason,
        go_file_is_test,
        go_method_uncertainty_reason,
        go_node_test_like,
        go_runtime_hook_reason,
        go_symbol_site,
        go_unresolved_call_names,
        prepare_go_dead_code_inputs,
    )
try:
    from .kotlin.kotlin_dead_code_override import (
        kotlin_explicit_overrides,
        kotlin_override_polymorphic_reason,
    )
except ImportError:  # pragma: no cover
    from analyzer.kotlin.kotlin_dead_code_override import (
        kotlin_explicit_overrides,
        kotlin_override_polymorphic_reason,
    )
try:
    from .java.java_dead_code_override import (
        java_explicit_overrides,
        java_override_polymorphic_reason,
    )
except ImportError:  # pragma: no cover
    from analyzer.java.java_dead_code_override import (
        java_explicit_overrides,
        java_override_polymorphic_reason,
    )
try:
    from .kotlin.kotlin_dead_code_api import (
        PUBLIC_API_SUPPRESSION_CLASS,
        kotlin_property_api_reason,
    )
except ImportError:  # pragma: no cover
    from analyzer.kotlin.kotlin_dead_code_api import (
        PUBLIC_API_SUPPRESSION_CLASS,
        kotlin_property_api_reason,
    )

# ----------------------- dataclasses -----------------------

@dataclass
class SymbolUse:
    module: str
    name: str             # simple name; for methods this is "Cls.foo" (qualified, PVIZ-052)
    kind: str             # "func" | "class" | "var" | "import" | "method"
    lineno: int
    col: int
    confidence: float = 0.6       # heuristic confidence that this is genuinely unused
    reason: str = "no-observed-reference"  # short human-readable basis for the finding
    evidence_category: str = "NO_USE_EVIDENCE"  # see EvidenceCategory for the full contract
    owner_class: Optional[str] = None  # PVIZ-052: owning class name when kind == "method"
    # PVIZ-128/130 (PASS-44): for a multi-file node (Go package), the member
    # file the symbol is declared in and that file's test-likeness; None
    # when the node is its own source file.
    source_file: Optional[str] = None
    source_test_like: Optional[bool] = None


@dataclass
class SuppressedSymbol:
    """A declaration that was excluded from dead-code findings, with the
    machine-readable basis for that exclusion (PVIZ-006 safety contract:
    suppressions must never be silent)."""
    module: str
    name: str
    kind: str
    evidence_category: str
    reason: str
    owner_class: Optional[str] = None  # PVIZ-052: owning class name when kind == "method"
    # PVIZ-069: a stable, machine-readable evidence sub-category (finer
    # grain than evidence_category) set explicitly at every append site --
    # never inferred later by parsing `reason` text. Lets bundle-side
    # consumers (builders_code_quality.py) stratify suppression_samples
    # across materially distinct evidence classes instead of truncating a
    # single alphabetically/insertion-ordered list.
    suppression_class: str = "unclassified"


class EvidenceCategory:
    """The PVIZ-006 dead-code evidence contract.

    POSITIVE_USE_EVIDENCE: static evidence the symbol is used (export, edge
      reference, language-fact reference, resolved call-graph caller, >=2
      source occurrences).
    RUNTIME_HOOK_EVIDENCE: a framework/protocol/runtime may invoke the symbol
      even though no ordinary call edge exists (route/task/signal decorator,
      module __getattr__/__dir__, recognized Python dunder/protocol method).
    POLYMORPHIC_USE_EVIDENCE: the symbol participates in a statically
      observed override/implements relationship (inherit/extends/implements
      edge plus a same-named declaration on the other side of that edge).
    EXTERNAL_API_UNCERTAINTY: exported/public surface where repo-local
      absence of calls is not sufficient to claim deadness.
    NO_USE_EVIDENCE: no supported evidence of use was found. This MAY
      produce a candidate; absence of evidence is not itself proof of
      deadness, so candidates always carry confidence < 1.0.
    """
    POSITIVE_USE = "POSITIVE_USE_EVIDENCE"
    RUNTIME_HOOK = "RUNTIME_HOOK_EVIDENCE"
    POLYMORPHIC_USE = "POLYMORPHIC_USE_EVIDENCE"
    EXTERNAL_API_UNCERTAINTY = "EXTERNAL_API_UNCERTAINTY"
    NO_USE_EVIDENCE = "NO_USE_EVIDENCE"


@dataclass
class ModuleReport:
    module: str
    path: str
    # negative findings
    unused_functions: List[SymbolUse] = field(default_factory=list)
    unused_classes: List[SymbolUse] = field(default_factory=list)
    unused_vars: List[SymbolUse] = field(default_factory=list)        # top-level assigned constants only
    unused_imports: List[SymbolUse] = field(default_factory=list)
    unused_methods: List[SymbolUse] = field(default_factory=list)     # PVIZ-052: class-method candidates
    # REMEDIATION Phase 5 item 1: exported functions / classes that nothing in the repository imports, calls
    # or references. NOT dead-code candidates (an export may be used from outside the repository) and not
    # in any unused_* count: a list of their own, with EXTERNAL_API_UNCERTAINTY and a low confidence.
    unused_exports: List[SymbolUse] = field(default_factory=list)
    # module-level
    is_potentially_dead: bool = False         # nobody imports/references the module (subject to roots)
    # Phase 5 item 1: why. "zero_incoming" (no file imports it) or "unreachable_from_roots" (it is imported,
    # but only by files that no entry point or test reaches: a dead island).
    dead_basis: str = ""
    notes: List[str] = field(default_factory=list)
    framework_suppressed_count: int = 0       # declarations suppressed via test-framework-convention evidence
    call_graph_suppressed_count: int = 0      # suppressed via RESOLVED_INTERNAL call-graph caller evidence
    runtime_hook_suppressed_count: int = 0    # suppressed via route/task/signal/dunder runtime-hook evidence
    polymorphic_suppressed_count: int = 0     # suppressed via inherit/extends/implements override evidence
    suppressed_samples: List[SuppressedSymbol] = field(default_factory=list)  # bounded, see _MAX_SUPPRESSED_SAMPLES_PER_MODULE


@dataclass
class DeadCodeReport:
    modules: Dict[str, ModuleReport] = field(default_factory=dict)
    # quick summaries
    dead_modules: List[str] = field(default_factory=list)


# ----------------------- helpers -----------------------

def _println(*parts):
    """Unconditional diagnostics (no env gate)."""
    try:
        print(*parts)
    except Exception:
        pass


def _resolve_abs(path: str, scan_root: Optional[str | Path]) -> Path:
    """Resolve file path against scan_root (if given) to ensure stable reads."""
    p = Path(path)
    if p.is_absolute() or not scan_root:
        return p
    return Path(scan_root) / p


# ===========================================================================
# Language-neutral canonical dead-code pass
# ===========================================================================
#
# This pass intentionally sits ABOVE language parsers.  It consumes the stable
# NodeFacts/edge surface that every language contributes to:
#
#   node.functions / node.classes / node.globals / node.exports
#   dependency edges and edge-carried symbol evidence
#   node.language_facts reference/call/usage evidence
#   crosstalk candidate evidence
#
# Local references are not yet normalized into one universal NodeFacts field
# for every language.  Until that schema exists, source identifier occurrence
# counting is used only as a conservative final fallback.  A declaration is
# flagged from fallback evidence only when its simple identifier occurs exactly
# once in readable source (normally the declaration itself).  Comments are
# blanked before counting (PVIZ-131, analyzer/occurrence_comments.py), so a
# mention in a doc comment is not a use.  Canonical usage evidence always
# wins and suppresses a finding.
#
# The original Python-AST analyzer (analyze_dead_code_python_legacy, about 330 statements with its private
# helpers) was removed on 2026-11-13: nothing called it, and no test ran it.

_GENERIC_USAGE_KEY = re.compile(
    r"(^|_)(ref|refs|reference|references|call|calls|callee|callees|usage|usages|used|access|accesses|read|reads|invoke|invokes)(_|$)",
    re.I,
)


def _generic_as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _generic_node_path(mid: str, meta: Mapping[str, Any], scan_root: Optional[str | Path]) -> Path:
    raw = str(meta.get("path") or meta.get("file") or mid or "")
    p = Path(raw)
    if not p.is_absolute() and scan_root:
        p = Path(scan_root) / p
    try:
        return p.resolve()
    except Exception:
        return p


def _generic_normal_id(value: Any) -> str:
    return str(value or "").replace("\\", "/").strip().strip("./")


def _generic_normalize_requested_ids(
    values: Optional[Iterable[str]],
    nodes: Mapping[str, Any],
) -> Set[str]:
    if not values:
        return set()
    aliases: Dict[str, str] = {}
    for mid, meta0 in nodes.items():
        meta = _generic_as_mapping(meta0)
        choices = {
            str(mid),
            _generic_normal_id(mid),
            str(meta.get("file") or ""),
            _generic_normal_id(meta.get("file") or ""),
            str(meta.get("path") or ""),
            _generic_normal_id(meta.get("path") or ""),
        }
        for c in choices:
            if c:
                aliases[c] = str(mid)
    out: Set[str] = set()
    for value in values:
        s = str(value)
        hit = aliases.get(s) or aliases.get(_generic_normal_id(s))
        if hit:
            out.add(hit)
    return out


def _generic_edge_endpoints(edge: Any) -> Tuple[str, str]:
    if isinstance(edge, Mapping):
        return (
            str(edge.get("src") or edge.get("source") or edge.get("from") or ""),
            str(edge.get("dst") or edge.get("target") or edge.get("to") or ""),
        )
    if isinstance(edge, (tuple, list)) and len(edge) >= 2:
        return str(edge[0]), str(edge[1])
    return "", ""


def _generic_scalar_strings(value: Any) -> Iterable[str]:
    if value is None:
        return
    if isinstance(value, str):
        s = value.strip()
        if s:
            yield s
        return
    if isinstance(value, Mapping):
        for v in value.values():
            yield from _generic_scalar_strings(v)
        return
    if isinstance(value, (list, tuple, set)):
        for v in value:
            yield from _generic_scalar_strings(v)


def _generic_symbolish_tokens(value: Any) -> Set[str]:
    out: Set[str] = set()
    for raw in _generic_scalar_strings(value):
        out.add(raw)
        for sep in ("::", ".", "#", "->"):
            if sep in raw:
                leaf = raw.rsplit(sep, 1)[-1].strip()
                if leaf:
                    out.add(leaf)
        out.update(re.findall(r"[A-Za-z_$][A-Za-z0-9_$]*", raw))
    return out


def _generic_usage_tokens_from_language_facts(value: Any, *, active: bool = False) -> Set[str]:
    """Harvest only fields whose keys describe reference/consumption evidence."""
    out: Set[str] = set()
    if isinstance(value, Mapping):
        for key, child in value.items():
            next_active = active or bool(_GENERIC_USAGE_KEY.search(str(key)))
            if next_active:
                out |= _generic_symbolish_tokens(child)
            out |= _generic_usage_tokens_from_language_facts(child, active=next_active)
    elif isinstance(value, (list, tuple)):
        for child in value:
            out |= _generic_usage_tokens_from_language_facts(child, active=active)
    elif active:
        out |= _generic_symbolish_tokens(value)
    return out


def _generic_edge_symbols(edge: Mapping[str, Any]) -> Set[str]:
    """Extract provider-symbol evidence carried by a dependency edge.

    Evidence key names are not standardized across edge kinds - e.g. a
    ``construct`` edge (analyzer/l2_method_usage.py's class-usage pass,
    wired into the graph as construct edges) carries its target class name
    under ``evidence.class_used``, not under a generic ``symbol``/``name``
    key. Restricting this to a fixed key allowlist silently dropped that
    already-computed evidence and caused real used classes to be
    misclassified as dead (observed on construct edges in validation: 799
    ``class_used`` evidence edges, none credited under the old key list).
    Harvesting every string value in the evidence/meta mapping is
    deliberately permissive: a missed suppression (false "dead" finding) is
    worse here than an occasional unrelated token happening to match a
    different declaration's name.

    PVIZ-215 (PASS-79): identity-bearing keys (``_IDENTITY_EVIDENCE_KEYS``)
    are credited exactly by ``_edge_identity_evidence`` instead, and
    consumer-local spellings (``_CONSUMER_LOCAL_EVIDENCE_KEYS``) name the
    consumer's own bindings, so neither is harvested here. PVIZ-229
    (PASS-89): an edge carrying a resolved ``declared_class`` credits that
    declaration only; its spellings (``_SPELLING_EVIDENCE_KEYS``) are not
    harvested, so a consumer class name never credits a same-named
    declaration in the provider.
    """
    out: Set[str] = set()
    for reason in edge.get("reasons") or ():
        if isinstance(reason, Mapping) and reason.get("symbols"):
            out |= _generic_symbolish_tokens(reason.get("symbols"))
    for container_name in ("evidence", "meta"):
        container = edge.get(container_name)
        if isinstance(container, Mapping):
            resolved = "declared_class" in container
            out |= _generic_symbolish_tokens({
                k: v for k, v in container.items()
                if k not in _IDENTITY_EVIDENCE_KEYS and k not in _CONSUMER_LOCAL_EVIDENCE_KEYS
                and k != _PYTHON_IMPORT_BINDINGS_KEY
                and not (resolved and k in _SPELLING_EVIDENCE_KEYS)
            })
    return out


# PVIZ-215 / PVIZ-225 (PASS-79): edge evidence whose values are exact
# declaration identities of the destination file (Rust `implemented_traits`
# from PVIZ-187, `referenced_types` on rust:type_ref / rust:dep:internal;
# PVIZ-229: Python inherit/construct `declared_class`).
# They credit only the declaration with that identity -- never a leaf or the
# path tokens of an `@<file>` disambiguation suffix.
_IDENTITY_EVIDENCE_KEYS = ("implemented_traits", "referenced_types", "declared_class")
# PVIZ-229 (PASS-89): spellings an edge also carries next to a resolved
# `declared_class` (Python inherit/construct edges): the consumer's own
# class name (`class`) and the written base / usage (`base`, `class_used`).
# With the resolved identity present they are never provider credit.
_SPELLING_EVIDENCE_KEYS = ("class", "base", "class_used")
# Consumer-local spellings of an imported binding (construct edges'
# `local_names` for `from m import X as _X; _X()`): unused-import input,
# never provider credit.
_CONSUMER_LOCAL_EVIDENCE_KEYS = ("local_names",)
# PVIZ-228 (PASS-89): binding-level Python import facts on import edges
# (analyzer_store/edge_pass._attach_python_import_bindings). The consumer's
# canonical unused_import input; never provider credit.
_PYTHON_IMPORT_BINDINGS_KEY = "python_import_bindings"
_IDENTIFIER = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")


def _edge_identity_evidence(edge: Mapping[str, Any]) -> Set[str]:
    """Exact destination-declaration identities carried by `edge`. An
    `@<file>` suffix (cross-file module-key collision) is dropped: the
    edge's dst already pins the declaring file."""
    out: Set[str] = set()
    container = edge.get("evidence")
    if not isinstance(container, Mapping):
        return out
    for key in _IDENTITY_EVIDENCE_KEYS:
        for raw in _generic_scalar_strings(container.get(key)):
            ident = raw.split("@", 1)[0].strip()
            if ident:
                out.add(ident)
    return out


def _explicit_import_bindings(edge: Mapping[str, Any]) -> Set[str]:
    """PVIZ-215 (PASS-79): the consumer-local names `edge` proves the
    consumer imported -- `reasons[].symbols` (TS/JS import edges record the
    local bindings there) plus construct edges' `evidence.local_names`.
    Only these may become unused_import candidates; edge evidence in
    general (declared class names, inherit bases/classes, import tokens,
    specifiers) is provider-side evidence, not an import binding."""
    out: Set[str] = set()
    for reason in edge.get("reasons") or ():
        if isinstance(reason, Mapping):
            out.update(s for s in _generic_scalar_strings(reason.get("symbols")) if _IDENTIFIER.match(s))
    container = edge.get("evidence")
    if isinstance(container, Mapping):
        for key in _CONSUMER_LOCAL_EVIDENCE_KEYS:
            out.update(s for s in _generic_scalar_strings(container.get(key)) if _IDENTIFIER.match(s))
    return out


def _python_import_binding_facts(edge: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    """PVIZ-228 (PASS-89): the binding records an import edge carries under
    `evidence.python_import_bindings` (see PythonBaseResolver
    .import_binding_facts for the status vocabulary)."""
    container = edge.get("evidence")
    records = container.get(_PYTHON_IMPORT_BINDINGS_KEY) if isinstance(container, Mapping) else None
    if not isinstance(records, (list, tuple)):
        return []
    return [r for r in records if isinstance(r, Mapping) and _IDENTIFIER.match(str(r.get("local") or ""))]


def _qualified_declared_types(meta: Mapping[str, Any]) -> Dict[str, Set[str]]:
    """PVIZ-215 (PASS-79): leaf -> module-qualified declared type identities
    of one node (`declared_types_fq`, top-level or under
    `language_facts.<lang>`). Unqualified entries (parser output without a
    module path) are left out, so such nodes keep leaf credit."""
    raw: List[str] = list(_generic_scalar_strings(meta.get("declared_types_fq")))
    facts = meta.get("language_facts")
    if not raw and isinstance(facts, Mapping):
        for lang_facts in facts.values():
            if isinstance(lang_facts, Mapping):
                raw.extend(_generic_scalar_strings(lang_facts.get("declared_types_fq")))
    out: Dict[str, Set[str]] = {}
    for fq in raw:
        if "::" not in fq:
            continue
        out.setdefault(_generic_decl_leaf(fq), set()).add(fq)
    return out


def _exact_function_symbols(meta: Mapping[str, Any]) -> Dict[str, Set[str]]:
    """PASS-26: `functions` entry -> exact qualified call-graph symbol names,
    from any `language_facts.<lang>.function_symbols` mapping a language
    adapter publishes (currently Kotlin only). Empty for every other
    language, which keeps the generic leaf-name call-graph match."""
    out: Dict[str, Set[str]] = {}
    facts = meta.get("language_facts") if isinstance(meta, Mapping) else None
    if not isinstance(facts, Mapping):
        return out
    for lang_facts in facts.values():
        mapping = lang_facts.get("function_symbols") if isinstance(lang_facts, Mapping) else None
        if not isinstance(mapping, Mapping):
            continue
        for name, symbols in mapping.items():
            if isinstance(symbols, (list, tuple, set)):
                out.setdefault(str(name), set()).update(str(x) for x in symbols if str(x).strip())
    return out


def _build_exact_resolved_callsite_index(
    call_graph_artifacts: Optional[Mapping[str, Any]],
    nodes: Mapping[str, Any],
) -> Dict[str, Dict[str, Dict[str, int]]]:
    """PVIZ-095 (PASS-50): caller node -> callee leaf name -> {qualified
    callee symbol: number of RESOLVED_INTERNAL call sites}, for the
    languages that publish exact declaration symbols (Kotlin). Lets the
    source-occurrence fallback discount call sites the call graph already
    bound to a DIFFERENT exact declaration of the same leaf (a member
    `C.m` call is not an occurrence of extension `fun C.m()`)."""
    out: Dict[str, Dict[str, Dict[str, int]]] = {}
    if not isinstance(call_graph_artifacts, Mapping):
        return out
    for artifact in call_graph_artifacts.values():
        calls = artifact.get("calls") if isinstance(artifact, Mapping) else None
        if not isinstance(calls, list):
            continue
        for call in calls:
            if not isinstance(call, Mapping) or str(call.get("language") or "") != "kotlin":
                continue
            if str(call.get("status") or "") != "RESOLVED_INTERNAL":
                continue
            caller_file = str(call.get("caller_file") or "")
            leaf = str(call.get("callee_name") or "")
            callee_file = str(call.get("callee_file") or "")
            callee_symbol = str(call.get("callee_symbol") or "")
            if caller_file not in nodes or not leaf or not callee_symbol:
                continue
            qualified = _call_graph_qualified_symbol(call, callee_file, callee_symbol)
            per_leaf = out.setdefault(caller_file, {}).setdefault(leaf, {})
            per_leaf[qualified] = per_leaf.get(qualified, 0) + 1
    return out


# PVIZ-212/221: numbered synthetic scopes whose ids contain '#'.
_NUMBERED_SCOPE_TOKENS = ("<anonymous#", "<object#", "<class#")


def _build_possible_callee_index(
    call_graph_artifacts: Optional[Mapping[str, Any]],
    nodes: Mapping[str, Any],
) -> Dict[str, Set[str]]:
    """PASS-50 (PVIZ-101/PVIZ-147): callee node -> qualified symbols named
    in `possible_callee_symbols` of an UNRESOLVED/AMBIGUOUS call site. Not
    an edge: only keeps such a declaration from being reported as never
    called while the resolver cannot prove which candidate is bound."""
    out: Dict[str, Set[str]] = {}
    if not isinstance(call_graph_artifacts, Mapping):
        return out
    for artifact in call_graph_artifacts.values():
        calls = artifact.get("calls") if isinstance(artifact, Mapping) else None
        if not isinstance(calls, list):
            continue
        for call in calls:
            if not isinstance(call, Mapping) or str(call.get("status") or "") == "RESOLVED_INTERNAL":
                continue
            ruby = str(call.get("language") or "") == "ruby"
            # 2026-12-03 (review): a call site's CANDIDATE (analyzer_store/candidate_edges.py) is not read here. From
            # 2026-12-02 it was, which removed the method from the list outright (filed as a "possible callee" with a
            # reason that did not apply) and made the graded path below unreachable. A candidate may be wrong, so the
            # method stays listed with its confidence lowered by `graded_confidence(candidate_callers=..)` and the
            # call sites named in the reason.
            for sym in call.get("possible_callee_symbols") or ():
                callee_file, sep, qualified = str(sym or "").rpartition("#")
                if sep and callee_file not in nodes and (any(t in str(sym) for t in _NUMBERED_SCOPE_TOKENS) or ruby):
                    # PVIZ-212 (PASS-74): `<file>#p.C.f.<anonymous#1>.m`;
                    # PVIZ-221 (PASS-83): TS `<file>#<object#1>.m.helper`;
                    # PVIZ-208 (PASS-76): Ruby `<file>#Owner#m` (the same
                    # `Owner#m` spelling as _call_graph_qualified_symbol).
                    callee_file, sep, qualified = str(sym).partition("#")
                if sep and callee_file in nodes and qualified.strip():
                    out.setdefault(callee_file, set()).add(qualified.strip())
    return out


_FUN_KEYWORD = re.compile(r"(?<![A-Za-z0-9_$])fun\s")
_fun_keyword_cache: List[Any] = [None, False]


def _has_fun_keyword(source_text: str) -> bool:
    """Whether `source_text` contains `fun` followed by whitespace with no identifier
    character before it, which every match of _exact_symbol_source_count's declaration
    pattern starts with. Cached for the last text object (the caller asks once per
    symbol of the same node text, fork patch 0003)."""
    if _fun_keyword_cache[0] is not source_text:
        _fun_keyword_cache[0] = source_text
        _fun_keyword_cache[1] = _FUN_KEYWORD.search(source_text) is not None
    return _fun_keyword_cache[1]


def _exact_symbol_source_count(
    source_text: str, name: str, raw_count: int, exact: Set[str],
    resolved_here: Mapping[str, Mapping[str, int]],
) -> int:
    """PVIZ-095 (PASS-50): the leaf-identifier occurrence count of an
    exact-identity function `name` (e.g. extension `Svc.b`) minus the
    occurrences that provably belong to OTHER declarations: every further
    same-leaf `fun` declaration in the file (member `fun b()`, overloads)
    and every call site the call graph resolved to a different exact
    symbol. Unresolved/ambiguous call sites, references and anything else
    still count (conservative)."""
    leaf = _generic_decl_leaf(name)
    if not leaf:
        return raw_count
    other_decls = 0
    if _has_fun_keyword(source_text):   # else decl_rx cannot match (fork patch 0003)
        decl_rx = re.compile(
            r"(?<![A-Za-z0-9_$])fun\s+(?:<[^>]*>\s*)?(?:[\w.?<>, ]+\.)?"
            + re.escape(leaf) + r"\s*[(<]"
        )
        other_decls = max(0, len(decl_rx.findall(source_text)) - 1)
    elsewhere = sum(
        n for sym, n in (resolved_here.get(leaf) or {}).items() if sym not in exact
    )
    return max(0, raw_count - other_decls - elsewhere)


def _generic_decl_leaf(name: str) -> str:
    s = str(name or "").strip()
    if not s:
        return s
    s = re.sub(r"::<(?:init|enum|record)>$", "", s)
    if s.endswith(")") and "(" in s:
        # PVIZ-191 (PASS-74): drop a trailing overload signature first --
        # Java `p.C.m(java.util.List)` carries dotted parameter types.
        s = s.split("(", 1)[0]
    for sep in ("::", ".", "#", "->"):
        if sep in s:
            s = s.rsplit(sep, 1)[-1]
    return s.split("(", 1)[0].strip()


_IDENTIFIER_RUN = re.compile(r"[A-Za-z0-9_$]+")


def _identifier_occurrences(text: str, symbols: Iterable[str]) -> Dict[str, int]:
    """Per symbol, the occurrences of its declaration leaf as a whole identifier in
    `text`: matches of (?<![A-Za-z0-9_$])leaf(?![A-Za-z0-9_$]). For an identifier
    leaf (^[A-Za-z_$][A-Za-z0-9_$]*$) such a match is exactly a maximal run of
    [A-Za-z0-9_$] equal to leaf, so the text is tokenized once and every leaf is
    looked up, instead of one regex scan of the whole text per symbol (fork patch
    0003: on Go package texts the per-symbol scans dominated the export)."""
    counts: Dict[str, int] = {}
    runs: Optional[Counter] = None
    for original in symbols:
        leaf = _generic_decl_leaf(original)
        if not leaf or not re.match(r"^[A-Za-z_$][A-Za-z0-9_$]*$", leaf):
            counts[original] = 0
            continue
        if runs is None:
            runs = Counter(_IDENTIFIER_RUN.findall(text))
        counts[original] = runs.get(leaf, 0)
    return counts


def _generic_source_counts(path: Path, symbols: Iterable[str]) -> Tuple[Optional[str], Dict[str, int]]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception as _exc:
        swallowed("analyzer/dead_code:_generic_source_counts", _exc)
        return None, {}
    # PVIZ-131: identifiers inside comments are not occurrences. Line breaks
    # survive, so every line-based consumer of the returned text still lines
    # up with the file.
    text = strip_comments_for_occurrences(path, text)
    return text, _identifier_occurrences(text, symbols)


def _node_source_counts(
    path: Path,
    meta: Mapping[str, Any],
    scan_root: Optional[str | Path],
    symbols: Iterable[str],
) -> Tuple[Optional[str], Dict[str, int]]:
    """`_generic_source_counts` over the node's own file, or - for a
    multi-file node whose language adapter supplied its member files
    (PVIZ-102: Go packages) - over all of them. Any unreadable member makes
    the whole node unreadable, so a partial count can never produce a
    finding."""
    members = meta.get(_GO_SOURCE_FILES_KEY)
    if not members:
        return _generic_source_counts(path, symbols)
    texts: List[str] = []
    for member in members:
        member_text, _ = _generic_source_counts(_generic_node_path(str(member), {}, scan_root), ())
        if member_text is None:
            return None, {}
        texts.append(member_text)
    text = "\n".join(texts)
    return text, _identifier_occurrences(text, symbols)


def _generic_detail_line(meta: Mapping[str, Any], bucket: str, name: str) -> Tuple[int, int]:
    details = meta.get(bucket + "_detailed") or ()
    leaf = _generic_decl_leaf(name)
    for item in details:
        if not isinstance(item, Mapping):
            continue
        candidate = str(item.get("name") or item.get("fq_name") or "")
        if candidate == name or _generic_decl_leaf(candidate) == leaf:
            try:
                line = int(item.get("lineno") or item.get("line") or 0)
            except Exception as _exc:
                swallowed("analyzer/dead_code:_generic_detail_line", _exc)
                line = 0
            try:
                col = int(item.get("col") or item.get("column") or 0)
            except Exception as _exc:
                swallowed("analyzer/dead_code:_generic_detail_line", _exc)
                col = 0
            return line, col
    return 0, 0


_XUNIT_HOOK_NAMES = {
    "setup", "teardown", "setup_class", "teardown_class",
    "setup_method", "teardown_method", "setupclass", "teardownclass",
    "setupmethod", "teardownmethod", "setupmodule", "teardownmodule",
}

_MAX_SUPPRESSED_SAMPLES_PER_MODULE = 5


def stratified_sample(
    items: Sequence[Any],
    limit: int,
    *,
    strata: Sequence[Callable[[Any], Any]],
    order_key: Callable[[Any], Any],
) -> List[Any]:
    """PVIZ-058 (PASS-47): deterministic, bounded, stratified selection.

    `strata` are key functions in priority order (values must be sortable).
    Coverage first: for each stratum, in order, every distinct value gets
    one representative (its first item in fill order) unless an already
    chosen item has that value. Then the remaining budget follows the fill
    order: a round-robin over the first stratum's values, each of which is
    itself a round-robin over the next stratum's values, down to items
    sorted by `order_key`. The result is returned in fill order, so it
    depends only on the item set, never on input order.
    """
    if limit <= 0 or not items:
        return []

    def interleave(group: Sequence[Any], level: int) -> List[Any]:
        if level == len(strata):
            return sorted(group, key=order_key)
        buckets: Dict[Any, List[Any]] = {}
        for it in group:
            buckets.setdefault(strata[level](it), []).append(it)
        subs = [interleave(buckets[k], level + 1) for k in sorted(buckets)]
        merged: List[Any] = []
        for rnd in range(max(len(x) for x in subs)):
            for sub in subs:
                if rnd < len(sub):
                    merged.append(sub[rnd])
        return merged

    fill = interleave(list(items), 0)
    chosen: List[int] = []
    taken: Set[int] = set()
    for key_fn in strata:
        covered = {key_fn(fill[i]) for i in chosen}
        for pos, it in enumerate(fill):
            if len(chosen) >= limit:
                break
            value = key_fn(it)
            if value not in covered and pos not in taken:
                chosen.append(pos)
                taken.add(pos)
                covered.add(value)
    for pos in range(len(fill)):
        if len(chosen) >= limit:
            break
        if pos not in taken:
            chosen.append(pos)
            taken.add(pos)
    return [fill[pos] for pos in sorted(chosen)]


def stratify_suppressed_samples(samples: Sequence["SuppressedSymbol"], limit: int) -> List["SuppressedSymbol"]:
    """Per-module bounded suppression sample: every observed declaration
    kind first (func/class/method/var/...), then every evidence class."""
    return stratified_sample(
        samples, limit,
        strata=(lambda s: s.kind or "", lambda s: s.suppression_class or ""),
        order_key=lambda s: (s.name or "", s.owner_class or "", s.reason or "", s.evidence_category or ""),
    )

# Python special ("dunder") methods that the interpreter/runtime may invoke
# implicitly via protocol dispatch (attribute access, iteration, context
# management, operator overloading, ...) rather than an ordinary Call node.
# Matched by exact name only (syntactic identity) - never fuzzy/substring -
# so this can never misfire on an unrelated identifier in any language.
_PY_DUNDER_PROTOCOL_METHODS = {
    "__init__", "__new__", "__del__", "__repr__", "__str__", "__bytes__",
    "__format__", "__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__",
    "__hash__", "__bool__", "__call__", "__len__", "__getitem__",
    "__setitem__", "__delitem__", "__iter__", "__next__", "__reversed__",
    "__contains__", "__enter__", "__exit__", "__aenter__", "__aexit__",
    "__aiter__", "__anext__", "__add__", "__sub__", "__mul__",
    "__getattr__", "__getattribute__", "__setattr__", "__delattr__",
    "__dir__", "__get__", "__set__", "__delete__", "__copy__",
    "__deepcopy__", "__reduce__", "__getstate__", "__setstate__",
    # PVIZ-052: dataclass protocol hook, invoked implicitly by the
    # dataclass-generated __init__ immediately after field assignment -
    # never via a statically observed Call. Same exact-name-only risk
    # profile as every other entry in this set.
    "__post_init__",
}

# Of the dunder set above, these are also legitimate MODULE-level protocol
# hooks (PEP 562): a module may define its own __getattr__/__dir__ to
# implement lazy attributes, and the interpreter calls them implicitly on
# attribute lookup/`dir()` - never via a statically observed Call node.
_PY_MODULE_DUNDER_HOOKS = {"__getattr__", "__dir__", "__all__"}

# Decorator leaf-name patterns (the final dotted/attribute segment of the
# decorator expression, e.g. "app.route" -> "route") that indicate a
# function is registered as a web-route handler, background task, or
# signal receiver by some framework's own registration machinery rather
# than called directly. Matched against the decorator's recorded `name`
# (see analyzer/ast_common.py:DecoratorInfo / extract_decorators), which is
# a structural ast.unparse of the decorator expression - no framework
# string literals are hand-matched against source text.
_ROUTE_DECORATOR_LEAVES = {
    "route", "get", "post", "put", "delete", "patch", "websocket",
    "api_route", "head", "options",
}
_TASK_DECORATOR_LEAVES = {"task", "shared_task", "periodic_task"}
_SIGNAL_DECORATOR_LEAVES = {"receiver"}
_PROPERTY_DECORATOR_LEAVES = {"property", "cached_property"}
# PVIZ-052: property setter/deleter methods (`@x.setter` / `@x.deleter`) are
# invoked via attribute assignment/`del`, never a statically observed Call -
# same risk profile as the plain @property getter above.
_PROPERTY_SETTER_DELETER_LEAVES = {"setter", "deleter"}
# PVIZ-052: an abstract method/property declares an interface meant to be
# satisfied by a subclass override, not called on the abstract class itself.
_ABSTRACT_DECORATOR_LEAVES = {"abstractmethod", "abstractproperty"}


def _decorator_leaf(dec_name: str) -> str:
    s = str(dec_name or "").strip()
    return s.rsplit(".", 1)[-1] if "." in s else s


def _decorator_names_for(bucket: str, name: str, meta: Mapping[str, Any]) -> List[str]:
    """Structural decorator names recorded for a given declaration, via the
    same functions_detailed/classes_detailed join _test_framework_convention_reason
    already uses. Python-only today: functions_detailed/classes_detailed are
    only populated by the Python parser (analyzer_store/nodefacts.py v1.7).
    """
    leaf = _generic_decl_leaf(name)
    details = meta.get(bucket + "_detailed") or ()
    out: List[str] = []
    for item in details:
        if not isinstance(item, Mapping):
            continue
        candidate = str(item.get("name") or item.get("fq_name") or "")
        if candidate != name and _generic_decl_leaf(candidate) != leaf:
            continue
        for dec in item.get("decorators") or ():
            dec_name = str(dec.get("name") or "") if isinstance(dec, Mapping) else str(dec)
            if dec_name:
                out.append(dec_name)
    return out


def _runtime_hook_reason(
    *,
    kind: str,
    bucket: str,
    name: str,
    meta: Mapping[str, Any],
    decorator_names: Optional[List[str]] = None,
) -> Optional[str]:
    """Return a RUNTIME_HOOK_EVIDENCE suppression reason, else None.

    Deliberately narrow: only decorator-name evidence already captured by
    the parser (functions_detailed[].decorators, or classes_detailed[].
    methods[].decorators via `decorator_names` - PVIZ-052) and the fixed
    module-level dunder set are consulted. This does not attempt to detect
    Flask/FastAPI/Celery/Django by framework identity (no import-resolution
    of "is this decorator actually flask.Flask.route") - it is a
    conservative structural match on the decorator's own leaf name, same
    risk profile as the existing pytest-fixture suppression this mirrors.

    `kind == "method"` (PVIZ-052): a class-method candidate. `decorator_names`
    must be passed explicitly in this case (the method's own decorators,
    already harvested off classes_detailed[].methods[].decorators by the
    caller) since `_decorator_names_for` only knows how to join against
    functions_detailed/classes_detailed top-level decorator lists.
    """
    leaf = _generic_decl_leaf(name)

    go_reason = go_runtime_hook_reason(kind=kind, bucket=bucket, name=name, meta=meta)
    if go_reason:
        return go_reason

    if kind == "func" and bucket == "functions" and leaf in _PY_MODULE_DUNDER_HOOKS:
        return "module-level dunder protocol hook (PEP 562 __getattr__/__dir__, invoked implicitly by attribute lookup/dir(), not called statically)"

    if kind in ("func", "method") and leaf in _PY_DUNDER_PROTOCOL_METHODS:
        return "recognized Python dunder/protocol method (may be invoked implicitly by the runtime via attribute/operator/iteration protocol, not a statically observed Call)"

    if kind not in ("func", "method"):
        return None

    dec_names = decorator_names if decorator_names is not None else _decorator_names_for(bucket, name, meta)

    for dec_name in dec_names:
        dl = _decorator_leaf(dec_name).lower()
        full = str(dec_name).lower()
        if "." in full and dl in _ROUTE_DECORATOR_LEAVES:
            return f"web-route registration decorator (@{dec_name}) - handler is invoked by the framework's router, not by a statically observed call"
        if dl in _TASK_DECORATOR_LEAVES:
            return f"background-task registration decorator (@{dec_name}) - invoked by the task worker/scheduler, not by a statically observed call"
        if dl in _SIGNAL_DECORATOR_LEAVES:
            return f"signal-receiver registration decorator (@{dec_name}) - invoked when the connected signal fires, not by a statically observed call"
        if dl in _PROPERTY_DECORATOR_LEAVES:
            return f"property/descriptor decorator (@{dec_name}) - invoked via attribute access, not by a statically observed Call"
        if kind == "method" and dl in _PROPERTY_SETTER_DELETER_LEAVES:
            return f"property setter/deleter decorator (@{dec_name}) - invoked via attribute assignment/del, not by a statically observed Call"
        if kind == "method" and dl in _ABSTRACT_DECORATOR_LEAVES:
            return f"abstract method/property decorator (@{dec_name}) - declares an interface meant to be satisfied by a subclass override, not called on the abstract class itself"

    return None


def _inheritance_edge_kind(edge: Mapping[str, Any]) -> bool:
    """True if this edge is a statically-observed inherit/extends/implements
    relationship between two files, under any of the per-language edge-kind
    spellings currently emitted (analyzer_store/edge_pass.py for Python;
    analyzer/java, analyzer/kotlin, analyzer/ts build_artifacts for those
    languages; analyzer/ruby/ruby_build_artifacts.py reason strings for
    Ruby). Matched on substrings of the edge's own kind/reason field, never
    on file name/path heuristics.
    """
    kind = str(edge.get("kind") or "").lower()
    reason = str(edge.get("reason") or "").lower()
    for token in ("inherit", "extend", "implement", "superclass"):
        if token in kind or token in reason:
            return True
    return False


def _build_polymorphic_peer_names(
    nodes: Mapping[str, Mapping[str, Any]],
    edges_raw: Iterable[Any],
) -> Dict[str, Set[str]]:
    """For every module that participates in an inherit/extends/implements
    edge, union in the function+class name sets of every file on the other
    end of that edge. A candidate declaration whose leaf name appears in its
    own module's peer-name set has POLYMORPHIC_USE_EVIDENCE: a file-level
    (not method-owner-level) but still ownership-gated signal that the
    declaration may be an override or interface implementation, since class
    method-ownership is not a canonical cross-language fact yet (PVIZ-006
    PASS-10 scoping; see DEAD_CODE_CONTRACT.md).
    """
    names_by_mid: Dict[str, Set[str]] = {}
    for mid, meta in nodes.items():
        leaf_names = {
            _generic_decl_leaf(str(x))
            for x in list(meta.get("functions") or ()) + list(meta.get("classes") or ())
            if str(x).strip()
        }
        # PVIZ-052: also union in method names declared by this file's classes,
        # so a base-class method overridden in a subclass file (or vice versa)
        # is protected by the same file-granularity inherit/extends/implements
        # policy already applied to functions/classes (see PVIZ-051 for the
        # still-open per-class/per-method-ownership refinement of this).
        for cls_item in meta.get("classes_detailed") or ():
            if not isinstance(cls_item, Mapping):
                continue
            for m in cls_item.get("methods") or ():
                if isinstance(m, Mapping):
                    mname = str(m.get("name") or "").strip()
                    if mname:
                        leaf_names.add(_generic_decl_leaf(mname))
        names_by_mid[mid] = leaf_names

    peers: Dict[str, Set[str]] = {}
    for raw in edges_raw:
        if isinstance(raw, Mapping):
            edge = raw
        elif isinstance(raw, (list, tuple)) and len(raw) >= 2:
            edge = {"src": raw[0], "dst": raw[1]}
        else:
            continue
        if not _inheritance_edge_kind(edge):
            continue
        src, dst = _generic_edge_endpoints(edge)
        if not src or not dst or src == dst:
            continue
        if src in names_by_mid:
            peers.setdefault(dst, set()).update(names_by_mid[src])
        if dst in names_by_mid:
            peers.setdefault(src, set()).update(names_by_mid[dst])
    return peers


def _looks_like_test_file(raw: str) -> bool:
    """Conservative path/filename signal that a file is test-only.

    Mirrors the heuristic used by the bundle's own test-adjacency and
    entry-point builders (see i_o/export_llm_json/summary.py::node_is_test).
    Duplicated narrowly here (path substring only) rather than imported,
    since analyzer/ must not depend on i_o/ and the two heuristics only need
    to agree approximately, not share an implementation.
    """
    s = (raw or "").replace("\\", "/").lower()
    if not s:
        return False
    base = s.rsplit("/", 1)[-1]
    return (
        "/test/" in f"/{s}" or "/tests/" in f"/{s}" or "/spec/" in f"/{s}"
        or "/src/test/" in f"/{s}" or "/src/androidtest/" in f"/{s}"
        or base.startswith("test_") or base.endswith("_test.py")
        or base.endswith(".test.ts") or base.endswith(".test.js")
        or base.endswith(".test.tsx") or base.endswith(".test.jsx")
        or base.endswith(".spec.ts") or base.endswith(".spec.js")
        or base.endswith("_spec.rb") or base.endswith("spec.rb")
        or base.endswith("test.kt") or base.endswith("tests.kt")
    )


def _go_file_test_like(raw: str) -> bool:
    """Test-likeness of one Go member file: the generic path heuristic or
    the Go `_test.go` file-name rule (PVIZ-130)."""
    return _looks_like_test_file(raw) or go_file_is_test(raw)


def _test_framework_convention_reason(
    *,
    kind: str,
    leaf: str,
    bucket: str,
    name: str,
    meta: Mapping[str, Any],
    decorator_names: Optional[List[str]] = None,
) -> Optional[str]:
    """Return a suppression reason when a declaration matches a well-known
    test-framework collection/injection convention (pytest, unittest, xunit
    style), else None.

    These declarations are reached by the test runner's own collection
    machinery (name pattern matching, decorator-driven fixture injection),
    not by any statically observed call or import - exactly the class of
    "framework callback" the dead-code analysis would otherwise
    systematically misclassify as unused on every test suite.

    `decorator_names` (PVIZ-052): for `kind == "method"`, the method's own
    decorators, pre-harvested off classes_detailed[].methods[].decorators by
    the caller (the `bucket + "_detailed"` join below only matches top-level
    functions_detailed/classes_detailed, not nested method decorators).
    """
    low = leaf.lower()
    if kind in ("func", "method"):
        if low.startswith("test") and (len(low) == 4 or not low[4].isalnum()):
            return "pytest/unittest test-function naming convention (collected by test runner, not called statically)"
        if low in _XUNIT_HOOK_NAMES:
            return "xunit-style setup/teardown hook (invoked by test runner lifecycle, not called statically)"
        if decorator_names is not None:
            for dec_name in decorator_names:
                if "fixture" in str(dec_name).lower():
                    return "pytest fixture decorator (injected by test runner via dependency lookup, not called statically)"
            return None
        details = meta.get(bucket + "_detailed") or ()
        for item in details:
            if not isinstance(item, Mapping):
                continue
            candidate = str(item.get("name") or item.get("fq_name") or "")
            if candidate != name and _generic_decl_leaf(candidate) != leaf:
                continue
            for dec in item.get("decorators") or ():
                dec_name = str(dec.get("name") or "") if isinstance(dec, Mapping) else str(dec)
                if "fixture" in dec_name.lower():
                    return "pytest fixture decorator (injected by test runner via dependency lookup, not called statically)"
    elif kind == "class":
        if low.startswith("test"):
            return "unittest/pytest test-class naming convention (collected by test runner)"
    return None


def _build_candidate_caller_index(call_graph_artifacts: Optional[Mapping[str, Any]]) -> Dict[str, int]:
    """REMEDIATION Phase 5 item 1: symbol id -> number of call sites that name it as their CANDIDATE
    (finding M18: an unresolved call whose one plausible target in the repository is this symbol).
    Not use evidence - the candidate may be wrong - but a reason to trust a "never called" finding less."""
    out: Dict[str, int] = {}
    for art in (call_graph_artifacts or {}).values():
        calls = art.get("calls") if isinstance(art, Mapping) else None
        for call in calls or ():
            if isinstance(call, Mapping) and call.get("candidate_callee_symbol"):
                sym = str(call["candidate_callee_symbol"])
                out[sym] = out.get(sym, 0) + 1
    return out


def graded_confidence(
    base: float, *, private_name: bool = False, parse_ok: bool = True, candidate_callers: int = 0,
    in_dead_module: bool = False,
) -> Tuple[float, str]:
    """REMEDIATION Phase 5 item 1: one confidence scale for unused-symbol candidates, moved by evidence
    instead of two fixed values (0.6, or 0.4 in a test file). Returns (confidence, note for the reason).

      + 0.15  the name is private by convention (leading underscore): nothing outside the file is meant
              to use it, so "one occurrence in the file" is close to the whole story
      + 0.10  the file itself is a dead-module candidate: the symbol and its file agree
      - 0.20  the file did not parse cleanly: occurrences and call sites may be missing
      - 0.30  some unresolved call site names this symbol as its candidate target (finding M18)

    Bounded to 0.10 .. 0.90: a static "no use seen" is never certain."""
    conf = float(base)
    notes: List[str] = []
    if private_name:
        conf += 0.15
        notes.append("private name")
    if in_dead_module:
        conf += 0.10
        notes.append("in a dead-module candidate")
    if not parse_ok:
        conf -= 0.20
        notes.append("file parsed with errors")
    if candidate_callers > 0:
        conf -= 0.30
        notes.append(f"{candidate_callers} unresolved call site(s) name it as their candidate target")
    conf = round(max(0.10, min(0.90, conf)), 2)
    return conf, ("; confidence graded: " + ", ".join(notes)) if notes else ""


def _generic_looks_like_entrypoint(mid: str, meta: Mapping[str, Any]) -> bool:
    raw = str(meta.get("file") or meta.get("path") or mid).replace("\\", "/")
    base = Path(raw).name.lower()
    stem = Path(base).stem
    exact = {
        "main.py", "__main__.py", "main.js", "main.ts", "main.tsx", "main.jsx",
        "index.js", "index.ts", "server.js", "server.ts", "app.js", "app.ts",
        "main.go", "main.rs", "program.cs", "application.java", "main.java",
    }
    return base in exact or stem in {"main", "server", "application", "program", "cli"}


def _build_call_graph_use_index(
    call_graph_artifacts: Optional[Mapping[str, Any]],
    nodes: Mapping[str, Any],
) -> Dict[str, Set[str]]:
    """callee-file -> {leaf symbol names with >=1 RESOLVED_INTERNAL caller}.

    Deliberately reads the FULL per-language call_graph_<language>.json
    artifacts (the same raw dicts i_o/export_llm_json/export.py loads from
    disk before calling builders_call_graph.build_call_graph), never the
    bundle's own `call_graph` section. Dead-code evidence must not depend on
    the bundle it would itself be embedded in (PASS-10 anti-circularity
    requirement). (Since PVIZ-087/PASS-28 the bundle section is complete
    too, but this consumer stays on the canonical artifacts by design.)

    Only CallStatus.RESOLVED_INTERNAL records are authoritative; UNRESOLVED/
    AMBIGUOUS/EXTERNAL are diagnostic-only per analyzer_store/call_graph_types.py
    and must never be read as confirming or denying use here.
    """
    out: Dict[str, Set[str]] = {}
    if not isinstance(call_graph_artifacts, Mapping):
        return out
    alias_lookup: Optional[Dict[str, str]] = None

    def _resolve_file(raw: str) -> str:
        nonlocal alias_lookup
        if raw in nodes:
            return raw
        if alias_lookup is None:
            alias_lookup = {}
            for mid, meta0 in nodes.items():
                meta = _generic_as_mapping(meta0)
                for c in (
                    str(mid), _generic_normal_id(mid),
                    str(meta.get("file") or ""), _generic_normal_id(meta.get("file") or ""),
                    str(meta.get("path") or ""), _generic_normal_id(meta.get("path") or ""),
                ):
                    if c:
                        alias_lookup.setdefault(c, str(mid))
        return alias_lookup.get(raw) or alias_lookup.get(_generic_normal_id(raw)) or raw

    for artifact in call_graph_artifacts.values():
        if not isinstance(artifact, Mapping):
            continue
        calls = artifact.get("calls")
        if not isinstance(calls, list):
            continue
        for call in calls:
            if not isinstance(call, Mapping):
                continue
            if str(call.get("status") or "") != "RESOLVED_INTERNAL":
                continue
            callee_file = str(call.get("callee_file") or "")
            callee_symbol = str(call.get("callee_symbol") or "")
            if not callee_file or not callee_symbol:
                continue
            if "{fn " in callee_symbol.rsplit("#", 1)[-1]:
                # PVIZ-184 (PASS-73): a Rust block-local fn
                # (`<file>#{fn outer}.helper`) is not a module declaration;
                # its leaf must not credit a same-named module function.
                continue
            leaf = _generic_decl_leaf(callee_symbol)
            if not leaf:
                continue
            mid = _resolve_file(callee_file)
            out.setdefault(mid, set()).add(leaf)
    return out


def _build_caller_files_index(
    call_graph_artifacts: Optional[Mapping[str, Any]], nodes: Mapping[str, Any],
) -> Dict[str, Set[str]]:
    """REMEDIATION Phase 5 item 1: callee node -> the nodes that hold a RESOLVED_INTERNAL caller of it (other
    than itself). Lets the dead-island rule tell a call from a live file (use) from a call from a file that
    is itself unreachable (not use)."""
    out: Dict[str, Set[str]] = {}
    if not isinstance(call_graph_artifacts, Mapping):
        return out
    alias: Dict[str, str] = {}
    for mid, meta0 in nodes.items():
        meta = _generic_as_mapping(meta0)
        for c in (str(mid), _generic_normal_id(mid), str(meta.get("file") or ""), _generic_normal_id(meta.get("file") or ""),
                  str(meta.get("path") or ""), _generic_normal_id(meta.get("path") or "")):
            if c:
                alias.setdefault(c, str(mid))
        for member in meta.get(_GO_SOURCE_FILES_KEY) or ():
            alias.setdefault(str(member), str(mid))

    def node_of(raw: str) -> str:
        return raw if raw in nodes else (alias.get(raw) or alias.get(_generic_normal_id(raw)) or raw)

    for artifact in call_graph_artifacts.values():
        calls = artifact.get("calls") if isinstance(artifact, Mapping) else None
        for call in calls or ():
            if not isinstance(call, Mapping) or str(call.get("status") or "") != "RESOLVED_INTERNAL":
                continue
            callee, caller = str(call.get("callee_file") or ""), str(call.get("caller_file") or "")
            if not callee or not caller:
                continue
            callee, caller = node_of(callee), node_of(caller)
            if callee != caller:
                out.setdefault(callee, set()).add(caller)
    return out


def _call_graph_qualified_symbol(call: Mapping[str, Any], callee_file: str, callee_symbol: str) -> str:
    """Qualified part of a RESOLVED_INTERNAL `callee_symbol`.

    Generic shape is `"<file_id>#<Class>.<name>"`, split on the last "#".
    PVIZ-137 (PASS-42): Ruby instance-method symbols are
    `"<file_id>#<Owner>#<m>"` (singleton: `"<file_id>#<Owner>.<m>"`), so the
    last-"#" split would leave the bare `m`. For Ruby the exact callee-file
    prefix is stripped instead, keeping `Owner#m` / `Owner.m` -- the same
    spelling as the Ruby ownership `qualified_name`."""
    if str(call.get("language") or "") == "ruby":
        prefix = f"{callee_file}#"
        if callee_symbol.startswith(prefix):
            return callee_symbol[len(prefix):].strip()
    # PVIZ-212 (PASS-74): Kotlin object-literal ids contain "#"
    # (`<file>#p.C.f.<anonymous#1>.m`) -- strip the exact file prefix.
    # PVIZ-204 (PASS-75): so do TS/JS anonymous-scope ids
    # (`<file>#<anonymous#1>.helper`).
    if str(call.get("language") or "") in ("kotlin", "typescript_javascript") and callee_symbol.startswith(f"{callee_file}#"):
        return callee_symbol[len(callee_file) + 1:].strip()
    return callee_symbol.rsplit("#", 1)[-1].strip()


def _build_call_graph_qualified_index(
    call_graph_artifacts: Optional[Mapping[str, Any]],
    nodes: Mapping[str, Any],
) -> Dict[str, Set[str]]:
    """callee-file -> {qualified symbol names with >=1 RESOLVED_INTERNAL caller}.

    PVIZ-052: companion to `_build_call_graph_use_index`, but preserves the
    class qualifier instead of collapsing to a bare leaf name. `callee_symbol`
    is always shaped `"<file_id>#<qualifier_chain>.<name>"`
    (call_graph_types.py:make_symbol_id) - splitting on the LAST "#" recovers
    the qualified part directly ("Class.method" for a method, bare "name" for
    a module-level function/class), without the leaf-collapsing regex in
    `_generic_decl_leaf` that `_build_call_graph_use_index` applies for its
    own (intentionally coarser) bare-name matching.

    This qualified form is what makes same-named methods on different
    classes in the same file distinguishable (PVIZ-052 symbol-identity
    requirement): "Class.method" in this set can never be satisfied by a
    RESOLVED_INTERNAL call to a different class's same-named method.
    """
    out: Dict[str, Set[str]] = {}
    if not isinstance(call_graph_artifacts, Mapping):
        return out
    alias_lookup: Optional[Dict[str, str]] = None

    def _resolve_file(raw: str) -> str:
        nonlocal alias_lookup
        if raw in nodes:
            return raw
        if alias_lookup is None:
            alias_lookup = {}
            for mid, meta0 in nodes.items():
                meta = _generic_as_mapping(meta0)
                for c in (
                    str(mid), _generic_normal_id(mid),
                    str(meta.get("file") or ""), _generic_normal_id(meta.get("file") or ""),
                    str(meta.get("path") or ""), _generic_normal_id(meta.get("path") or ""),
                ):
                    if c:
                        alias_lookup.setdefault(c, str(mid))
        return alias_lookup.get(raw) or alias_lookup.get(_generic_normal_id(raw)) or raw

    for artifact in call_graph_artifacts.values():
        if not isinstance(artifact, Mapping):
            continue
        calls = artifact.get("calls")
        if not isinstance(calls, list):
            continue
        for call in calls:
            if not isinstance(call, Mapping):
                continue
            if str(call.get("status") or "") != "RESOLVED_INTERNAL":
                continue
            callee_file = str(call.get("callee_file") or "")
            callee_symbol = str(call.get("callee_symbol") or "")
            if not callee_file or not callee_symbol:
                continue
            qualified = _call_graph_qualified_symbol(call, callee_file, callee_symbol)
            if not qualified:
                continue
            mid = _resolve_file(callee_file)
            out.setdefault(mid, set()).add(qualified)
    return out


# PVIZ-PASS-15: call-graph `reason` strings that identify a RESOLVED_INTERNAL
# qualified ("Class.method") edge as specifically a cross-file instance-
# construction call or a cross-file mixin-composed `self.method()` call (see
# analyzer_store/call_graph_python.py). Used only to pick a more specific,
# machine-readable suppression label than the generic qualified-call-graph
# reason below -- the suppression mechanism itself (qualified_call_used
# membership) is unchanged.
_CROSS_FILE_INSTANCE_CALL_REASONS = frozenset(
    # PVIZ-164 (PASS-60): `Class(...).method()` on an inline constructor.
    {"python_cross_file_instance_call", "python_same_file_instance_call", "python_inline_constructor_call"}
)
_MIXIN_COMPOSED_CALL_REASONS = frozenset({
    "python_mixin_composed_call",
    # PVIZ-059 (PASS-49): sibling-mixin composition calls and exact
    # bound-method references through mixin composition.
    "python_mixin_composition_call",
    "python_mixin_composition_reference",
})
# PVIZ-PASS-18 (PVIZ-017/PVIZ-060): same pattern, for the new factory/
# provider-producer and pytest-fixture receiver-binding call-graph reasons
# emitted by analyzer_store/call_graph_python.py's producer/fixture
# inference. These are RESOLVED_INTERNAL edges through the exact same
# qualified-call-graph-evidence channel as PVIZ-056/PVIZ-057 -- only the
# machine-readable label is more specific, never a new suppression
# mechanism.
_FACTORY_RECEIVER_CALL_REASONS = frozenset({"python_factory_receiver_call"})
# PVIZ-069: the six non-Python language resolvers (PVIZ-021/PASS-21) emit
# their own `<lang>_factory_receiver_call` reasons through the exact same
# RESOLVED_INTERNAL qualified-call-graph channel. Without this set they
# silently fell through to the generic `resolved_internal_call_graph`
# label below, hiding "non-Python factory receiver" as a distinct,
# agent-visible suppression-evidence category.
_NONPYTHON_FACTORY_RECEIVER_CALL_REASONS = frozenset({
    "java_factory_receiver_call",
    "kotlin_factory_receiver_call",
    "go_factory_receiver_call",
    "rust_factory_receiver_call",
    "ruby_factory_receiver_call",
    "ts_js_factory_receiver_call",
})
# PVIZ-042 (PASS-24): Go's typed-local/parameter receiver resolution is a
# genuinely distinct proof source from the factory/producer-binding reasons
# above (static declared type, not a constructor-call return) -- still the
# exact same RESOLVED_INTERNAL qualified-call-graph channel, only a more
# specific machine-readable label so it is not silently folded into
# "non_python_factory_receiver_call".
_NONPYTHON_TYPED_RECEIVER_CALL_REASONS = frozenset({
    "go_typed_receiver_call",
    "go_embedded_receiver_call",
    # PVIZ-199 (PASS-72): promoted through a cross-package embedded type.
    "go_cross_package_embedded_receiver_call",
})
_PYTEST_FIXTURE_RECEIVER_CALL_REASONS = frozenset({"python_pytest_fixture_receiver_call"})
# PVIZ-PASS-20 (PVIZ-068): same pattern, for the bounded Python container/
# parameter value-flow receiver-binding call-graph reasons emitted by
# analyzer_store/call_graph_python.py (section 13/15) -- still the exact
# same RESOLVED_INTERNAL qualified-call-graph-evidence channel, only a more
# specific machine-readable label.
_CONTAINER_RECEIVER_CALL_REASONS = frozenset({"python_container_receiver_call"})
_PARAMETER_RECEIVER_CALL_REASONS = frozenset({"python_parameter_receiver_call"})
_INTERPROCEDURAL_RECEIVER_CALL_REASONS = frozenset({"python_interprocedural_receiver_call"})
# PVIZ-116 (PASS-52): exact TS/JS member-call proofs added by PASS-21/PASS-34
# (analyzer/ts/ts_js_call_graph.py). Label granularity only: these sets are
# consulted after the RESOLVED_INTERNAL status filter, so the AMBIGUOUS
# siblings (`ts_js_super_call_ambiguous_base`,
# `ts_js_overload_ambiguous_*`, chain-stop reasons) never reach them.
_TS_JS_CONSTRUCTED_RECEIVER_CALL_REASONS = frozenset({"ts_js_constructed_receiver_call"})
_TS_JS_SUPER_METHOD_CALL_REASONS = frozenset({"ts_js_super_method_call"})
_TS_JS_INHERITED_MEMBER_CALL_REASONS = frozenset({
    "ts_js_inherited_this_method_call",
    "ts_js_inherited_static_method_call",
})


def _build_call_graph_qualified_reason_index(
    call_graph_artifacts: Optional[Mapping[str, Any]],
    nodes: Mapping[str, Any],
) -> Dict[Tuple[str, str], Set[str]]:
    """(callee_file, qualified_symbol) -> {distinct RESOLVED_INTERNAL call
    `reason` strings seen}. Companion to `_build_call_graph_qualified_index`;
    lets the method-candidate loop report WHICH evidence sub-category
    (plain self/cls call, cross-file instance construction, cross-file
    mixin composition, ...) suppressed a given method, without adding a
    second suppression table (PVIZ-057/PVIZ-056 section 7: reuse the
    existing evidence contract, just make the reason more specific)."""
    out: Dict[Tuple[str, str], Set[str]] = {}
    if not isinstance(call_graph_artifacts, Mapping):
        return out
    alias_lookup: Optional[Dict[str, str]] = None

    def _resolve_file(raw: str) -> str:
        nonlocal alias_lookup
        if raw in nodes:
            return raw
        if alias_lookup is None:
            alias_lookup = {}
            for mid, meta0 in nodes.items():
                meta = _generic_as_mapping(meta0)
                for c in (
                    str(mid), _generic_normal_id(mid),
                    str(meta.get("file") or ""), _generic_normal_id(meta.get("file") or ""),
                    str(meta.get("path") or ""), _generic_normal_id(meta.get("path") or ""),
                ):
                    if c:
                        alias_lookup.setdefault(c, str(mid))
        return alias_lookup.get(raw) or alias_lookup.get(_generic_normal_id(raw)) or raw

    for artifact in call_graph_artifacts.values():
        if not isinstance(artifact, Mapping):
            continue
        calls = artifact.get("calls")
        if not isinstance(calls, list):
            continue
        for call in calls:
            if not isinstance(call, Mapping):
                continue
            if str(call.get("status") or "") != "RESOLVED_INTERNAL":
                continue
            callee_file = str(call.get("callee_file") or "")
            callee_symbol = str(call.get("callee_symbol") or "")
            if not callee_file or not callee_symbol:
                continue
            qualified = _call_graph_qualified_symbol(call, callee_file, callee_symbol)
            if not qualified:
                continue
            mid = _resolve_file(callee_file)
            out.setdefault((mid, qualified), set()).add(str(call.get("reason") or ""))
    return out


def _qualified_call_evidence_label(reasons_seen: Set[str]) -> str:
    """Pick the most specific machine-readable suppression label for a
    qualified-call-graph-suppressed method (PVIZ-057/PVIZ-056 section 7,
    extended by PVIZ-PASS-18 section 9 for factory/fixture producer
    evidence)."""
    if reasons_seen & _PYTEST_FIXTURE_RECEIVER_CALL_REASONS:
        return "pytest_fixture_receiver_call"
    if reasons_seen & _FACTORY_RECEIVER_CALL_REASONS:
        return "python_factory_receiver_call"
    if reasons_seen & _NONPYTHON_FACTORY_RECEIVER_CALL_REASONS:
        return "non_python_factory_receiver_call"
    if reasons_seen & _NONPYTHON_TYPED_RECEIVER_CALL_REASONS:
        return "non_python_typed_receiver_call"
    if reasons_seen & _CONTAINER_RECEIVER_CALL_REASONS:
        return "container_receiver_call"
    if reasons_seen & _PARAMETER_RECEIVER_CALL_REASONS:
        return "parameter_receiver_call"
    if reasons_seen & _INTERPROCEDURAL_RECEIVER_CALL_REASONS:
        return "interprocedural_receiver_call"
    if reasons_seen & _CROSS_FILE_INSTANCE_CALL_REASONS:
        return "cross_file_instance_call"
    if reasons_seen & _MIXIN_COMPOSED_CALL_REASONS:
        return "mixin_composed_call"
    if reasons_seen & _TS_JS_CONSTRUCTED_RECEIVER_CALL_REASONS:
        return "ts_js_constructed_receiver_call"
    if reasons_seen & _TS_JS_SUPER_METHOD_CALL_REASONS:
        return "ts_js_super_method_call"
    if reasons_seen & _TS_JS_INHERITED_MEMBER_CALL_REASONS:
        return "ts_js_inherited_member_call"
    return "resolved_internal_call_graph"


# PVIZ-069: maps every `_qualified_call_evidence_label` output (plus the
# fixed framework/runtime-hook/polymorphic labels used at the other
# suppressed_samples.append call sites) to one of a small, stable set of
# machine-readable evidence classes the bundle-side stratified sampler
# groups by. Deliberately a dict literal, not string parsing of `reason`:
# the class is assigned once, at the single place that already knows which
# evidence path fired.
_QUALIFIED_LABEL_TO_SUPPRESSION_CLASS: Dict[str, str] = {
    "pytest_fixture_receiver_call": "pytest_fixture_receiver",
    "python_factory_receiver_call": "python_factory_receiver",
    "non_python_factory_receiver_call": "non_python_factory_receiver",
    "non_python_typed_receiver_call": "non_python_typed_receiver",
    "container_receiver_call": "python_container_receiver",
    "parameter_receiver_call": "python_parameter_receiver",
    "interprocedural_receiver_call": "python_interprocedural_receiver",
    "cross_file_instance_call": "direct_qualified_call",
    "mixin_composed_call": "direct_qualified_call",
    "ts_js_constructed_receiver_call": "direct_qualified_call",
    "ts_js_super_method_call": "direct_qualified_call",
    "ts_js_inherited_member_call": "direct_qualified_call",
    "resolved_internal_call_graph": "direct_qualified_call",
}


def analyze_dead_code(
    *,
    graph: Dict,
    seeds: Optional[Iterable[str]] = None,
    extra_roots: Optional[Iterable[str]] = None,
    parsed_universe: Optional[Iterable[str]] = None,
    runtime_modules: Optional[Iterable[str]] = None,
    debug_symbol: Optional[Tuple[str, str]] = None,
    scan_root: Optional[str | Path] = None,
    call_graph_artifacts: Optional[Mapping[str, Any]] = None,
    method_ownership_artifacts: Optional[Mapping[str, Any]] = None,
    framework_facts_artifacts: Optional[Mapping[str, Any]] = None,
) -> DeadCodeReport:
    """Language-neutral dead-code analysis over canonical PViz artifacts.

    `framework_facts_artifacts` (FW-03, campaign PVIZ-FRAMEWORK-20261020):
    {language: framework_facts_<language>.json payload}. Its liveness index
    is keyed by exact call-graph symbol ids (never a bare name) and is read
    in BOTH the function loop and the method loop, before the legacy hook
    tables: an EXACT runtime-invoked registration -> RUNTIME_HOOK
    (suppression_class framework_registration); an AMBIGUOUS candidate ->
    possible credit (suppression_class possible_framework_registration);
    UNRESOLVED -> no credit, a module note only. Modules holding an EXACT
    RUNTIME_ENTRY target are reachability roots. Reference adapters whose
    liveness is their legacy leaf view (Python decorators, Rails rails_dsl)
    are not in the index, so their reports are unchanged.

    The callable contract is identical to the historical public API.
    Findings are deliberately conservative and should be interpreted as
    candidates, especially in reflection/framework-heavy repositories.
    """
    if not isinstance(graph, dict) or "nodes" not in graph:
        raise TypeError("dead_code: expected graph as dict with keys {'nodes','edges'}")
    nodes_raw = graph.get("nodes") or {}
    edges_raw = graph.get("edges") or []
    if not isinstance(nodes_raw, Mapping):
        raise TypeError(
            f"dead_code: graph['nodes'] must be a dict; got {type(nodes_raw).__name__}"
        )
    if not isinstance(edges_raw, (list, tuple)):
        raise TypeError(
            f"dead_code: graph['edges'] must be a list; got {type(edges_raw).__name__}"
        )

    nodes: Dict[str, Mapping[str, Any]] = {
        str(key): _generic_as_mapping(value) for key, value in nodes_raw.items()
    }
    # PVIZ-102: Go nodes are package ids, Go ownership/call-graph evidence is
    # file-keyed; join them for Go only (no-op for every other language).
    nodes, call_graph_artifacts, method_ownership_artifacts = prepare_go_dead_code_inputs(
        nodes, call_graph_artifacts, method_ownership_artifacts,
    )
    go_unresolved_names = go_unresolved_call_names(call_graph_artifacts)
    universe = (
        _generic_normalize_requested_ids(parsed_universe, nodes)
        if parsed_universe
        else set(nodes)
    )
    if parsed_universe and not universe:
        universe = set(nodes)

    explicit_roots = (
        _generic_normalize_requested_ids(seeds, nodes)
        | _generic_normalize_requested_ids(extra_roots, nodes)
    )
    runtime_ids = _generic_normalize_requested_ids(runtime_modules, nodes)
    inferred_roots = {
        mid for mid, meta in nodes.items() if _generic_looks_like_entrypoint(mid, meta)
    }
    # FW-03: framework liveness index (exact symbol ids) + RUNTIME_ENTRY roots.
    framework_liveness = FrameworkLiveness(framework_facts_artifacts)
    framework_entry_roots = _generic_normalize_requested_ids(
        sorted(framework_liveness.entry_files()), nodes,
    ) if framework_liveness else set()
    roots = explicit_roots | runtime_ids | inferred_roots | framework_entry_roots

    imports_of: Dict[str, Set[str]] = {}
    imported_by: Dict[str, Set[str]] = {}
    provider_symbol_uses: Dict[str, Set[str]] = {}
    # PVIZ-215 (PASS-79): exact destination identities (identity-bearing
    # evidence) and the consumer's explicit import bindings, kept apart from
    # the permissive provider harvest above.
    provider_identity_uses: Dict[str, Set[str]] = {}
    consumer_import_symbols: Dict[str, Set[str]] = {}
    # PVIZ-228: consumer -> binding-level Python import facts.
    python_import_facts: Dict[str, List[Mapping[str, Any]]] = {}

    for raw in edges_raw:
        if isinstance(raw, Mapping):
            edge = raw
        elif isinstance(raw, (list, tuple)) and len(raw) >= 2:
            edge = {"src": raw[0], "dst": raw[1]}
        else:
            continue
        src, dst = _generic_edge_endpoints(edge)
        if not src or not dst or src == dst:
            continue
        imports_of.setdefault(src, set()).add(dst)
        imported_by.setdefault(dst, set()).add(src)
        symbols = _generic_edge_symbols(edge)
        if symbols:
            provider_symbol_uses.setdefault(dst, set()).update(symbols)
        identities = _edge_identity_evidence(edge)
        if identities:
            provider_identity_uses.setdefault(dst, set()).update(identities)
        bindings = _explicit_import_bindings(edge)
        if bindings:
            consumer_import_symbols.setdefault(src, set()).update(bindings)
        binding_facts = _python_import_binding_facts(edge)
        if binding_facts:
            python_import_facts.setdefault(src, []).extend(binding_facts)

    # PVIZ-160 (PASS-49): edge_pass collapses `consumer -> pkg/__init__.py`
    # whenever the consumer also imports a module under `pkg` (an
    # architecture-view de-noise). A Python node's own resolved `imports`
    # still lists the package `__init__` when an import resolved to the
    # package itself (`from pkg import h`, `import pkg`), so reachability
    # credits exactly those resolved targets; nothing name-based.
    for src, meta in nodes.items():
        if str(meta.get("language") or "").strip().lower() != "python":
            continue
        for dst in meta.get("imports") or ():
            dst = str(dst)
            if dst == src or dst not in nodes or not (dst == "__init__.py" or dst.endswith("/__init__.py")):
                continue
            imports_of.setdefault(src, set()).add(dst)
            imported_by.setdefault(dst, set()).add(src)

    live_modules: Set[str] = set()
    stack = [root for root in roots if root in nodes]
    while stack:
        current = stack.pop()
        if current in live_modules:
            continue
        live_modules.add(current)
        stack.extend(imports_of.get(current, ()))

    # PASS-10 safety evidence, built once over the whole graph:
    #   call_graph_use_index: callee file -> {leaf names with a RESOLVED_INTERNAL
    #     caller}, sourced from the FULL per-language call_graph artifacts
    #     (never the bounded bundle call_graph section - see
    #     _build_call_graph_use_index docstring for the anti-circularity/
    #     anti-truncation rationale).
    #   polymorphic_peers: module -> {leaf names declared by any file linked
    #     to it via an inherit/extends/implements edge}.
    call_graph_use_index = _build_call_graph_use_index(call_graph_artifacts, nodes)
    # PVIZ-052: class-qualified companion index (callee_file -> {"Class.method"}),
    # used only by the method-candidate loop below so same-named methods on
    # different classes in the same file never cross-suppress each other.
    call_graph_qualified_index = _build_call_graph_qualified_index(call_graph_artifacts, nodes)
    exact_resolved_callsites = _build_exact_resolved_callsite_index(call_graph_artifacts, nodes)
    possible_callee_index = _build_possible_callee_index(call_graph_artifacts, nodes)
    candidate_callers = _build_candidate_caller_index(call_graph_artifacts)  # Phase 5 item 1
    caller_files_of = _build_caller_files_index(call_graph_artifacts, nodes)   # Phase 5 item 1
    # Reachability over import edges AND resolved calls: a file a live file calls into is live.
    _stack = list(live_modules)
    while _stack:
        _cur = _stack.pop()
        for _callee, _callers in caller_files_of.items():
            if _cur in _callers and _callee not in live_modules and _callee in nodes:
                live_modules.add(_callee)
                _stack.append(_callee)
                _stack.extend(d for d in imports_of.get(_callee, ()) if d not in live_modules)
        for _dst in imports_of.get(_cur, ()):
            if _dst not in live_modules and _dst in nodes:
                live_modules.add(_dst)
                _stack.append(_dst)
    # PVIZ-PASS-15: per-(file,qualified-symbol) reason strings, so the
    # method-candidate loop can label a qualified-call-graph suppression as
    # specifically cross_file_instance_call / mixin_composed_call evidence
    # (section 7) instead of only the generic class-qualified reason.
    call_graph_qualified_reason_index = _build_call_graph_qualified_reason_index(call_graph_artifacts, nodes)
    polymorphic_peers = _build_polymorphic_peer_names(nodes, edges_raw)
    call_graph_used_files = {mid for mid, names in call_graph_use_index.items() if names}
    # PVIZ-051: cross-language method-owner identity (Java/Kotlin/Go/Rust/
    # Ruby/TS-JS). Empty/no-op for Python and any language with no artifact
    # supplied -- existing Python behavior (classes_detailed-driven) and the
    # legacy file-level polymorphic_peers fallback are both unaffected.
    ownership_index: OwnershipIndex = build_ownership_index(method_ownership_artifacts)
    # PVIZ-083 (PASS-40): Kotlin explicit-`override` records (exact
    # file/owner/method keys; empty for every other language).
    kotlin_overrides = kotlin_explicit_overrides(method_ownership_artifacts)
    # PVIZ-153 (PASS-51): Java `@Override` records (same exact keys).
    java_overrides = java_explicit_overrides(method_ownership_artifacts)

    report = DeadCodeReport()
    # PVIZ-058 (PASS-47): every suppression is pooled per module and the
    # bounded rep.suppressed_samples is selected once, at the end, by
    # stratify_suppressed_samples -- not first-come in declaration-loop order
    # (which let functions/classes exhaust the cap before any method).
    suppressed_pool: Dict[str, List[SuppressedSymbol]] = {}
    setattr(report, "_analysis_mode", "canonical_language_neutral_v1")
    dbg_mod, dbg_name = debug_symbol if debug_symbol else (None, None)

    for mid, meta in nodes.items():
        if mid not in universe:
            continue

        path = _generic_node_path(mid, meta, scan_root)
        rep = ModuleReport(module=mid, path=str(path))
        report.modules[mid] = rep
        fw_unresolved = framework_liveness.unresolved_by_file.get(str(meta.get("file") or mid), 0) if framework_liveness else 0
        if fw_unresolved:
            rep.notes.append(
                f"framework_unresolved_registrations: {fw_unresolved} (registrations whose target "
                "is not resolved give no liveness credit; see the framework section diagnostics)"
            )

        no_incoming = not imported_by.get(mid)
        has_call_graph_caller = mid in call_graph_used_files
        # REMEDIATION Phase 5 item 1: the reachability set computed above (`live_modules`: everything an
        # entry point, a test or a runtime module reaches through import edges) was never used. A file that
        # IS imported, but only by files nothing reaches, is as dead as a file nobody imports: a dead
        # island. Reported with its own basis; only when there are roots to reach from.
        _importers = imported_by.get(mid, set()) | caller_files_of.get(mid, set())
        if (mid not in roots and mid not in runtime_ids and roots and mid not in live_modules
                and (not no_incoming or has_call_graph_caller)
                and _importers and not (_importers & live_modules)):
            rep.is_potentially_dead = True
            rep.dead_basis = "unreachable_from_roots"
            rep.notes.append(
                "imported only by files that no entry point, test or runtime module reaches "
                "(unreachable from every root through import edges)"
            )
        if mid not in roots and mid not in runtime_ids and no_incoming and not has_call_graph_caller:
            rep.is_potentially_dead = True
            rep.dead_basis = "zero_incoming"
            if not explicit_roots:
                rep.notes.append(
                    "module-deadness inferred from zero incoming dependencies; "
                    "supply seeds/extra_roots for stronger entrypoint semantics"
                )
        elif has_call_graph_caller and no_incoming and mid not in roots and mid not in runtime_ids:
            rep.notes.append(
                "module has zero incoming file-level edges but at least one "
                "declaration has a RESOLVED_INTERNAL caller in the full "
                "call-graph artifact; not flagged as a dead-module candidate "
                "(POSITIVE_USE_EVIDENCE overrides the import-edge heuristic)"
            )

        exports = _generic_symbolish_tokens(meta.get("exports") or ())
        edge_used = provider_symbol_uses.get(mid, set())
        language_used = _generic_usage_tokens_from_language_facts(
            meta.get("language_facts") or {}
        )
        # Crosstalk candidates are themselves reference evidence.  Be liberal
        # when harvesting their tokens: suppressing a questionable dead-code
        # finding is safer than deleting dynamically connected code.
        language_used |= _generic_symbolish_tokens(
            meta.get("crosstalk_candidates_ts_v1") or ()
        )
        language_used |= _generic_symbolish_tokens(
            meta.get("crosstalk_candidates_py_v1") or ()
        )
        evidence_used = exports | edge_used | language_used
        call_graph_used = call_graph_use_index.get(mid, set())
        peer_names = polymorphic_peers.get(mid, set())

        functions = [
            str(x) for x in (meta.get("functions") or ()) if str(x).strip()
        ]
        classes = [
            str(x) for x in (meta.get("classes") or ()) if str(x).strip()
        ]
        globals_ = [
            str(x) for x in (meta.get("globals") or ()) if str(x).strip()
        ]
        declarations = functions + classes + globals_
        file_is_test_like = _looks_like_test_file(str(meta.get("file") or meta.get("path") or mid))
        # PVIZ-130 (PASS-44): a Go package node is test-like only if every
        # member file is; each symbol below is then judged by its own file.
        go_pkg_test_like = go_node_test_like(meta, _go_file_test_like)
        if go_pkg_test_like is not None:
            file_is_test_like = go_pkg_test_like

        def _site(bucket: str, name: str) -> Tuple[Optional[Tuple[str, int]], bool]:
            """PVIZ-128/130: ((member file, line) or None, test-likeness)
            of one declaration of a Go package node; other nodes keep the
            node-level values."""
            if go_pkg_test_like is None:
                return None, file_is_test_like
            site = go_symbol_site(meta, bucket, name)
            if site is None:
                return None, file_is_test_like
            return (site[0], site[1]), all(_go_file_test_like(f) for f in site[2])

        source_text, counts = _node_source_counts(
            path, meta, scan_root,
            declarations + list(consumer_import_symbols.get(mid, ())),
        )
        if source_text is None:
            rep.notes.append(
                "source unreadable; symbol findings limited to explicit canonical usage evidence"
            )

        # PASS-26 (PVIZ-043/PVIZ-044): languages that publish exact
        # declaration symbols for their file-scope functions (Kotlin:
        # language_facts.kotlin.function_symbols) get call-graph credit only
        # for a RESOLVED_INTERNAL callee with that exact qualified id -- an
        # extension `String.slug` is never credited by a call to
        # `Widget.slug`, and overload `run(Int)` never by `run(String)`.
        # Every other language keeps the existing leaf-name match.
        exact_function_symbols = _exact_function_symbols(meta)
        qualified_used_here = call_graph_qualified_index.get(mid, set())

        # PVIZ-215/PVIZ-225 (PASS-79): identity-bearing edge evidence credits
        # a declared type only through its exact module-qualified identity
        # (`declared_types_fq`). A leaf declared several times in this file
        # (same-named types in different inline modules) is credited only
        # when every one of its identities is, and its other same-named
        # declarations are not occurrences of it. A node with no qualified
        # declarations (parser output without a module path) keeps leaf
        # credit from the identities' last segment.
        identity_used = provider_identity_uses.get(mid, set())
        qualified_types = _qualified_declared_types(meta)
        identity_leaf_credit = (
            set() if qualified_types else {_generic_decl_leaf(i) for i in identity_used}
        )
        class_names = set(classes)

        def _same_leaf_type_decls(name: str) -> int:
            if name not in class_names:
                return 0
            return len(qualified_types.get(_generic_decl_leaf(name), ()))

        def _identity_credited(name: str) -> bool:
            if name not in class_names or not identity_used:
                return False
            leaf = _generic_decl_leaf(name)
            idents = qualified_types.get(leaf)
            if idents:
                return idents <= identity_used
            return leaf in identity_leaf_credit

        def _source_count(name: str) -> int:
            count = counts.get(name, 0)
            exact = exact_function_symbols.get(name)
            if exact is not None and source_text is not None:
                count = _exact_symbol_source_count(
                    source_text, name, count, exact, exact_resolved_callsites.get(mid, {}),
                )
            same_leaf = _same_leaf_type_decls(name)
            if same_leaf > 1:
                count = max(0, count - (same_leaf - 1))
            return count

        def _is_used(name: str) -> Tuple[bool, List[str]]:
            leaf = _generic_decl_leaf(name)
            reasons: List[str] = []
            exact = exact_function_symbols.get(name)
            if exact is not None:
                if any(sym in qualified_used_here for sym in exact):
                    reasons.append("resolved-internal-caller-in-call-graph")
                elif any(sym in possible_callee_index.get(mid, ()) for sym in exact):
                    reasons.append("possible-callee-of-unresolved-call-site")
            elif leaf in call_graph_used:
                reasons.append("resolved-internal-caller-in-call-graph")
            if name in exports or leaf in exports:
                reasons.append("exported")
            if name in edge_used or leaf in edge_used or _identity_credited(name):
                reasons.append("referenced-by-dependent-edge")
            if name in language_used or leaf in language_used:
                reasons.append("language-reference-evidence")
            count = _source_count(name)
            if count >= 2:
                reasons.append(f"source-occurrences={count}")
            return bool(reasons), reasons

        for kind, bucket, names in (
            ("func", "functions", functions),
            ("class", "classes", classes),
            ("var", "globals", globals_),
        ):
            for name in names:
                leaf = _generic_decl_leaf(name)
                if kind == "var" and leaf.startswith("_"):
                    continue
                sym_site, sym_test_like = _site(bucket, name)

                # FW-03: exact framework registration of this declaration
                # (call-graph id `<file>#<name>` / its exact qualified ids).
                fw_ids: List[str] = []
                if framework_liveness and kind in ("func", "class"):
                    fw_file = sym_site[0] if sym_site is not None else str(meta.get("file") or mid)
                    fw_ids = [f"{fw_file}#{name}"] + [
                        f"{fw_file}#{sym}" for sym in sorted(exact_function_symbols.get(name, ()))
                    ]
                    fw_reason = framework_liveness.exact_reason(fw_ids)
                    if fw_reason:
                        rep.runtime_hook_suppressed_count += 1
                        suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                            mid, name, kind, EvidenceCategory.RUNTIME_HOOK, fw_reason,
                            suppression_class="framework_registration",
                        ))
                        continue

                # Test-framework collection/injection conventions (pytest
                # test_* functions, Test* classes, xunit setup/teardown
                # hooks, @pytest.fixture-decorated functions) are reached by
                # the test runner's own discovery machinery, never by a
                # statically observed call or import. Suppress these from
                # unused findings only inside files that already look like
                # test files, so a production function merely named
                # `test_connection` is not silently exempted.
                if sym_test_like:
                    conv_reason = _test_framework_convention_reason(
                        kind=kind, leaf=leaf, bucket=bucket, name=name, meta=meta,
                    )
                    if conv_reason:
                        rep.framework_suppressed_count += 1
                        suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                            mid, name, kind, EvidenceCategory.RUNTIME_HOOK, conv_reason,
                            suppression_class="test_framework_convention",
                        ))
                        if mid == dbg_mod and (name == dbg_name or leaf == dbg_name):
                            _println("[DEAD] dbg-canonical", mid, name, "KEEP(framework)", [conv_reason])
                        continue

                # Runtime-hook evidence (route/task/signal/property decorator
                # conventions, module-level dunder protocol hooks, recognized
                # Python dunder/protocol method names) is NOT gated on
                # file_is_test_like: a Flask route or Celery task is exactly
                # as "uncalled by any statically observed edge" in production
                # code as a pytest fixture is in a test file.
                hook_reason = _runtime_hook_reason(kind=kind, bucket=bucket, name=name, meta=meta)
                if hook_reason:
                    rep.runtime_hook_suppressed_count += 1
                    suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                        mid, name, kind, EvidenceCategory.RUNTIME_HOOK, hook_reason,
                        suppression_class="runtime_hook",
                    ))
                    if mid == dbg_mod and (name == dbg_name or leaf == dbg_name):
                        _println("[DEAD] dbg-canonical", mid, name, "KEEP(runtime-hook)", [hook_reason])
                    continue

                used, reasons = _is_used(name)
                _listed = reasons == ["exported", "source-occurrences=2"]
                if (used and (reasons == ["exported"] or _listed) and kind in ("func", "class")
                        and source_text is not None):
                    # Phase 5 item 1: the export is the ONLY evidence of use: no caller, no importer names it,
                    # no other reference. The name occurs once in its file (the declaration), or twice: the
                    # declaration and what is then taken to be its export listing (`__all__ = ["f"]`,
                    # `export { f }`, `module.exports = { f }`), at a lower confidence because the second
                    # occurrence could also be a use the call graph did not resolve. Kept out of the
                    # dead-code candidates (unchanged below) and listed as an unused export.
                    _exp_line, _exp_col = _generic_detail_line(meta, bucket, name)
                    rep.unused_exports.append(SymbolUse(
                        mid, name, kind, sym_site[1] if sym_site is not None else _exp_line, _exp_col,
                        confidence=(0.15 if sym_test_like else 0.2) if _listed else (0.2 if sym_test_like else 0.3),
                        reason=("exported, and nothing in the repository imports, calls or references it; a "
                                "consumer outside the repository is not modelled"
                                + ("; its name occurs twice in the file (declaration and, presumably, the "
                                   "export listing)" if _listed else "")),
                        evidence_category=EvidenceCategory.EXTERNAL_API_UNCERTAINTY,
                        source_file=sym_site[0] if sym_site is not None else None,
                        source_test_like=sym_test_like if go_pkg_test_like is not None else None,
                    ))
                if mid == dbg_mod and (
                    name == dbg_name or _generic_decl_leaf(name) == dbg_name
                ):
                    _println(
                        "[DEAD] dbg-canonical",
                        mid,
                        name,
                        "KEEP" if used else "FLAG",
                        reasons,
                    )
                if used:
                    if "resolved-internal-caller-in-call-graph" in reasons:
                        rep.call_graph_suppressed_count += 1
                    continue

                possible_fw = framework_liveness.possible_reason(fw_ids) if fw_ids else None
                if possible_fw:
                    suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                        mid, name, kind, EvidenceCategory.POSITIVE_USE, possible_fw,
                        suppression_class="possible_framework_registration",
                    ))
                    continue

                # PVIZ-249 (PASS-89): a non-private Kotlin property is public
                # API whose reads are never call sites (kotlin_dead_code_api).
                if kind == "var":
                    api_reason = kotlin_property_api_reason(meta, name)
                    if api_reason:
                        suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                            mid, name, kind, EvidenceCategory.EXTERNAL_API_UNCERTAINTY, api_reason,
                            suppression_class=PUBLIC_API_SUPPRESSION_CLASS,
                        ))
                        continue

                # Polymorphic-use evidence: this declaration's leaf name is
                # also declared by a file linked to this one via a statically
                # observed inherit/extends/implements edge. File-granularity
                # ownership (not per-class/per-method), so a same-named
                # declaration in an unrelated class in an unrelated,
                # non-inheriting file never suppresses anything here.
                if kind in ("func", "class") and leaf in peer_names:
                    poly_reason = (
                        "leaf name also declared in a file linked by a statically "
                        "observed inherit/extends/implements edge (possible override "
                        "or interface implementation; file-level ownership evidence only)"
                    )
                    rep.polymorphic_suppressed_count += 1
                    suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                        mid, name, kind, EvidenceCategory.POLYMORPHIC_USE, poly_reason,
                        suppression_class="polymorphic",
                    ))
                    continue

                # Exactly one source occurrence is the conservative fallback:
                # the parser says the declaration exists and source contains its
                # identifier only at that declaration.  Zero is treated as
                # unknown because parser spellings may be qualified/normalized.
                if source_text is not None and _source_count(name) == 1:
                    line, col = _generic_detail_line(meta, bucket, name)
                    if sym_site is not None:
                        line, col = sym_site[1], 0
                    confidence, grade_note = graded_confidence(
                        0.4 if sym_test_like else 0.6,
                        private_name=leaf.startswith("_") and not (leaf.startswith("__") and leaf.endswith("__")),
                        parse_ok=str(meta.get("parse_status") or "ok").lower() in ("ok", ""),
                        candidate_callers=sum(candidate_callers.get(s, 0) for s in (exact_function_symbols.get(name) or ())),
                        in_dead_module=rep.is_potentially_dead,
                    )
                    # PVIZ-229 (PASS-89): a leaf declared several times in
                    # this file is reported once per module-qualified
                    # identity WITHOUT exact use evidence, under that
                    # identity -- never under the shared leaf.
                    reported: List[Tuple[str, str]] = [(
                        name, "declaration identifier occurs exactly once in source (the declaration itself)",
                    )]
                    if _same_leaf_type_decls(name) > 1:
                        uncredited = sorted(qualified_types.get(leaf, set()) - identity_used)
                        reported = [(
                            ident,
                            f"declaration identifier occurs only at its same-named declarations in source; "
                            f"identity {ident} has no exact use evidence",
                        ) for ident in uncredited] or [(
                            name,
                            "declaration identifier occurs only at its same-named declarations in source "
                            "and not every declaration identity has exact use evidence",
                        )]
                    for reported_name, reported_reason in reported:
                        symbol = SymbolUse(
                            mid, reported_name, kind, line, col,
                            confidence=confidence,
                            reason=reported_reason + grade_note,
                            evidence_category=EvidenceCategory.NO_USE_EVIDENCE,
                            source_file=sym_site[0] if sym_site is not None else None,
                            source_test_like=sym_test_like if go_pkg_test_like is not None else None,
                        )
                        if kind == "func":
                            rep.unused_functions.append(symbol)
                        elif kind == "class":
                            rep.unused_classes.append(symbol)
                        else:
                            rep.unused_vars.append(symbol)

        # ------------------------------------------------------------------
        # PVIZ-052: Python class-method candidates.
        #
        # `functions`/`classes` above are module-scope-only (ast_common.py's
        # collectors gate every FunctionDef/ClassDef visitor on
        # `at_module_scope()`), so a class's methods - fully recorded in
        # `classes_detailed[].methods` - were never read here. This block is
        # additive: it introduces `kind == "method"` candidates into their own
        # `unused_methods` bucket, reusing every existing evidence/suppression
        # mechanism (test-framework convention, runtime-hook decorators,
        # dunder/protocol names, polymorphic peers) plus two method-specific,
        # class-qualified evidence sources so identity never collides between
        # same-named methods on different classes in the same file:
        #   (a) call_graph_qualified_index - "Class.method" callee symbols
        #       with a RESOLVED_INTERNAL caller (self.foo()/cls.foo()/
        #       ClassName.foo() and any cross-file call the resolver can
        #       already attribute to that exact qualified id).
        #   (b) L2 bound-method evidence (`obj = ClassName(); obj.foo()`
        #       within the same file), credited only when the class is
        #       declared in this same module (cross-file instance binding is
        #       a documented limitation, not guessed).
        # The class/file-wide "source identifier occurs >=2 times" fallback
        # used above for functions/classes is deliberately NOT reused for
        # methods: it counts bare-identifier occurrences across the whole
        # file, so two unrelated same-named methods in different classes
        # would trivially satisfy "count >= 2" via each other's `def` lines
        # alone, defeating the PVIZ-052 symbol-identity requirement. Instead,
        # the fallback below is scoped to the owning class's own source span.
        mid_language = str(meta.get("language") or "").strip()
        owner_classes_detailed = meta.get("classes_detailed") or ()
        if not owner_classes_detailed:
            # PVIZ-051: non-Python languages carry no classes_detailed in
            # NodeFacts; synthesize the same shape from the ownership join
            # so this method-candidate loop (previously Python-only) also
            # runs for Java/Kotlin/Go/Rust/Ruby/TS-JS files with ownership
            # evidence. Files/languages with no ownership artifact supplied
            # fall through unchanged (empty list -> loop body skipped below,
            # exactly like today).
            owner_classes_detailed = ownership_index.classes_detailed_for_file(mid_language, mid)
        if owner_classes_detailed and isinstance(owner_classes_detailed, (list, tuple)):
            qualified_call_used = call_graph_qualified_index.get(mid, set())

            l2_bound_methods: Set[Tuple[str, str]] = set()
            if source_text is not None:
                try:
                    for bm in find_bound_method_usages(str(path), mod_id=mid):
                        l2_bound_methods.add((bm.class_name, bm.method_name))
                except Exception:
                    pass
            local_class_names = {
                str(c.get("name") or "").strip()
                for c in owner_classes_detailed
                if isinstance(c, Mapping) and str(c.get("name") or "").strip()
            }

            source_lines = source_text.splitlines() if source_text is not None else []
            sibling_starts = sorted(
                {
                    int(c.get("lineno") or 0)
                    for c in owner_classes_detailed
                    if isinstance(c, Mapping) and c.get("lineno")
                }
                | {
                    int(f.get("lineno") or 0)
                    for f in (meta.get("functions_detailed") or ())
                    if isinstance(f, Mapping) and f.get("lineno")
                }
            )

            _class_body_cache: Dict[int, str] = {}

            def _class_body_text(start_line: int) -> str:
                if not source_lines or not start_line:
                    return ""
                cached = _class_body_cache.get(start_line)
                if cached is not None:
                    return cached
                end_line = len(source_lines) + 1
                for s in sibling_starts:
                    if s > start_line:
                        end_line = s
                        break
                text = "\n".join(source_lines[start_line - 1 : end_line - 1])
                _class_body_cache[start_line] = text
                return text

            # Group raw method facts by (class_name, method_name): a Python
            # property getter/setter/deleter trio is recorded as separate
            # same-named FunctionDef entries in the same class body, and must
            # be treated as one logical candidate, not three. `class_lineno`
            # (the owning CLASS's own start line, not the method's) anchors
            # the source-span fallback below so every method in the class
            # shares the same whole-class-body search range.
            # PVIZ-138 (PASS-42): an ownership record may carry an exact
            # `qualified_name` (Ruby `Owner#m` vs `Owner.m`); it is part of
            # the group key so a same-name instance/singleton pair stays two
            # candidates, each matched only by its own call-graph identity.
            method_groups: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
            group_order: List[Tuple[str, str, str]] = []
            # PVIZ-078 (PASS-63): collision-safe ownership key per owner name
            # (Go `<package key>.<Type>`); the bare name otherwise.
            owner_relation_keys: Dict[str, str] = {}
            for cls_item in owner_classes_detailed:
                if not isinstance(cls_item, Mapping):
                    continue
                class_name = str(cls_item.get("name") or "").strip()
                if not class_name:
                    continue
                owner_relation_keys.setdefault(
                    class_name, str(cls_item.get("owner_identity") or "").strip() or class_name,
                )
                try:
                    class_lineno = int(cls_item.get("lineno") or 0)
                except Exception as _exc:
                    swallowed("analyzer/dead_code:analyze_dead_code", _exc)
                    class_lineno = 0
                for m in cls_item.get("methods") or ():
                    if not isinstance(m, Mapping):
                        continue
                    method_name = str(m.get("name") or "").strip()
                    if not method_name:
                        continue
                    key = (class_name, method_name, str(m.get("qualified_name") or "").strip())
                    grp = method_groups.get(key)
                    if grp is None:
                        grp = {"lineno": 0, "decorators": [], "class_lineno": class_lineno}
                        method_groups[key] = grp
                        group_order.append(key)
                    try:
                        ln = int(m.get("lineno") or 0)
                    except Exception as _exc:
                        swallowed("analyzer/dead_code:analyze_dead_code", _exc)
                        ln = 0
                    if ln and (grp["lineno"] == 0 or ln < grp["lineno"]):
                        grp["lineno"] = ln
                    for dec in m.get("decorators") or ():
                        dname = dec.get("name") if isinstance(dec, Mapping) else str(dec)
                        if dname:
                            grp["decorators"].append(str(dname))

            for class_name, method_name, exact_qualified in group_order:
                grp = method_groups[(class_name, method_name, exact_qualified)]
                qualified = exact_qualified or f"{class_name}.{method_name}"
                # PASS-26 (PVIZ-044): an overload-distinct method identity
                # ("run(Int)", Kotlin only) keeps its signature in
                # `qualified` (exact call-graph / metadata identity); bare-
                # name evidence below uses the base name. No-op for every
                # name without a trailing "(...)" signature.
                leaf = signature_base(method_name)

                if mid == dbg_mod and (qualified == dbg_name or leaf == dbg_name):
                    _println("[DEAD] dbg-canonical-method", mid, qualified, "evaluating")

                method_site, method_test_like = _site("methods", qualified)

                # FW-03: exact framework registration of this method identity.
                method_fw_ids: List[str] = []
                if framework_liveness:
                    fw_file = method_site[0] if method_site is not None else str(meta.get("file") or mid)
                    method_fw_ids = [f"{fw_file}#{qualified}"]
                    fw_reason = framework_liveness.exact_reason(method_fw_ids)
                    if fw_reason:
                        rep.runtime_hook_suppressed_count += 1
                        suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                            mid, qualified, "method", EvidenceCategory.RUNTIME_HOOK,
                            fw_reason, owner_class=class_name,
                            suppression_class="framework_registration",
                        ))
                        continue

                if method_test_like:
                    conv_reason = _test_framework_convention_reason(
                        kind="method", leaf=leaf, bucket="classes", name=qualified,
                        meta=meta, decorator_names=grp["decorators"],
                    )
                    if conv_reason:
                        rep.framework_suppressed_count += 1
                        suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                            mid, qualified, "method", EvidenceCategory.RUNTIME_HOOK,
                            conv_reason, owner_class=class_name,
                            suppression_class="test_framework_convention",
                        ))
                        continue

                hook_reason = _runtime_hook_reason(
                    kind="method", bucket="classes", name=qualified, meta=meta,
                    decorator_names=grp["decorators"],
                )
                if hook_reason:
                    rep.runtime_hook_suppressed_count += 1
                    suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                        mid, qualified, "method", EvidenceCategory.RUNTIME_HOOK,
                        hook_reason, owner_class=class_name,
                        suppression_class="runtime_hook",
                    ))
                    continue

                # PVIZ-050 (PASS-17): non-Python runtime-hook evidence
                # (Java/Kotlin annotations, Rust attributes, TS/JS
                # decorators/accessors), looked up through the SAME exact
                # (language, file, owner_id=class_name, method_name) key
                # method_ownership.py already uses for identity -- never a
                # bare-name join, so an unrelated same-named method on a
                # different class/file can never be credited by this.
                # Python keeps its own unmodified path above; this is a
                # no-op for python (ownership_index has no metadata for it).
                cross_raw, cross_kind = ownership_index.metadata_for(
                    mid_language, mid, class_name, method_name, exact_qualified,
                )
                cross_reason = cross_language_runtime_hook_reason(
                    language=mid_language, metadata_kind=cross_kind, raw_metadata=cross_raw,
                )
                if cross_reason:
                    rep.runtime_hook_suppressed_count += 1
                    suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                        mid, qualified, "method", EvidenceCategory.RUNTIME_HOOK,
                        cross_reason, owner_class=class_name,
                        suppression_class="runtime_hook",
                    ))
                    continue

                reasons: List[str] = []
                qualified_evidence_label: Optional[str] = None
                if qualified in qualified_call_used:
                    reasons.append("resolved-internal-caller-in-call-graph(class-qualified)")
                    qualified_evidence_label = _qualified_call_evidence_label(
                        call_graph_qualified_reason_index.get((mid, qualified), set())
                    )
                elif qualified in possible_callee_index.get(mid, ()):
                    reasons.append("possible-callee-of-unresolved-call-site")
                if class_name in local_class_names and (class_name, method_name) in l2_bound_methods:
                    reasons.append("bound-instance-method-call-in-same-file(l2)")
                if leaf in edge_used or leaf in language_used:
                    reasons.append("referenced-by-dependent-edge-or-language-fact")

                if not reasons and grp["class_lineno"]:
                    body_text = _class_body_text(grp["class_lineno"])
                    # Not restricted to an immediate Call (`self.foo(`): a
                    # bare `self.foo`/`cls.foo` reference - e.g. a Tkinter
                    # `command=self.foo` / `.bind(event, self.foo)` callback
                    # registration, or any other first-class reference to the
                    # bound method - is itself real static evidence of use,
                    # observed as pervasive in this UI-heavy codebase and
                    # otherwise invisible to both call-graph and L2 evidence
                    # (neither models a method passed by reference rather
                    # than called). `\b` anchors the end so "foo" cannot
                    # match inside "self.foo_bar".
                    if body_text and re.search(
                        r"(?:\bself|\bcls|super\(\))\s*\.\s*" + re.escape(leaf) + r"\b",
                        body_text,
                    ):
                        reasons.append("self/cls/super-reference-within-owning-class-source-span")

                if mid == dbg_mod and (qualified == dbg_name or leaf == dbg_name):
                    _println("[DEAD] dbg-canonical-method", mid, qualified, "KEEP" if reasons else "FLAG", reasons)

                if reasons:
                    if "resolved-internal-caller-in-call-graph(class-qualified)" in reasons:
                        rep.call_graph_suppressed_count += 1
                        suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                            mid, qualified, "method", EvidenceCategory.POSITIVE_USE,
                            f"{qualified_evidence_label}: resolved-internal-caller-in-call-graph(class-qualified)",
                            owner_class=class_name,
                            suppression_class=_QUALIFIED_LABEL_TO_SUPPRESSION_CLASS.get(
                                qualified_evidence_label, "direct_qualified_call",
                            ),
                        ))
                    elif reasons == ["possible-callee-of-unresolved-call-site"]:
                        suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                            mid, qualified, "method", EvidenceCategory.POSITIVE_USE,
                            "possible-callee-of-unresolved-call-site: a call site may bind this exact "
                            "declaration but the resolver cannot prove it (unmodeled implicit receiver "
                            "or incomplete supertypes; PVIZ-101/PVIZ-147)",
                            owner_class=class_name,
                            suppression_class="possible_callee",
                        ))
                    continue

                # FW-03: AMBIGUOUS framework registration candidate -> possible credit.
                possible_fw = framework_liveness.possible_reason(method_fw_ids) if method_fw_ids else None
                if possible_fw:
                    suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                        mid, qualified, "method", EvidenceCategory.POSITIVE_USE, possible_fw,
                        owner_class=class_name, suppression_class="possible_framework_registration",
                    ))
                    continue

                # PVIZ-051: when the ownership join has a recorded one-hop
                # supertype relation for this exact owner (class_name), use
                # METHOD-level polymorphic evidence (only the structurally
                # related owner's own method names) instead of the legacy
                # file-level peer_names set, so an unrelated method in the
                # same file is never credited by a same-named method on an
                # unrelated class elsewhere. Falls back to the legacy
                # file-level check when no owner-level relation is known
                # (covers Python, which is intentionally left on its
                # existing behavior, and any file ownership evidence does
                # not yet cover).
                owner_key = owner_relation_keys.get(class_name, class_name)
                if ownership_index.has_ownership_evidence(mid_language) and ownership_index.owner_has_relations(
                    mid_language, owner_key
                ):
                    # Base-name comparison (PASS-26): an override's own
                    # record may or may not carry a signature suffix
                    # depending on whether IT is overloaded in its file;
                    # comparing bases can only add suppression, never a
                    # finding.
                    is_polymorphic = leaf in {
                        signature_base(m)
                        for m in ownership_index.polymorphic_peer_methods(mid_language, owner_key)
                    }
                    poly_reason = (
                        f"method name also declared on a structurally related owner "
                        f"(one-hop extends/implements/trait-impl/receiver relation of "
                        f"'{class_name}', or an ancestor/descendant through a chain of "
                        f"exact relations; method-level ownership evidence, "
                        f"PVIZ-051/PVIZ-146)"
                    )
                else:
                    is_polymorphic = leaf in peer_names
                    poly_reason = (
                        "leaf name also declared (as a function/class/method) in a file "
                        "linked by a statically observed inherit/extends/implements edge "
                        "(possible override or interface implementation; file-level "
                        "ownership evidence only)"
                    )

                # PVIZ-083 (PASS-40): an explicit Kotlin `override` is itself
                # polymorphic evidence for this exact record when no related
                # owner above proved it (external/unresolved/multi-hop
                # parent). The overridden declaration is never credited.
                if not is_polymorphic:
                    override_reason = kotlin_override_polymorphic_reason(
                        kotlin_overrides, mid_language, mid, class_name, method_name,
                    )
                    if override_reason:
                        is_polymorphic, poly_reason = True, override_reason
                # PVIZ-153 (PASS-51): Java `@Override` whose overridden
                # declaration the internal ancestry cannot account for.
                if not is_polymorphic:
                    override_reason = java_override_polymorphic_reason(
                        java_overrides, mid_language, mid, class_name, method_name,
                    )
                    if override_reason:
                        is_polymorphic, poly_reason = True, override_reason

                if is_polymorphic:
                    rep.polymorphic_suppressed_count += 1
                    suppressed_pool.setdefault(rep.module, []).append(SuppressedSymbol(
                        mid, qualified, "method", EvidenceCategory.POLYMORPHIC_USE,
                        poly_reason, owner_class=class_name,
                        suppression_class="polymorphic",
                    ))
                    continue

                _m_file = method_site[0] if method_site is not None else str(meta.get("file") or mid)
                _m_candidates = sum(
                    candidate_callers.get(f"{_m_file}#{spelling}", 0)
                    for spelling in {qualified, "#".join(qualified.rsplit(".", 1))}
                )
                confidence, grade_note = graded_confidence(
                    0.4 if method_test_like else 0.6,
                    private_name=(str(method_name).startswith("_")
                                  and not (str(method_name).startswith("__") and str(method_name).endswith("__"))),
                    parse_ok=str(meta.get("parse_status") or "ok").lower() in ("ok", ""),
                    candidate_callers=_m_candidates,
                    in_dead_module=rep.is_potentially_dead,
                )
                method_reason = (
                    "no call-graph/L2/edge/language-fact/polymorphic evidence found; "
                    "class-scoped source span contains no self/cls/super call to this method" + grade_note
                )
                method_category = EvidenceCategory.NO_USE_EVIDENCE
                if mid_language == "go":
                    go_uncertainty = go_method_uncertainty_reason(leaf, source_text, go_unresolved_names)
                    if go_uncertainty:
                        confidence /= 2
                        method_reason += "; " + go_uncertainty
                    # PVIZ-156 (PASS-53): an exported method on an exported
                    # receiver type is package API (cf. exported functions,
                    # kept via `exports`). It stays a candidate -- interface
                    # satisfaction and stdlib method sets are deliberately
                    # never use evidence -- but at halved confidence and
                    # categorized as EXTERNAL_API_UNCERTAINTY.
                    api_reason = go_exported_method_api_reason(class_name, method_name)
                    if api_reason:
                        confidence /= 2
                        method_reason += "; " + api_reason + ", confidence halved"
                        method_category = EvidenceCategory.EXTERNAL_API_UNCERTAINTY
                rep.unused_methods.append(SymbolUse(
                    mid, qualified, "method",
                    method_site[1] if method_site is not None else grp["lineno"], 0,
                    confidence=confidence,
                    reason=method_reason,
                    evidence_category=method_category,
                    owner_class=class_name,
                    source_file=method_site[0] if method_site is not None else None,
                    source_test_like=method_test_like if go_pkg_test_like is not None else None,
                ))

        # Unused imports are only emitted when an edge provides explicit symbol
        # names.  A lone occurrence normally corresponds to the import clause.
        # Alias/dynamic cases remain deliberately conservative. PVIZ-215
        # (PASS-79): the names are the consumer's explicit import bindings
        # (`_explicit_import_bindings`), never the permissive provider harvest.
        # PVIZ-228 (PASS-89): a Python consumer with binding-level import
        # facts is judged by them alone -- a binding is a candidate only when
        # no load in its lexical scope resolves to it and no re-export /
        # dynamic-scope / string-reference / side-effect rule applies.
        if mid in python_import_facts:
            seen_bindings: Set[Tuple[str, int]] = set()
            for fact in sorted(python_import_facts[mid], key=lambda f: (int(f.get("line") or 0), str(f.get("local")))):
                local, line = str(fact.get("local")), int(fact.get("line") or 0)
                if fact.get("status") != "unused" or (local, line) in seen_bindings:
                    continue
                seen_bindings.add((local, line))
                imported = str(fact.get("imported") or local)
                reason = (
                    f"import binding `{local}`"
                    + (f" (of `{imported}`)" if imported != local else "")
                    + f" has no load in its {fact.get('scope') or 'module'} scope"
                    + (" (TYPE_CHECKING import)" if fact.get("type_checking") else "")
                    + "; not re-exported (__all__/alias/package/in-repo namespace consumer), no "
                    "dynamic-scope access or string reference in the file"
                )
                confidence, category = (0.4 if file_is_test_like else 0.6), EvidenceCategory.NO_USE_EVIDENCE
                if fact.get("scope") == "module" and not file_is_test_like:
                    # A module-scope import is also an attribute of the
                    # module's namespace: in-repo importers are checked
                    # exactly (reexport_consumed), out-of-repo ones are not
                    # modeled (compatibility facades). Cf. the Go
                    # exported-method policy (PVIZ-156).
                    confidence /= 2
                    category = EvidenceCategory.EXTERNAL_API_UNCERTAINTY
                    reason += ("; the name stays an attribute of this module's namespace "
                               "(out-of-repo importers not modeled), confidence halved")
                rep.unused_imports.append(SymbolUse(
                    mid, local, "import", line, 0,
                    confidence=confidence, reason=reason, evidence_category=category,
                ))
        elif source_text is not None:
            for imported_name in sorted(consumer_import_symbols.get(mid, set())):
                leaf = _generic_decl_leaf(imported_name)
                if not leaf or leaf in language_used:
                    continue
                _, import_counts = _node_source_counts(path, meta, scan_root, [leaf])
                if import_counts.get(leaf, 0) == 1:
                    rep.unused_imports.append(
                        SymbolUse(mid, leaf, "import", 0, 0)
                    )

        if source_text is not None and declarations:
            rep.notes.append(
                "local-use fallback=identifier-occurrence; canonical reference facts take precedence"
            )

    for mid, rep in report.modules.items():
        rep.suppressed_samples = stratify_suppressed_samples(
            suppressed_pool.get(mid, []), _MAX_SUPPRESSED_SAMPLES_PER_MODULE,
        )

    report.dead_modules = sorted(
        mid for mid, rep in report.modules.items() if rep.is_potentially_dead
    )
    _println(
        "[DEAD] canonical-language-neutral summary",
        f"modules={len(report.modules)}",
        f"dead_modules={len(report.dead_modules)}",
        f"unused_funcs={sum(len(r.unused_functions) for r in report.modules.values())}",
        f"unused_classes={sum(len(r.unused_classes) for r in report.modules.values())}",
        f"unused_methods={sum(len(r.unused_methods) for r in report.modules.values())}",
        f"unused_vars={sum(len(r.unused_vars) for r in report.modules.values())}",
        f"unused_imports={sum(len(r.unused_imports) for r in report.modules.values())}",
        f"framework_suppressed={sum(r.framework_suppressed_count for r in report.modules.values())}",
        f"call_graph_suppressed={sum(r.call_graph_suppressed_count for r in report.modules.values())}",
        f"runtime_hook_suppressed={sum(r.runtime_hook_suppressed_count for r in report.modules.values())}",
        f"polymorphic_suppressed={sum(r.polymorphic_suppressed_count for r in report.modules.values())}",
    )
    return report
