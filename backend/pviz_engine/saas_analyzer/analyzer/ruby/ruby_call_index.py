# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from analyzer.ruby.parse_ruby.models import RubyAnalysis


class CallEdge(NamedTuple):
    source_file: str         # rel_path of calling file
    source_method: str       # fq_name of calling method, or "<file>" for file-level calls
    target: str              # fq_name of the best candidate (method or constant)
    target_file: Optional[str]   # rel_path of target, if resolved to a file
    confidence: float
    reason: str


_CONSTANT_RECEIVER_KINDS = {"constant", "const", "class", "module"}


def _as_nonempty_str(value: Any) -> str:
    try:
        return str(value or "").strip()
    except Exception:
        return ""


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _looks_like_constant(name: str) -> bool:
    """
    Conservative fallback for older extractor payloads that omit receiver_kind.

    Ruby constants begin with an uppercase character. Namespaced constants retain
    that property in their first segment, for example "Admin::User".
    """
    first = _as_nonempty_str(name).lstrip(":").split("::", 1)[0]
    return bool(first and first[0].isupper())


def _call_identity(
    *,
    caller_fq: str,
    source_file: str,
    call: Mapping[str, Any],
) -> Tuple[str, str, str, str, Tuple[str, ...]]:
    """
    Stable identity for merging aggregate-index and parsed-file call records.
    """
    candidates = tuple(
        sorted(
            {
                _as_nonempty_str(candidate)
                for candidate in (call.get("target_candidates") or ())
                if _as_nonempty_str(candidate)
            }
        )
    )
    return (
        _as_nonempty_str(caller_fq),
        _as_nonempty_str(source_file),
        _as_nonempty_str(call.get("receiver")),
        _as_nonempty_str(call.get("method")),
        candidates,
    )


def _iter_indexed_calls(analysis: RubyAnalysis) -> Iterable[Tuple[str, str, Dict[str, Any]]]:
    """
    Yield calls from the extractor's aggregate CallIndex.

    The index remains the preferred source because it may contain extractor-side
    resolution data not repeated on RubyMethod.calls.
    """
    indexes = analysis.indexes or {}
    calls_index = indexes.get("calls") if isinstance(indexes, dict) else {}
    calls_by_method = (
        calls_index.get("calls_by_method") if isinstance(calls_index, dict) else {}
    )

    if not isinstance(calls_by_method, dict):
        return

    for caller_fq_raw, calls in calls_by_method.items():
        caller_fq = _as_nonempty_str(caller_fq_raw)
        if not isinstance(calls, (list, tuple)):
            continue

        for call in calls:
            if not isinstance(call, Mapping):
                continue
            source_file = _as_nonempty_str(call.get("file"))
            yield caller_fq, source_file, dict(call)


def _ruby_call_to_record(call: Any, *, source_file: str) -> Dict[str, Any]:
    """
    Convert a typed RubyCall to the aggregate-index-compatible shape.
    """
    rec: Dict[str, Any] = {
        "file": source_file,
        "method": _as_nonempty_str(getattr(call, "method", "")),
        "receiver": getattr(call, "receiver", None),
        "receiver_kind": getattr(call, "receiver_kind", None),
        "call_form": getattr(call, "call_form", None),
        "dynamic": bool(getattr(call, "dynamic", False)),
        "target_candidates": list(getattr(call, "target_candidates", None) or ()),
        "confidence": getattr(call, "confidence", None),
        "reason": getattr(call, "reason", None),
    }
    return {key: value for key, value in rec.items() if value is not None}


def _iter_parsed_file_calls(analysis: RubyAnalysis) -> Iterable[Tuple[str, str, Dict[str, Any]]]:
    """
    Yield typed per-method and file-level calls as a fallback/supplement.

    This keeps edge construction resilient when indexes.calls.calls_by_method is
    absent or incomplete. File-level calls include class-body DSL/configuration
    calls when the extractor emits them.
    """
    for rel_raw, parsed_file in (analysis.files or {}).items():
        rel = _as_nonempty_str(rel_raw)
        if not rel:
            continue

        for method in getattr(parsed_file, "methods", None) or ():
            caller_fq = (
                _as_nonempty_str(getattr(method, "fq_name", None))
                or _as_nonempty_str(getattr(method, "name", None))
            )
            if not caller_fq:
                continue

            for call in getattr(method, "calls", None) or ():
                record = _ruby_call_to_record(call, source_file=rel)
                if record.get("method"):
                    yield caller_fq, rel, record

        for call in getattr(parsed_file, "calls", None) or ():
            record = _ruby_call_to_record(call, source_file=rel)
            if record.get("method"):
                yield "<file>", rel, record


