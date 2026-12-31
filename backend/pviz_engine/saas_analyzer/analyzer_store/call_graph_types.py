# SPDX-License-Identifier: AGPL-3.0-only
# analyzer_store/call_graph_types.py
"""
Canonical, language-neutral function-level call-graph contract (PVIZ-005).

This module defines the single shared representation that every per-language
resolver (Python, Ruby, Rust, ...) must emit into its own
`call_graph_<language>.json` artifact. The bundle-time merger in
`i_o/export_llm_json/builders_call_graph.py` reads these artifacts and
produces the canonical `call_graph` bundle section.

Design decisions (see CALL_GRAPH_ARCHITECTURE.md for the full rationale):

  - This is a SEPARATE contract from the existing file-level `Edge`/`EdgePayload`
    model (contracts/types.py, analyzer/analyzer_types.py). Canonical graph
    nodes remain file-level; function-level calls are not inserted as new
    graph nodes. This avoids breaking existing slicer/bundle consumers that
    assume NodeId == repo-relative file path.
  - Only CallStatus.RESOLVED_INTERNAL records are authoritative internal
    call-graph edges. UNRESOLVED / AMBIGUOUS / EXTERNAL records are
    diagnostic-only and must never be treated as confirmed edges.
  - Symbol identity is deterministic and collision-resistant: it is built
    from (file_id, enclosing type/impl/module chain, name), never from a
    bare source line number.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Dict, List, Optional


class CallStatus(str, Enum):
    """Resolution status for a single call site."""

    RESOLVED_INTERNAL = "RESOLVED_INTERNAL"
    UNRESOLVED = "UNRESOLVED"
    AMBIGUOUS = "AMBIGUOUS"
    EXTERNAL = "EXTERNAL"
    # Accuracy overhaul (owner decision 2026-12-10): the callee is decided at run time and the source cannot name it --
    # a call of a function VALUE (a callback parameter, a function-typed field, a container element, a call's result,
    # a local holding one of those) or of a name computed at run time (reflection, `send`, `getattr`, `$obj->$m()`).
    # Not an analyzer gap, so not UNRESOLVED; never an edge. A call through a polymorphic receiver (interface /
    # virtual method) is NOT dynamic: its candidates are enumerable (AMBIGUOUS, or an edge to the declaration).
    DYNAMIC = "DYNAMIC"
    # Accuracy overhaul (owner decision 2026-12-12; C / C++): an invocation of a function-like `#define` of the repository.
    # A macro is expanded in place by the preprocessor, so there is no function to resolve it to and it is neither an
    # analyzer gap (UNRESOLVED) nor decided at run time (DYNAMIC): its expansion is fixed at compile time and simply not
    # analyzed. Never an edge; counted against coverage, left out of the resolution rate (like DYNAMIC). `macro_kind`
    # says whether the macro's body calls functions itself (the blind spot) or not.
    MACRO = "MACRO"


# What a MACRO row's macro expands to (`ResolvedCall.macro_kind`), a closed vocabulary.
MACRO_KINDS = (
    "plain",        # the body has no function call: constants, casts, field access, control flow (`container_of`-style)
    "hides_calls",  # the body calls functions (`ASSERT_EQ`, `uv__stream_fd`): those calls are not seen from the invocation site
)

# Where a DYNAMIC call's function value comes from (`ResolvedCall.dynamic_kind`), a closed vocabulary.
DYNAMIC_KINDS = (
    "parameter",      # a parameter of the enclosing function: `cb()`, `next()`, `apply(x)`
    "field",          # a function-typed field / property / stored callable: `c.RunE(..)`, `self.func(..)`, an event
    "container",      # an element of a map / list / dict: `handlers[name](..)`, `registry.get(k)(..)`
    "call_result",    # the value a call returns: `self.ensure_sync(h)(e)`, `make()()`
    "local_value",    # a local bound to one of the above (not to a known function)
    "computed_name",  # a name computed at run time: `getattr(o, n)()`, `send(m)`, `$obj->$m()`, reflection
    "value",          # a function value whose origin the extractor does not report (a C function pointer, PHP `$f()`)
)


def make_symbol_id(
    file_id: str,
    *,
    qualifier_chain: Optional[List[str]] = None,
    name: str,
) -> str:
    """
    Build a deterministic, collision-resistant symbol identity.

    Shape: "<file_id>#<Qualifier1>.<Qualifier2>....<name>"

    - file_id anchors the symbol to a specific module/file (never ambiguous
      across files with the same function name).
    - qualifier_chain carries enclosing class/impl/module/namespace context
      so overload-capable / same-name-different-class methods stay distinct.
    - name is the bare function/method name.

    Line numbers are intentionally never part of this identity: they shift
    on every unrelated edit and would make the identity non-durable.
    """
    qc = ".".join(q for q in (qualifier_chain or []) if q)
    qualified = f"{qc}.{name}" if qc else name
    return f"{file_id}#{qualified}"


# PVIZ-113 (PASS-64): TS/JS static members are a separate namespace from
# same-named instance members (`static load()` vs `load()` on one class), so
# their durable identity carries this segment: `<file>#C.<static>.load`.
# Instance members keep `<file>#C.load`.
TS_JS_STATIC_SEGMENT = "<static>"


def ts_js_member_name(owner: str, name: str, is_static: bool) -> str:
    """Owner-qualified TS/JS member name (the part after '#' of its symbol
    id) -- the single spelling extraction, call resolution, producers and
    method ownership all use."""
    return f"{owner}.{TS_JS_STATIC_SEGMENT}.{name}" if is_static else f"{owner}.{name}"


@dataclass
class ResolvedCall:
    """
    One canonical call-site record.

    Required fields (per PASS-7 contract, section 2):
      caller_file, caller_symbol, callee_file, callee_symbol,
      language, confidence, reason, status

    callee_file / callee_symbol are None unless status == RESOLVED_INTERNAL.
    """

    language: str
    caller_file: str
    caller_symbol: str
    status: str  # CallStatus value
    confidence: float
    reason: str

    callee_file: Optional[str] = None
    callee_symbol: Optional[str] = None

    # Optional-but-retained evidence
    line: Optional[int] = None
    call_expr: Optional[str] = None
    receiver: Optional[str] = None
    callee_name: Optional[str] = None  # unresolved/ambiguous bare callee text

    # PVIZ-068 (PASS-20): the literal dict key that carried the receiver's
    # value provenance through a container step, when the call's `reason`
    # is one of the python_*_receiver_call container/parameter-flow kinds
    # below. None for every other reason (including the pre-existing
    # factory/fixture/direct-construction receiver reasons).
    container_key: Optional[str] = None

    # PVIZ-077 (PASS-31): for an interface-dispatch call site (Go
    # `go_interface_method_dispatch`), the package-qualified identity of the
    # interface the call dispatches through. Never a callee: AMBIGUOUS calls
    # carry no callee_file/callee_symbol. None for every other reason.
    dispatch_owner: Optional[str] = None

    # PVIZ-101 / PVIZ-147 (PASS-50): for an UNRESOLVED/AMBIGUOUS call site
    # whose callee is one of a known set of exact internal declarations
    # (but which one -- or whether an unmodeled receiver wins -- cannot be
    # proven), those declarations' symbol ids, sorted. Never an edge:
    # analyzer/dead_code.py only uses them to avoid a "never called"
    # finding. None for every other record.
    possible_callee_symbols: Optional[List[str]] = None

    # PVIZ-045 (PASS-58): when caller_symbol is a synthetic closure identity
    # (Go function literal: `<file>#[Recv.]Func.<closure#N>[.<closure#M>...]`),
    # the symbol id of the enclosing named function/method. None otherwise.
    caller_enclosing_symbol: Optional[str] = None

    # PVIZ-079 (PASS-63, Go): for an EXTERNAL call whose callee declaration
    # outside the scanned tree is proven by the offline external-symbol
    # provider, its canonical identity in go/types FullName spelling
    # (`(*go/token.FileSet).Position`, `(go/token.Pos).IsValid`,
    # `strings.Split`) and the provider source it came from ("goroot" |
    # "vendor" | "module_cache"). Never a callee_file/edge. None otherwise.
    external_symbol: Optional[str] = None
    external_source: Optional[str] = None

    # PVIZ-191 (PASS-74, Java): when caller_symbol / callee_symbol is a
    # signature-qualified overload identity (`<file>#p.C.m(String)`), the
    # pre-PASS-74 per-(owner, name) id (`<file>#p.C.m`) that every overload
    # of that name shared. A join alias only, never a distinct callee.
    # None whenever the two ids are equal.
    caller_legacy_symbol: Optional[str] = None
    callee_legacy_symbol: Optional[str] = None

    # Finding M18 (owner decision 2026-11-12): for an UNRESOLVED member call on a receiver of unknown type,
    # the ONE declaration of the repository that carries the called name, and why it is offered
    # (analyzer_store/candidate_edges.py). A candidate, never an edge: status, reason, callee_file and
    # callee_symbol are unchanged, and the bundle lists candidates apart (`call_graph.candidate_edges`).
    # None for every other record.
    candidate_callee_file: Optional[str] = None
    candidate_callee_symbol: Optional[str] = None
    candidate_basis: Optional[str] = None

    # Accuracy overhaul: for a DYNAMIC call, where the called function value comes from (one of DYNAMIC_KINDS).
    # None for every other record.
    dynamic_kind: Optional[str] = None
    # Accuracy overhaul (2026-12-12): for a MACRO call, one of MACRO_KINDS. None for every other record.
    macro_kind: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        return {k: v for k, v in d.items() if v is not None}


@dataclass
class CallGraphArtifact:
    """
    Per-language on-disk artifact shape (`call_graph_<language>.json`).
    """

    schema_version: str
    language: str
    calls: List[ResolvedCall] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "language": self.language,
            "calls": [c.to_dict() for c in self.calls],
            "meta": dict(self.meta),
        }


CALL_GRAPH_SCHEMA_VERSION = "call_graph@v1"
