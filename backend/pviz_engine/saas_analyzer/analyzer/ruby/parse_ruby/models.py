# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------

def _dict(v: Any) -> Dict[str, Any]:
    return dict(v) if isinstance(v, Mapping) else {}


def _list(v: Any) -> List[Any]:
    return list(v) if isinstance(v, list) else []


def _list_of_dicts(v: Any) -> List[Dict[str, Any]]:
    return [dict(x) for x in _list(v) if isinstance(x, Mapping)]


def _str(v: Any, default: str = "") -> str:
    if v is None:
        return default
    return str(v)


def _str_or_none(v: Any) -> Optional[str]:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def _bool(v: Any, default: bool = False) -> bool:
    if v is None:
        return default
    return bool(v)


def _int_or_none(v: Any) -> Optional[int]:
    if v is None:
        return None
    try:
        return int(v)
    except Exception:
        return None


def _float_or_none(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except Exception:
        return None


def _str_list(v: Any) -> List[str]:
    return [str(x).strip() for x in _list(v) if str(x).strip()]


# ---------------------------------------------------------------------------
# Parser request
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RubyAnalysisRequest:
    repo_root: Path
    files: List[str]
    rails_mode: str = "auto"
    include_constant_refs: bool = True
    include_method_calls: bool = True
    include_rails_dsl: bool = True
    include_bundler_index: bool = True
    include_dynamic_require_facts: bool = True
    max_bytes_per_file: int = 200_000_000

    def to_json_obj(self) -> Dict[str, Any]:
        return {
            "schema_version": "ruby_analysis_request@v1",
            "repo_root": str(self.repo_root),
            "files": list(self.files),
            "options": {
                "rails_mode": self.rails_mode,
                "include_constant_refs": bool(self.include_constant_refs),
                "include_method_calls": bool(self.include_method_calls),
                "include_rails_dsl": bool(self.include_rails_dsl),
                "include_bundler_index": bool(self.include_bundler_index),
                "include_dynamic_require_facts": bool(self.include_dynamic_require_facts),
                "max_bytes_per_file": int(self.max_bytes_per_file),
            },
        }


# ---------------------------------------------------------------------------
# Parser result models
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RubyLoc:
    line: Optional[int] = None
    col: Optional[int] = None
    end_line: Optional[int] = None
    end_col: Optional[int] = None

    @staticmethod
    def from_json(data: Any) -> "RubyLoc":
        d = _dict(data)
        return RubyLoc(
            line=_int_or_none(d.get("line")),
            col=_int_or_none(d.get("col")),
            end_line=_int_or_none(d.get("end_line")),
            end_col=_int_or_none(d.get("end_col")),
        )


@dataclass(frozen=True)
class RubyRequire:
    kind: str
    spec: Optional[str] = None
    symbol: Optional[str] = None
    raw: Optional[str] = None
    dynamic: bool = False
    loc: RubyLoc = field(default_factory=RubyLoc)

    @staticmethod
    def from_json(data: Mapping[str, Any]) -> "RubyRequire":
        return RubyRequire(
            kind=_str(data.get("kind"), "unknown").strip() or "unknown",
            spec=_str_or_none(data.get("spec")),
            symbol=_str_or_none(data.get("symbol")),
            raw=_str_or_none(data.get("raw")),
            dynamic=_bool(data.get("dynamic"), False),
            loc=RubyLoc.from_json(data.get("loc")),
        )


@dataclass(frozen=True)
class RubyDeclaration:
    kind: str
    name: str
    fq_name: Optional[str] = None
    owner: Optional[str] = None
    superclass: Optional[str] = None
    visibility: Optional[str] = None
    includes: List[str] = field(default_factory=list)
    extends: List[str] = field(default_factory=list)
    prepends: List[str] = field(default_factory=list)
    loc: RubyLoc = field(default_factory=RubyLoc)

    @staticmethod
    def from_json(data: Mapping[str, Any]) -> "RubyDeclaration":
        return RubyDeclaration(
            kind=_str(data.get("kind"), "unknown").strip() or "unknown",
            name=_str(data.get("name")).strip(),
            fq_name=_str_or_none(data.get("fq_name")),
            owner=_str_or_none(data.get("owner")),
            superclass=_str_or_none(data.get("superclass")),
            visibility=_str_or_none(data.get("visibility")),
            includes=_str_list(data.get("includes")),
            extends=_str_list(data.get("extends")),
            prepends=_str_list(data.get("prepends")),
            loc=RubyLoc.from_json(data.get("loc")),
        )


@dataclass(frozen=True)
class RubyCall:
    method: str
    receiver: Optional[str] = None
    receiver_kind: Optional[str] = None
    call_form: Optional[str] = None
    dynamic: bool = False
    target_candidates: List[str] = field(default_factory=list)
    confidence: Optional[float] = None
    reason: Optional[str] = None
    loc: RubyLoc = field(default_factory=RubyLoc)
    # PVIZ-040 (PASS-39): the call sits in a block/nested scope where `self`
    # may not be the enclosing method's owner (instance_eval-style blocks,
    # define_method bodies, nested def/class).
    self_rebound: bool = False
    # PVIZ-178 (PASS-56): the receiver is a direct construction --
    # `Const.new(...)` gives the constant path as written (`::A::B` when
    # root-anchored), bare/`self.new(...)` gives "self". None otherwise.
    receiver_constructed: Optional[str] = None
    # 2026-12-03 (review): the receiver is a root-anchored constant (`::Worker`); `receiver` does not keep the `::`
    receiver_absolute: bool = False
    # Phase 7 (cross-talk clients): the readable arguments of a call named like an HTTP request
    # (HttpClientExtractor.payload: {"args": [text|None, ..], "kw": {"url": .., "method": ..}}); None otherwise.
    http: Optional[Dict[str, Any]] = None
    # Phase 7: the literal name of `ENV["X"]` / `ENV.fetch("X")`; None otherwise.
    env: Optional[str] = None

    @staticmethod
    def from_json(data: Mapping[str, Any]) -> "RubyCall":
        return RubyCall(
            method=_str(data.get("method")).strip(),
            receiver=_str_or_none(data.get("receiver")),
            receiver_kind=_str_or_none(data.get("receiver_kind")),
            call_form=_str_or_none(data.get("call_form")),
            dynamic=_bool(data.get("dynamic"), False),
            target_candidates=_str_list(data.get("target_candidates")),
            confidence=_float_or_none(data.get("confidence")),
            reason=_str_or_none(data.get("reason")),
            loc=RubyLoc.from_json(data.get("loc")),
            self_rebound=_bool(data.get("self_rebound"), False),
            receiver_constructed=_str_or_none(data.get("receiver_constructed")),
            receiver_absolute=_bool(data.get("receiver_absolute"), False),
            http=dict(data["http"]) if isinstance(data.get("http"), Mapping) else None,
            env=_str_or_none(data.get("env")),
        )


@dataclass(frozen=True)
class RubyReceiverBindRef:
    """PVIZ-071 (PASS-21): bounded local receiver-binding evidence. See
    ReceiverBindExtractor's doc comment for the exact (agree-or-drop)
    rules. `producer_receiver`/`producer_method` describe how the
    PRODUCER call itself was invoked (None for a bare call, else the
    qualifying constant name) -- resolved through the identical bare-call/
    constant-receiver cascade `ruby_call_index.py` already builds."""

    receiver_name: str
    method: str
    producer_method: str
    producer_receiver: Optional[str] = None
    line: Optional[int] = None
    # accuracy overhaul (Ruby local typing): the plain calls between the producer's constant and its last call
    # (`Const.where(..).order(..).first` -> ("where", "order")); for producer_method "__element__" (a block parameter of an
    # iterator) they end with the iterator's own name.
    producer_chain: tuple = ()
    # the other producers every write of the name agrees on (each {"receiver", "method", "chain"?}); the resolver checks they are one class
    producer_alts: tuple = ()

    @staticmethod
    def from_json(data: Mapping[str, Any]) -> "RubyReceiverBindRef":
        chain = data.get("producer_chain")
        return RubyReceiverBindRef(
            receiver_name=_str(data.get("receiver_name")).strip(),
            method=_str(data.get("method")).strip(),
            producer_method=_str(data.get("producer_method")).strip(),
            producer_receiver=_str_or_none(data.get("producer_receiver")),
            line=_int_or_none(data.get("line")),
            producer_chain=tuple(str(x) for x in chain) if isinstance(chain, list) else (),
            producer_alts=tuple(dict(a) for a in (data.get("producer_alts") or ()) if isinstance(a, Mapping)),
        )


@dataclass(frozen=True)
class RubyMethod:
    name: str
    fq_name: Optional[str] = None
    owner: Optional[str] = None
    kind: str = "instance_method"
    visibility: str = "public"
    calls: List[RubyCall] = field(default_factory=list)
    # PVIZ-040 (PASS-39): Prism lexical method context -- "instance",
    # "singleton", "foreign" (def on another object) or "toplevel". None for
    # pre-PASS-39 payloads, whose `def self.x` was reported as an instance
    # method.
    owner_context: Optional[str] = None
    loc: RubyLoc = field(default_factory=RubyLoc)
    # PVIZ-067 (PASS-19): structurally-proven factory/producer evidence --
    # {"type_simple": ..., "evidence_kind": ...}, (PVIZ-207, PASS-75)
    # {"evidence_kind": "producer_chain", "value_sites": [...]}, or None. See
    # ProducerExtractor's doc comment for the exact (bounded, agree-or-drop)
    # classification rule.
    producer: Optional[Mapping[str, Any]] = None
    # PVIZ-071 (PASS-21): bounded local receiver-binding evidence.
    receiver_binds: List[RubyReceiverBindRef] = field(default_factory=list)
    # accuracy overhaul (Ruby local typing): when every value the method can return is one producer ({"receiver", "method", "chain"?}:
    # `Story.where(..).first`, or a local the method types that way, nil allowed), that producer; None otherwise.
    returns: Optional[Mapping[str, Any]] = None
    # PVIZ-223 (PASS-83): the def's lexical nesting as written (Ruby's
    # `Module.nesting`, innermost first); () for older payloads / top level.
    lexical_nesting: Tuple[str, ...] = ()
    # PVIZ-223 (PASS-83): locations of the def's own `super` sites
    # (CallExtractor.extract_super_sites); never part of `calls`.
    super_calls: List[RubyLoc] = field(default_factory=list)

    @staticmethod
    def from_json(data: Mapping[str, Any]) -> "RubyMethod":
        producer_raw = data.get("producer")
        producer = None
        if isinstance(producer_raw, Mapping):
            # PVIZ-222 (PASS-93): `kernel_loop` hints are kept only when the
            # repository defines no `loop` method (ruby_producer_guards).
            type_simple = _str_or_none(producer_raw.get("type_simple"))
            evidence_kind = _str_or_none(producer_raw.get("evidence_kind"))
            if type_simple and evidence_kind:
                producer = {"type_simple": type_simple, "evidence_kind": evidence_kind}
                # PVIZ-222 (PASS-93): guarded `@x ||=` tails (checked by
                # ruby_producer_guards before any consumer sees them).
                guards = [g for g in _str_list(producer_raw.get("ivar_guard")) if g.startswith("@")]
                if guards:
                    producer["ivar_guard"] = guards
            elif evidence_kind == "producer_chain":
                # PVIZ-207 (PASS-75): value sites, resolved by
                # ruby_call_graph's bounded chain resolver.
                sites = []
                for site in _list_of_dicts(producer_raw.get("value_sites")):
                    kind = _str(site.get("kind")).strip()
                    if kind == "new" and _str_or_none(site.get("type_simple")):
                        sites.append({"kind": "new", "type_simple": _str(site.get("type_simple")).strip()})
                    elif kind == "call" and _str(site.get("method")).strip():
                        sites.append({
                            "kind": "call", "receiver": _str_or_none(site.get("receiver")),
                            "method": _str(site.get("method")).strip(),
                        })
                    else:
                        sites = []
                        break
                if sites:
                    producer = {"evidence_kind": evidence_kind, "value_sites": sites}
                    if producer_raw.get("ivar_guard"):
                        producer = None  # guarded chains are never evidence
            if producer is not None and producer_raw.get("kernel_loop"):
                producer["kernel_loop"] = True
        return RubyMethod(
            name=_str(data.get("name")).strip(),
            fq_name=_str_or_none(data.get("fq_name")),
            owner=_str_or_none(data.get("owner")),
            kind=_str(data.get("kind"), "instance_method").strip() or "instance_method",
            visibility=_str(data.get("visibility"), "public").strip() or "public",
            owner_context=_str_or_none(data.get("owner_context")),
            calls=[
                RubyCall.from_json(d)
                for d in _list_of_dicts(data.get("calls"))
                if _str(d.get("method")).strip()
            ],
            loc=RubyLoc.from_json(data.get("loc")),
            producer=producer,
            receiver_binds=[
                RubyReceiverBindRef.from_json(d)
                for d in _list_of_dicts(data.get("receiver_binds"))
                if _str(d.get("receiver_name")).strip() and _str(d.get("method")).strip()
                and _str(d.get("producer_method")).strip()
            ],
            lexical_nesting=tuple(
                _str(x).strip() for x in (data.get("lexical_nesting") or ())
                if isinstance(x, str) and _str(x).strip()
            ) if isinstance(data.get("lexical_nesting"), list) else (),
            super_calls=[RubyLoc.from_json(d.get("loc")) for d in _list_of_dicts(data.get("super_calls"))],
            returns=dict(data["returns"]) if isinstance(data.get("returns"), Mapping) else None,
        )


@dataclass(frozen=True)
class RubyReference:
    kind: str
    name: str
    fq_name: Optional[str] = None
    context: Optional[str] = None
    target_candidates: List[str] = field(default_factory=list)
    confidence: Optional[float] = None
    reason: Optional[str] = None
    loc: RubyLoc = field(default_factory=RubyLoc)

    @staticmethod
    def from_json(data: Mapping[str, Any]) -> "RubyReference":
        return RubyReference(
            kind=_str(data.get("kind"), "constant_ref").strip() or "constant_ref",
            name=_str(data.get("name")).strip(),
            fq_name=_str_or_none(data.get("fq_name")),
            context=_str_or_none(data.get("context")),
            target_candidates=_str_list(data.get("target_candidates")),
            confidence=_float_or_none(data.get("confidence")),
            reason=_str_or_none(data.get("reason")),
            loc=RubyLoc.from_json(data.get("loc")),
        )


@dataclass(frozen=True)
class RubyRailsFacts:
    role: str = "unknown"
    autoload_root: Optional[str] = None
    expected_constants: List[str] = field(default_factory=list)
    path_convention: Optional[str] = None
    dsl: Dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def from_json(data: Any) -> "RubyRailsFacts":
        d = _dict(data)
        return RubyRailsFacts(
            role=_str(d.get("role"), "unknown").strip() or "unknown",
            autoload_root=_str_or_none(d.get("autoload_root")),
            expected_constants=_str_list(d.get("expected_constants")),
            path_convention=_str_or_none(d.get("path_convention")),
            dsl=_dict(d.get("dsl")),
        )


@dataclass(frozen=True)
class RubyParsedFile:
    ok: bool
    parse_status: str
    file_path: str

    loc: Optional[int] = None
    sloc: Optional[int] = None
    comment_lines: Optional[int] = None
    blank_lines: Optional[int] = None
    comment_pct: Optional[float] = None
    size_bytes: Optional[int] = None

    requires: List[RubyRequire] = field(default_factory=list)
    declarations: List[RubyDeclaration] = field(default_factory=list)
    references: List[RubyReference] = field(default_factory=list)
    methods: List[RubyMethod] = field(default_factory=list)

    # PVIZ-040 (PASS-39): class-body define_method/alias/attr_* definitions
    # ({owner, name|None, context, via}). None for pre-PASS-39 payloads.
    dynamic_method_defs: Optional[List[Dict[str, Any]]] = None

    # Calls outside a method body (for example class-body DSL, initializers,
    # routes, or other top-level expressions). Older CLI payloads may omit this.
    calls: List[RubyCall] = field(default_factory=list)
    # PVIZ-180 (PASS-56): bounded local receiver bindings of those
    # script-scope calls (same shape as RubyMethod.receiver_binds).
    receiver_binds: List[RubyReceiverBindRef] = field(default_factory=list)

    rails: RubyRailsFacts = field(default_factory=RubyRailsFacts)

    problems: List[str] = field(default_factory=list)
    error: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict)
    # PVIZ-143 / PVIZ-065 (PASS-66): AncestryExtractor facts --
    # {"declarations": [{owner, kind, line, superclass?, events,
    # module_function, hooks, dynamic_mixins?, hook_defs?, ...}],
    # "foreign_mixins": [...]}. None for pre-PASS-66 payloads (every
    # owner's ancestry then stays open).
    ancestry: Optional[Dict[str, Any]] = None
    # PVIZ-222 (PASS-93): ProducerExtractor.ivar_writes -- every ivar write
    # / instance_variable_set of the file ({name, kind, value?, owner?,
    # line}). None for older payloads (no `ivar_guard` producer can then be
    # proven).
    ivar_writes: Optional[List[Dict[str, Any]]] = None

    @staticmethod
    def from_json(file_path: str, data: Mapping[str, Any]) -> "RubyParsedFile":
        return RubyParsedFile(
            ok=_bool(data.get("ok"), False),
            parse_status=_str(
                data.get("parse_status"), "ok" if data.get("ok") else "error"
            ),
            file_path=_str(data.get("file_path"), file_path).strip() or file_path,

            loc=_int_or_none(data.get("loc")),
            sloc=_int_or_none(data.get("sloc")),
            comment_lines=_int_or_none(data.get("comment_lines")),
            blank_lines=_int_or_none(data.get("blank_lines")),
            comment_pct=_float_or_none(data.get("comment_pct")),
            size_bytes=_int_or_none(data.get("size_bytes")),

            requires=[RubyRequire.from_json(d) for d in _list_of_dicts(data.get("requires"))],
            declarations=[
                RubyDeclaration.from_json(d)
                for d in _list_of_dicts(data.get("declarations"))
                if _str(d.get("name")).strip()
            ],
            references=[
                RubyReference.from_json(d)
                for d in _list_of_dicts(data.get("references"))
                if _str(d.get("name")).strip()
            ],
            methods=[
                RubyMethod.from_json(d)
                for d in _list_of_dicts(data.get("methods"))
                if _str(d.get("name")).strip()
            ],
            dynamic_method_defs=(
                _list_of_dicts(data.get("dynamic_method_defs"))
                if isinstance(data.get("dynamic_method_defs"), list) else None
            ),
            calls=[
                RubyCall.from_json(d)
                for d in _list_of_dicts(data.get("calls"))
                if _str(d.get("method")).strip()
            ],
            receiver_binds=[
                RubyReceiverBindRef.from_json(d)
                for d in _list_of_dicts(data.get("receiver_binds"))
                if _str(d.get("receiver_name")).strip() and _str(d.get("method")).strip()
                and _str(d.get("producer_method")).strip()
            ],
            rails=RubyRailsFacts.from_json(data.get("rails")),

            problems=_str_list(data.get("problems")),
            error=_str_or_none(data.get("error")),
            raw=dict(data),
            ancestry=dict(data["ancestry"]) if isinstance(data.get("ancestry"), Mapping) else None,
            ivar_writes=(
                _list_of_dicts(data.get("ivar_writes")) if isinstance(data.get("ivar_writes"), list) else None
            ),
        )


@dataclass(frozen=True)
class RubyAnalysis:
    schema_version: str
    meta: Dict[str, Any]
    files: Dict[str, RubyParsedFile]
    indexes: Dict[str, Any]
    problems: List[str]
    raw: Dict[str, Any]

    @staticmethod
    def from_json(data: Mapping[str, Any]) -> "RubyAnalysis":
        schema = _str(data.get("schema_version")).strip()
        files_raw = _dict(data.get("files"))
        files: Dict[str, RubyParsedFile] = {}

        for rel, rec in files_raw.items():
            if not isinstance(rec, Mapping):
                continue
            rel_s = str(rel).strip()
            if not rel_s:
                continue
            files[rel_s] = RubyParsedFile.from_json(rel_s, rec)

        return RubyAnalysis(
            schema_version=schema,
            meta=_dict(data.get("meta")),
            files=files,
            indexes=_dict(data.get("indexes")),
            problems=_str_list(data.get("problems")),
            raw=dict(data),
        )


def ruby_analysis_from_json(data: Mapping[str, Any]) -> RubyAnalysis:
    return RubyAnalysis.from_json(data)