def _build_method_lookup(
    *,
    analysis: RubyAnalysis,
    method_fq_to_file: Mapping[str, str],
) -> Dict[str, Tuple[str, ...]]:
    """
    Create an exact method-target lookup without treating class constants as
    methods: fq -> every declaring file, sorted.

    PVIZ-140 (PASS-42): a reopened owner can declare the same fq in several
    files. All declarers are kept (aggregate index entries, typed parsed
    files and the passed-in mapping are unioned), so no caller ever depends
    on which declaration happened to be seen first.
    """
    found: Dict[str, Set[str]] = {}

    indexes = analysis.indexes or {}
    method_index = indexes.get("methods") if isinstance(indexes, dict) else {}
    declared = method_index.get("declared") if isinstance(method_index, dict) else {}

    if isinstance(declared, dict):
        for fq_raw, entries in declared.items():
            fq = _as_nonempty_str(fq_raw)
            if not fq or not isinstance(entries, (list, tuple)):
                continue
            for entry in entries:
                if not isinstance(entry, Mapping):
                    continue
                file_path = _as_nonempty_str(entry.get("file"))
                if file_path:
                    found.setdefault(fq, set()).add(file_path)

    for fq, files in build_method_fq_to_files(analysis).items():
        found.setdefault(fq, set()).update(files)

    for fq_raw, file_raw in (method_fq_to_file or {}).items():
        fq = _as_nonempty_str(fq_raw)
        file_path = _as_nonempty_str(file_raw)
        if fq and file_path:
            found.setdefault(fq, set()).add(file_path)

    return {fq: tuple(sorted(files)) for fq, files in found.items()}


def build_method_declarers(
    *,
    analysis: RubyAnalysis,
    method_fq_to_file: Mapping[str, str],
) -> Dict[str, Tuple[str, ...]]:
    """Public view of the exact method fq -> declaring files lookup used by
    `build_call_edges` (PVIZ-140)."""
    return _build_method_lookup(analysis=analysis, method_fq_to_file=method_fq_to_file)


def _build_constant_candidates(
    *,
    constant_fq_to_file: Optional[Mapping[str, str]],
    constant_fq_to_files: Optional[Mapping[str, Sequence[str]]],
    compatibility_lookup: Mapping[str, str],
) -> Dict[str, Tuple[str, ...]]:
    """
    Build exact constant -> candidate-file lookup.

    `constant_fq_to_files` is authoritative because Ruby modules/classes may be
    reopened. The one-to-one mapping remains supported for callers that have not
    yet adopted candidate-aware FolderIndex tables.

    The compatibility lookup allows the current artifact builder to continue
    passing its older mixed map until it is revised to provide a separate constant
    mapping. It is used only for an exact constant-receiver fallback.
    """
    values: Dict[str, Set[str]] = {}

    def add(constant_raw: Any, files: Any) -> None:
        constant = _as_nonempty_str(constant_raw)
        if not constant:
            return

        if isinstance(files, str):
            candidates = (files,)
        elif isinstance(files, (list, tuple, set, frozenset)):
            candidates = files
        else:
            candidates = ()

        bucket = values.setdefault(constant, set())
        for file_raw in candidates:
            file_path = _as_nonempty_str(file_raw)
            if file_path:
                bucket.add(file_path)

    for constant, files in (constant_fq_to_files or {}).items():
        add(constant, files)

    for constant, file_path in (constant_fq_to_file or {}).items():
        add(constant, file_path)

    # Compatibility only: this supports the current artifact builder's historical
    # `method_fq_to_file` + declaration-map merge. Do not use it for candidates
    # that are not syntactically Ruby constants.
    for constant, file_path in (compatibility_lookup or {}).items():
        if _looks_like_constant(_as_nonempty_str(constant)):
            add(constant, file_path)

    return {
        constant: tuple(sorted(files))
        for constant, files in values.items()
        if files
    }


def _resolve_constant_receiver(
    *,
    call: Mapping[str, Any],
    constant_candidates: Mapping[str, Sequence[str]],
) -> Tuple[str, Optional[str], float, str]:
    """
    Resolve an explicit Ruby constant receiver to one unique internal file.

    Returns an empty target when the receiver is absent, not a constant, or
    ambiguous. The caller must not emit a confident edge for reopened/ambiguous
    constant ownership.
    """
    receiver = _as_nonempty_str(call.get("receiver"))
    receiver_kind = _as_nonempty_str(call.get("receiver_kind")).lower()

    if not receiver:
        return "", None, 0.0, ""

    if receiver_kind and receiver_kind not in _CONSTANT_RECEIVER_KINDS:
        return "", None, 0.0, ""

    if not receiver_kind and not _looks_like_constant(receiver):
        return "", None, 0.0, ""

    candidates = tuple(constant_candidates.get(receiver, ()) or ())
    if len(candidates) != 1:
        return "", None, 0.0, ""

    method = _as_nonempty_str(call.get("method"))
    label = f"{receiver}.{method}" if method else receiver
    return receiver, candidates[0], 0.95, f"ruby_constant_receiver_exact:{label}"


