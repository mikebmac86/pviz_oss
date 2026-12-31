# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Tuple, Union

from analyzer.kotlin.kotlin_canonical import fq_decl
from analyzer_store.kotlin_symbol_identity import function_symbol_name, overloaded_groups, with_signature
from analyzer.kotlin.parse_kotlin import KotlinParsedFile, parse_kotlin_file


@dataclass(frozen=True)
class NodeFactsSymbols:
    package: Optional[str]
    declared_types: Tuple[str, ...]
    declared_types_fq: Tuple[str, ...]
    public_exports: Tuple[str, ...]
    classes: Tuple[str, ...]
    interfaces: Tuple[str, ...]
    objects: Tuple[str, ...]
    enums: Tuple[str, ...]
    annotation_classes: Tuple[str, ...]
    type_aliases: Tuple[str, ...]
    functions: Tuple[str, ...]
    globals: Tuple[str, ...]
    exports: Tuple[str, ...]
    annotations: Tuple[str, ...]
    refs_type: Tuple[Mapping[str, Any], ...]
    refs_supertype: Tuple[Mapping[str, Any], ...]
    refs_annotation: Tuple[Mapping[str, Any], ...]
    refs_qualified: Tuple[Mapping[str, Any], ...]

    # Compact parser-side callable-observation statistics.
    #
    # Raw refs_call records are intentionally not copied into NodeFacts.
    # They are consumed by Kotlin folder-index resolution and remain available
    # in analyzer-local folder-index artifacts while that evidence is needed
    # for diagnostics. Keeping all records in NodeFacts duplicates data that
    # is either unresolved or already represented by candidate/edge evidence.
    call_reference_count: int
    call_reference_unqualified_direct_count: int
    call_reference_eligible_count: int
    call_reference_shadowed_count: int

    # Compact parser-side type/annotation-reference statistics.
    #
    # Full structured records remain available above for inspection and
    # downstream diagnostics. These counts support fast node-level triage
    # without requiring consumers to scan every reference record.
    type_reference_count: int
    type_reference_unqualified_count: int
    type_reference_eligible_count: int
    type_parameter_reference_count: int
    annotation_reference_count: int
    annotation_reference_eligible_count: int

    imports_all_raw: Tuple[str, ...]       # all import paths before resolution
    imports_external: Tuple[str, ...]      # non-internal imports (stdlib + third-party)
    loc_code: Optional[int]
    crosstalk_candidates_py_v1: Tuple[Mapping[str, Any], ...]
    parse_status: str

    # PASS-26 (PVIZ-043/PVIZ-044): `functions` entry -> exact canonical
    # call-graph symbol name(s) (the part after "<file_id>#", built by
    # analyzer_store/kotlin_symbol_identity.function_symbol_name -- the
    # same rules kotlin_call_graph.py uses for callee ids). Lets
    # dead_code.py credit call-graph evidence to the EXACT declaration
    # (extension receiver / overload signature) instead of a bare leaf.
    function_symbols: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()

    # PVIZ-212 (PASS-74): canonical symbol names (`p.C.f.L.m`,
    # `p.C.f.<anonymous#1>.m`, signature suffix when overloaded) of the own
    # member functions of object literals / local classes -- the same ids
    # the call graph and method_ownership use.
    local_member_functions: Tuple[str, ...] = ()

    # PVIZ-249 (PASS-89): `globals` entry -> declared visibility/visibilities
    # (`public`/`internal`/`protected`/`private`) of the properties with that
    # name. dead_code.py only judges a `private` property dead (see
    # kotlin_dead_code_api.py).
    property_visibility: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()


def _stable(vals: Iterable[str]) -> Tuple[str, ...]:
    return tuple(sorted({str(v).strip() for v in vals if str(v).strip()}))