def _unique_declaring_file(method_lookup: Mapping[str, Sequence[str]], caller_fq: str) -> str:
    """PVIZ-176 (PASS-66): the caller's file for a call record without its
    own `file`. `method_lookup` maps fq -> every declaring file (PVIZ-140),
    so only a caller declared in exactly ONE file names a file; a reopened
    (several files) or unknown caller yields "" and the record is dropped,
    never a stringified tuple of files."""
    files = method_lookup.get(_as_nonempty_str(caller_fq), ()) or ()
    if isinstance(files, str):
        return files
    return _as_nonempty_str(files[0]) if len(files) == 1 else ""


def build_call_edges(
    *,
    analysis: RubyAnalysis,
    method_fq_to_file: Dict[str, str],
    constant_fq_to_file: Optional[Dict[str, str]] = None,
    constant_fq_to_files: Optional[Dict[str, Sequence[str]]] = None,
    min_confidence: float = 0.6,
    per_caller: bool = False,
) -> List[CallEdge]:
    """
    Project Ruby call evidence into cross-file CallEdges.

    Resolution order:
      1. Exact extractor-provided target candidates resolved as methods.
      2. Exact internal constant receiver fallback, e.g. `Agent.find(...)`
         resolves `Agent` to its uniquely declaring internal file.

    Aggregate `indexes.calls.calls_by_method` remains preferred, but typed
    RubyParsedFile.methods[].calls and RubyParsedFile.calls supplement it so
    edge production does not silently depend on a complete aggregate index.

    Dynamic calls are excluded. Ambiguous constant ownership never emits a
    high-confidence edge.

    A method fq declared in several files (reopened owner) yields one edge
    per declaring file other than the caller's, never an arbitrary first
    declarer (PVIZ-140); the function-level call graph turns such edges
    into an explicit AMBIGUOUS record.

    `per_caller=False` (file graph) keeps one edge per (source file, target
    file, target). `per_caller=True` (function-level call graph, PVIZ-139)
    keeps one edge per calling method, so a second caller of the same
    target is not folded into the first caller's edge.
    """
    method_lookup = _build_method_lookup(
        analysis=analysis,
        method_fq_to_file=method_fq_to_file,
    )
    constant_candidates = _build_constant_candidates(
        constant_fq_to_file=constant_fq_to_file,
        constant_fq_to_files=constant_fq_to_files,
        compatibility_lookup=method_fq_to_file,
    )

    records: List[Tuple[str, str, Dict[str, Any]]] = []
    seen_records: Set[Tuple[str, str, str, str, Tuple[str, ...]]] = set()

    for caller_fq, indexed_source_file, call in _iter_indexed_calls(analysis):
        source_file = indexed_source_file or _unique_declaring_file(method_lookup, caller_fq)
        identity = _call_identity(
            caller_fq=caller_fq,
            source_file=source_file,
            call=call,
        )
        if identity in seen_records:
            continue
        seen_records.add(identity)
        records.append((caller_fq, source_file, call))

    for caller_fq, parsed_source_file, call in _iter_parsed_file_calls(analysis):
        source_file = parsed_source_file or _unique_declaring_file(method_lookup, caller_fq)
        identity = _call_identity(
            caller_fq=caller_fq,
            source_file=source_file,
            call=call,
        )
        if identity in seen_records:
            continue
        seen_records.add(identity)
        records.append((caller_fq, source_file, call))

    edges: List[CallEdge] = []
    seen_edges: Set[Tuple[str, ...]] = set()

    def _edge_key(source_file: str, target_file: str, target: str, caller_fq: str) -> Tuple[str, ...]:
        if per_caller:
            return (source_file, target_file, target, _as_nonempty_str(caller_fq) or "<file>")
        return (source_file, target_file, target)

    def _record_source_file(call: Mapping[str, Any], caller_file: str) -> str:
        return _as_nonempty_str(call.get("file")) or _as_nonempty_str(caller_file)

    def _call_site(caller_fq: str, source_file: str, call: Mapping[str, Any]) -> Tuple[str, str, str, str]:
        return (
            _as_nonempty_str(caller_fq) or "<file>",
            source_file,
            _as_nonempty_str(call.get("receiver")),
            _as_nonempty_str(call.get("method")),
        )

    # PVIZ-149 (PASS-54): the aggregate-index copy and the typed parsed-file
    # copy of one call site can differ only in target_candidates, so both
    # survive the record merge above. A site that resolved an exact method
    # target in ANY of its records gets no constant-receiver fallback record
    # (which would name the class beside the exact method). Computed up front
    # so the result does not depend on record order.
    exact_method_sites: Set[Tuple[str, str, str, str]] = set()
    for caller_fq, caller_file, call in records:
        source_file = _record_source_file(call, caller_file)
        if not source_file or bool(call.get("dynamic")):
            continue
        if _as_float(call.get("confidence")) < min_confidence:
            continue
        for candidate_raw in call.get("target_candidates") or ():
            candidate = _as_nonempty_str(candidate_raw)
            if candidate and any(f != source_file for f in method_lookup.get(candidate, ())):
                exact_method_sites.add(_call_site(caller_fq, source_file, call))
                break

    for caller_fq, caller_file, call in records:
        source_file = _record_source_file(call, caller_file)
        if not source_file or bool(call.get("dynamic")):
            continue

        raw_confidence = _as_float(call.get("confidence"))
        reason = _as_nonempty_str(call.get("reason"))
        emitted_candidate = False

        for candidate_raw in call.get("target_candidates") or ():
            candidate = _as_nonempty_str(candidate_raw)
            if not candidate:
                continue

            if raw_confidence < min_confidence:
                continue

            for target_file in method_lookup.get(candidate, ()):
                if target_file == source_file:
                    continue

                key = _edge_key(source_file, target_file, candidate, caller_fq)
                if key in seen_edges:
                    continue
                seen_edges.add(key)

                edges.append(
                    CallEdge(
                        source_file=source_file,
                        source_method=_as_nonempty_str(caller_fq) or "<file>",
                        target=candidate,
                        target_file=target_file,
                        confidence=raw_confidence,
                        reason=reason or "ruby_call_target_candidate",
                    )
                )
                emitted_candidate = True

        # A direct constant receiver is independently strong static evidence,
        # but only used when no stronger exact method target was resolved
        # for this call site by this or another record of it.
        if emitted_candidate or _call_site(caller_fq, source_file, call) in exact_method_sites:
            continue

        target, target_file, derived_confidence, derived_reason = _resolve_constant_receiver(
            call=call,
            constant_candidates=constant_candidates,
        )
        confidence = max(raw_confidence, derived_confidence)

        if not target_file or target_file == source_file or confidence < min_confidence:
            continue

        key = _edge_key(source_file, target_file, target, caller_fq)
        if key in seen_edges:
            continue
        seen_edges.add(key)

        edges.append(
            CallEdge(
                source_file=source_file,
                source_method=_as_nonempty_str(caller_fq) or "<file>",
                target=target,
                target_file=target_file,
                confidence=confidence,
                reason=derived_reason,
            )
        )

    return sorted(
        edges,
        key=lambda edge: (
            edge.source_file,
            edge.target_file or "",
            edge.target,
            edge.source_method,
        ),
    )


def build_method_fq_to_files(analysis: RubyAnalysis) -> Dict[str, Tuple[str, ...]]:
    """
    Fully-qualified method name -> every declaring rel_path, sorted
    (PVIZ-140: independent of file iteration order).
    """
    found: Dict[str, Set[str]] = {}
    for rel, parsed_file in (analysis.files or {}).items():
        rel_path = _as_nonempty_str(rel)
        if not rel_path:
            continue

        for method in getattr(parsed_file, "methods", None) or ():
            fq = (
                _as_nonempty_str(getattr(method, "fq_name", None))
                or _as_nonempty_str(getattr(method, "name", None))
            )
            if fq:
                found.setdefault(fq, set()).add(rel_path)

    return {fq: tuple(sorted(files)) for fq, files in found.items()}


def build_method_fq_to_file(analysis: RubyAnalysis) -> Dict[str, str]:
    """
    Build a fully-qualified method-name -> rel_path mapping from parsed files.

    The mapping intentionally contains methods only; constant ownership belongs
    in the dedicated constant lookup passed to `build_call_edges`.

    For an fq declared in several files this keeps the lexicographically
    first declarer, so the result does not depend on file order (PVIZ-140).
    Consumers that must not pick one declarer use `build_method_fq_to_files`.
    """
    return {fq: files[0] for fq, files in build_method_fq_to_files(analysis).items()}