def _field(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    return getattr(value, key, default)


def _bool_field(value: Any, key: str, default: bool = False) -> bool:
    raw = _field(value, key, default)
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return default
    if isinstance(raw, (int, float)):
        return bool(raw)

    normalized = str(raw).strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no", ""}:
        return False
    return default


def _int_field(value: Any, key: str) -> Optional[int]:
    raw = _field(value, key, None)
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _reference_records(values: Iterable[Any]) -> Tuple[Mapping[str, Any], ...]:
    """
    Serialize structured Kotlin reference evidence without changing its role.

    FolderIndex remains the authoritative resolver. NodeFacts preserves
    compact, source-backed records so bundle consumers can inspect why a
    later candidate or edge exists without reparsing source.
    """
    out = []

    for value in values or ():
        raw = str(_field(value, "raw", "") or "").strip()
        if not raw:
            continue

        depth_raw = _int_field(value, "type_argument_depth")
        type_argument_depth = max(0, depth_raw or 0)

        line = _int_field(value, "line")
        column = _int_field(value, "column")

        out.append(
            {
                "raw": raw,
                "base_name": _field(value, "base_name", None),
                "qualified_name": _field(value, "qualified_name", None),
                "source_kind": (
                    str(_field(value, "source_kind", "type_reference")
                        or "type_reference")
                ),
                "reference_role": (
                    str(_field(value, "reference_role", "primary_type")
                        or "primary_type")
                ),
                "parent_reference": _field(value, "parent_reference", None),
                "type_argument_depth": type_argument_depth,
                "symbol_role": (
                    str(_field(value, "symbol_role", "type_reference")
                        or "type_reference")
                ),
                "type_parameter_owner": _field(
                    value,
                    "type_parameter_owner",
                    None,
                ),
                "type_arguments": [
                    str(x).strip()
                    for x in (_field(value, "type_arguments", ()) or ())
                    if str(x).strip()
                ],
                # Level 2 parser gates. Missing fields from old CLI payloads
                # remain explicitly conservative: unqualified defaults true
                # for historical primary records; eligibility defaults false.
                "is_unqualified": _bool_field(
                    value,
                    "is_unqualified",
                    default=True,
                ),
                "is_eligible_for_symbol_resolution": _bool_field(
                    value,
                    "is_eligible_for_symbol_resolution",
                    default=False,
                ),
                "line": line,
                "column": column,
            }
        )

    return tuple(
        sorted(
            out,
            key=lambda x: (
                str(x.get("source_kind", "")),
                str(x.get("reference_role", "")),
                str(x.get("symbol_role", "")),
                str(x.get("qualified_name") or ""),
                str(x.get("base_name") or ""),
                int(x.get("line") or -1),
                int(x.get("column") or -1),
                str(x.get("raw", "")),
            ),
        )
    )

def _call_reference_stats(values: Iterable[Any]) -> Tuple[int, int, int, int]:
    """
    Return compact parser-side callable-observation counts.

    Resolution-specific outcomes such as ambiguous/provider-missing/accepted
    are produced by the folder-index resolver and should remain there. This
    function intentionally records only information intrinsic to parser
    evidence, avoiding a second copy of every raw call record in NodeFacts.
    """
    total = 0
    unqualified_direct = 0
    eligible = 0
    shadowed = 0

    for value in values or ():
        name = str(getattr(value, "name", "") or "").strip()
        if not name:
            continue

        total += 1

        is_unqualified_direct = bool(
            getattr(value, "is_unqualified_direct_call", True)
        )
        if is_unqualified_direct:
            unqualified_direct += 1

        is_shadowed = any(
            (
                bool(getattr(value, "shadowed_by_local_function", False)),
                bool(getattr(value, "shadowed_by_parameter", False)),
                bool(getattr(value, "shadowed_by_local_value", False)),
                bool(getattr(value, "shadowed_by_property", False)),
                bool(
                    getattr(
                        value,
                        "shadowed_by_consumer_declaration",
                        False,
                    )
                ),
            )
        )

        if is_shadowed:
            shadowed += 1

        if is_unqualified_direct and not is_shadowed:
            eligible += 1

    return total, unqualified_direct, eligible, shadowed




def _reference_stats(
    values: Iterable[Any],
) -> Tuple[int, int, int, int]:
    """
    Return compact parser-side reference metrics:
    total, unqualified, resolution-eligible, type-parameter.

    Eligibility remains intrinsic parser evidence only. Cross-file outcomes
    such as ambiguity, source-set rejection, and provider resolution belong
    to the FolderIndex resolver and are intentionally not duplicated here.
    """
    total = 0
    unqualified = 0
    eligible = 0
    type_parameters = 0

    for value in values or ():
        raw = str(_field(value, "raw", "") or "").strip()
        if not raw:
            continue

        total += 1
        if _bool_field(value, "is_unqualified", default=True):
            unqualified += 1
        if _bool_field(
            value,
            "is_eligible_for_symbol_resolution",
            default=False,
        ):
            eligible += 1
        if (
            str(_field(value, "symbol_role", "type_reference")
                or "type_reference").strip()
            == "type_parameter"
        ):
            type_parameters += 1

    return total, unqualified, eligible, type_parameters

def _extract_symbols_from_parsed(pf: KotlinParsedFile) -> NodeFactsSymbols:
    pkg = pf.package_name
    annotations: list[str] = list(pf.annotations or [])

    # --- declared types: classes, interfaces, objects, enums, type_aliases ---
    classes_simple: list[str] = []
    interfaces_simple: list[str] = []
    objects_simple: list[str] = []
    enums_simple: list[str] = []
    annotation_classes_simple: list[str] = []
    type_aliases_simple: list[str] = []

    for seq, bucket in (
        (pf.classes, classes_simple),
        (pf.interfaces, interfaces_simple),
        (pf.objects, objects_simple),
        (pf.enums, enums_simple),
        (getattr(pf, "annotation_classes", ()) or (), annotation_classes_simple),
        (pf.type_aliases, type_aliases_simple),
    ):
        for d in (seq or ()):
            nm = str(getattr(d, "name", "") or "").strip()
            # An enum entry is in `classes` under kind "enum_entry" (the helper's member lookup needs it there);
            # it is a constant of its enum, not a class of the file.
            if nm and str(getattr(d, "kind", "") or "") != "enum_entry":
                bucket.append(nm)

            annotations.extend(
                str(x)
                for x in (getattr(d, "annotations", None) or ())
                if str(x).strip()
            )

    all_declared = (
        classes_simple
        + interfaces_simple
        + objects_simple
        + enums_simple
        + annotation_classes_simple
        + type_aliases_simple
    )

    declared_t = _stable(all_declared)
    declared_fq = _stable(fq_decl(pkg, nm) or nm for nm in declared_t)

    # PVIZ-075: pf.functions is a flat list mixing genuine top-level
    # functions with class/object/companion member functions (the real
    # kotlinparser_cli tags every entry with is_top_level/is_member, see
    # KotlinExtractor.kt). Member functions are already captured
    # owner-qualified (file, package, class/object owner, method) by the
    # method_ownership-derived classes_detailed path dead_code.py's
    # method-candidate loop consumes. Only true top-level declarations
    # belong in the generic NodeFacts `functions` field -- including member
    # functions here duplicated every class/object method as a second,
    # owner-less file-scoped function candidate that could not see
    # owner-qualified call-graph/runtime-hook/polymorphic evidence and was
    # therefore false-positive-flagged dead.
    #
    # PASS-26 (PVIZ-044): a top-level name declared with >= 2 distinct
    # signatures in this file is listed once PER overload ("run(Int)",
    # "run(String)") so each overload is its own dead-code candidate; every
    # other name is unchanged.
    overloaded = overloaded_groups(pf.functions or ())
    func_symbols: dict = {}
    func_names = []
    for f in (pf.functions or ()):
        if not bool(getattr(f, "is_top_level", True)) or bool(getattr(f, "is_member", False)):
            continue
        display = str(getattr(f, "name", "") or "").strip()
        if not display:
            continue
        fq = str(getattr(f, "fq_name", "") or "").strip()
        is_ext = bool(str(getattr(f, "receiver_type", "") or "").strip())
        entry = with_signature(display, getattr(f, "signature", None), (fq, is_ext) in overloaded)
        func_names.append(entry)
        symbol = function_symbol_name(f, pkg or "", overloaded)
        if symbol:
            func_symbols.setdefault(entry, set()).add(symbol)
    funcs = _stable(func_names)
    local_fns = [
        fn for lc in (getattr(pf, "local_classifiers", None) or ())
        for fn in (getattr(lc, "member_functions", None) or ())
    ]
    local_overloaded = overloaded_groups(list(pf.functions or ()) + local_fns)
    local_member_functions = _stable(
        with_signature(
            str(getattr(fn, "fq_name", "") or ""), getattr(fn, "signature", None),
            (str(getattr(fn, "fq_name", "") or ""), False) in local_overloaded,
        )
        for fn in local_fns if str(getattr(fn, "fq_name", "") or "").strip()
    )
    function_symbols = tuple(
        (name, tuple(sorted(func_symbols[name]))) for name in sorted(func_symbols)
    )
    props = _stable(getattr(p, "name", "") for p in (pf.properties or ()))
    prop_vis: dict = {}
    for p in (pf.properties or ()):
        pname = str(getattr(p, "name", "") or "").strip()
        if pname:
            vis = str(getattr(p, "visibility", "") or "").strip() or "public"
            prop_vis.setdefault(pname, set()).add(vis)
    property_visibility = tuple(
        (name, tuple(sorted(prop_vis[name]))) for name in sorted(prop_vis)
    )
    public_exports = declared_fq or declared_t

    (
        call_reference_count,
        call_reference_unqualified_direct_count,
        call_reference_eligible_count,
        call_reference_shadowed_count,
    ) = _call_reference_stats(getattr(pf, "refs_call", ()) or ())

    type_reference_values = (
        list(getattr(pf, "refs_type", ()) or ())
        + list(getattr(pf, "refs_supertype", ()) or ())
    )
    (
        type_reference_count,
        type_reference_unqualified_count,
        type_reference_eligible_count,
        type_parameter_reference_count,
    ) = _reference_stats(type_reference_values)
    (
        annotation_reference_count,
        _annotation_reference_unqualified_count,
        annotation_reference_eligible_count,
        _annotation_type_parameter_count,
    ) = _reference_stats(getattr(pf, "refs_annotation", ()) or ())

    # --- import splits ---
    # imports_all_raw: every import path the extractor saw
    imports_all_raw = _stable(
        getattr(pf, "imports_all_raw", None)
        or (i.path for i in (pf.imports or ()))
    )

    # imports_external: populated by the folder index after resolution.
    imports_external = _stable(
        getattr(pf, "imports_external", None) or ()
    )

    status = pf.parse_status or ("ok" if pf.ok else "error")
    if pf.problems and status == "ok":
        status = "warn"

    return NodeFactsSymbols(
        package=pkg,
        declared_types=declared_t,
        declared_types_fq=declared_fq,
        public_exports=public_exports,
        classes=_stable(classes_simple),
        interfaces=_stable(interfaces_simple),
        objects=_stable(objects_simple),
        enums=_stable(enums_simple),
        annotation_classes=_stable(annotation_classes_simple),
        type_aliases=_stable(type_aliases_simple),
        functions=funcs,
        globals=props,
        exports=public_exports,
        annotations=_stable(annotations),
        refs_type=_reference_records(
            getattr(pf, "refs_type", ()) or ()
        ),
        refs_supertype=_reference_records(
            getattr(pf, "refs_supertype", ()) or ()
        ),
        refs_annotation=_reference_records(
            getattr(pf, "refs_annotation", ()) or ()
        ),
        refs_qualified=_reference_records(
            getattr(pf, "refs_qualified", ()) or ()
        ),
        call_reference_count=call_reference_count,
        call_reference_unqualified_direct_count=(
            call_reference_unqualified_direct_count
        ),
        call_reference_eligible_count=call_reference_eligible_count,
        call_reference_shadowed_count=call_reference_shadowed_count,
        type_reference_count=type_reference_count,
        type_reference_unqualified_count=type_reference_unqualified_count,
        type_reference_eligible_count=type_reference_eligible_count,
        type_parameter_reference_count=type_parameter_reference_count,
        annotation_reference_count=annotation_reference_count,
        annotation_reference_eligible_count=annotation_reference_eligible_count,
        imports_all_raw=imports_all_raw,
        imports_external=imports_external,
        loc_code=pf.loc_code,
        crosstalk_candidates_py_v1=(),
        parse_status=status,
        function_symbols=function_symbols,
        local_member_functions=local_member_functions,
        property_visibility=property_visibility,
    )


def parse_symbols_for_nodefacts(
    path_or_parsed: Union[Path, KotlinParsedFile],
    cfg: Any = None,
) -> NodeFactsSymbols:
    try:
        if isinstance(path_or_parsed, KotlinParsedFile):
            return _extract_symbols_from_parsed(path_or_parsed)

        return _extract_symbols_from_parsed(
            parse_kotlin_file(Path(path_or_parsed), cfg=cfg)
        )
    except Exception:
        return NodeFactsSymbols(
            package=None,
            declared_types=(),
            declared_types_fq=(),
            public_exports=(),
            classes=(),
            interfaces=(),
            objects=(),
            enums=(),
            annotation_classes=(),
            type_aliases=(),
            functions=(),
            globals=(),
            exports=(),
            annotations=(),
            refs_type=(),
            refs_supertype=(),
            refs_annotation=(),
            refs_qualified=(),
            call_reference_count=0,
            call_reference_unqualified_direct_count=0,
            call_reference_eligible_count=0,
            call_reference_shadowed_count=0,
            type_reference_count=0,
            type_reference_unqualified_count=0,
            type_reference_eligible_count=0,
            type_parameter_reference_count=0,
            annotation_reference_count=0,
            annotation_reference_eligible_count=0,
            imports_all_raw=(),
            imports_external=(),
            loc_code=None,
            crosstalk_candidates_py_v1=(),
            parse_status="error",
        )
