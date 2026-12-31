# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple
import os
import re
import time

from analyzer_store.types import FOLDER_INDEX_SCHEMA, FileEntry, FolderIndex
from analyzer_store.io_utils import iso_utc, blake2s_short, atomic_write_json, load_json_bytes
from adapters.canonical import repo_rel, to_posix

from analyzer.kotlin.parse_kotlin import KotlinParsedFile, parse_kotlin_file_list, parse_kotlin_path
from analyzer.language_registry import extensions_for, secondary_extensions_for
from analyzer.kotlin.kotlin_canonical import (
    fq_decl,
    normalize_kotlin_import_spec,
    resolve_kotlin_import,
)

# PVIZ-055 (PASS-47): suffix membership comes from the canonical language
# registry (analyzer/language_registry.py): primary sources plus the
# registry's secondary (script) extensions when include_kts is set.
_KOTLIN_PRIMARY_EXTS = extensions_for("kotlin", include_secondary=False)
_KOTLIN_SCRIPT_EXTS = secondary_extensions_for("kotlin")

try:
    from diagnostics.logging import log_event
except Exception:
    def log_event(*_a, **_k):
        return


# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------

def _diag_enabled(cfg: object) -> bool:
    try:
        if bool(getattr(cfg, "kotlin_diag", False)):
            return True
    except Exception:
        pass

    v = os.getenv("PVIZ_KOTLIN_DIAG", "").strip().lower()
    return v in {"1", "true", "yes", "on"}


def _diag_print(cfg: object, name: str, **k) -> None:
    # accuracy overhaul (trace component): the explicit switch keeps the stdout line; otherwise PVIZ_TRACE decides (diagnostics/logging.py)
    try:
        from diagnostics.logging import diag_print
    except ImportError:  # outside the engine process
        diag_print = None
    if diag_print is None:
        parts = " ".join(f"{kk}={k[kk]!r}" for kk in sorted(k.keys()))
        print(f"[KOTLIN_DIAG] {name} {parts}".rstrip())
        return
    diag_print("KOTLIN_DIAG", name, enabled=_diag_enabled(cfg), **k)


def _diag_sample_map(m: Mapping, *, max_items: int = 5) -> Dict[str, object]:
    out: Dict[str, object] = {
        "type": type(m).__name__,
        "size": None,
        "keys_sample": [],
        "value_type_sample": None,
        "ok": False,
    }

    try:
        out["size"] = len(m)  # type: ignore[arg-type]
        keys = list(m.keys())  # type: ignore[call-arg]
        out["keys_sample"] = [str(k) for k in keys[:max_items]]
        if keys:
            out["value_type_sample"] = type(m[keys[0]]).__name__  # type: ignore[index]
        out["ok"] = True
    except Exception:
        pass

    return out


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_KOTLIN_IGNORE_SYMBOLS: Set[str] = {
    "Any", "Nothing", "Unit", "String", "Char", "Boolean",
    "Byte", "Short", "Int", "Long", "Float", "Double",
    "Array", "List", "Set", "Map", "Collection", "Iterable", "Sequence",
    "MutableList", "MutableSet", "MutableMap", "MutableCollection",
    "Pair", "Triple", "Result", "Exception", "Throwable",
    "println", "print", "readLine", "TODO", "lazy", "apply", "let", "run",
    "also", "with", "use", "when", "if", "else", "for", "while", "do",
    "return", "break", "continue", "throw", "try", "catch", "finally",
    "class", "interface", "object", "enum", "data", "sealed", "open",
    "abstract", "override", "private", "public", "protected", "internal",
    "fun", "val", "var", "constructor", "companion", "package", "import",
    "true", "false", "null", "this", "super", "is", "in", "as", "by",
    "where", "typealias",
    "java", "javax", "kotlin", "kotlinx", "org", "com", "net", "io",
}

def _tuple_strs(value: object) -> Tuple[str, ...]:
    """
    Normalize a JSON-loaded sequence into tuple[str, ...].
    Tolerates older artifacts with missing/null/scalar fields.
    """
    if value is None:
        return tuple()

    if isinstance(value, str):
        s = value.strip()
        return (s,) if s else tuple()

    if isinstance(value, (list, tuple, set, frozenset)):
        out: List[str] = []
        for item in value:
            if item is None:
                continue
            s = str(item).strip()
            if s:
                out.append(s)
        return tuple(out)

    s = str(value).strip()
    return (s,) if s else tuple()


def _mapping_or_empty(value: object) -> Mapping[str, object]:
    if isinstance(value, dict):
        return value
    return {}

_KOTLIN_TEST_SOURCE_DIRS: Set[str] = {
    "test",
    "tests",
    "androidtest",
    "commontest",
    "jvmtest",
    "jstest",
    "nativetest",
    "integrationtest",
    "functionaltest",
}


def _is_kotlin_test_file(path: Path, root: Path) -> bool:
    """
    Classify Kotlin test source using repo-relative paths and conventional
    Kotlin/JVM test filenames.

    This is provenance, not an exclusion rule. Test sources remain analyzable
    so they can contribute nodes and edges to the all-source bundle.
    """
    try:
        rel = to_posix(repo_rel(Path(path).resolve(strict=False), Path(root).resolve()))
    except Exception:
        rel = to_posix(str(path))

    normalized = rel.strip("/").lower()
    if not normalized:
        return False

    parts = [part for part in normalized.split("/") if part]
    if any(part in _KOTLIN_TEST_SOURCE_DIRS for part in parts[:-1]):
        return True

    name = parts[-1] if parts else ""
    return (
        name.endswith("test.kt")
        or name.endswith("tests.kt")
        or name.endswith("test.kts")
        or name.endswith("tests.kts")
    )


def _iter_kotlin_files(
    root: Path,
    *,
    include_tests: bool = True,
    include_kts: bool = True,
) -> List[Path]:
    """
    Discover Kotlin source files, including test source.

    ``include_tests`` is retained for call compatibility but test files are no
    longer filtered here. Tests are classified and preserved in FolderIndex
    provenance so downstream summaries can distinguish them from production
    files without losing all-source graph coverage.
    """
    del include_tests

    root = Path(root).resolve()
    suffixes = _KOTLIN_PRIMARY_EXTS | (_KOTLIN_SCRIPT_EXTS if include_kts else frozenset())
    out: List[Path] = []

    try:
        for p in root.rglob("*"):
            try:
                if not p.is_file() or p.suffix.lower() not in suffixes:
                    continue

                sp = to_posix(str(p)).lower()

                if any(
                    seg in sp
                    for seg in (
                        "/.git/", "/build/", "/.gradle/", "/target/", "/out/",
                        "/.idea/", "/.cache/", "/.pviz_store/", "/generated/",
                        "/build/generated/",
                    )
                ):
                    continue

                out.append(p.resolve())
            except Exception:
                continue
    except Exception as _exc:
        swallowed("analyzer/kotlin/kotlin_folder_index:_iter_kotlin_files", _exc)
        pass

    return sorted(set(out), key=lambda x: to_posix(str(x)))


def _count_kotlin_metrics(text: str) -> Tuple[int, int, int, int, Optional[float]]:
    loc = 0
    sloc = 0
    comment_lines = 0
    blank_lines = 0
    in_block = False

    for raw in text.splitlines():
        loc += 1

        if not raw.strip():
            blank_lines += 1
            continue

        i = 0
        out_chars: List[str] = []
        saw_comment = False

        while i < len(raw):
            if in_block:
                saw_comment = True
                j = raw.find("*/", i)
                if j == -1:
                    i = len(raw)
                    break
                in_block = False
                i = j + 2
                continue

            if raw.startswith("/*", i):
                saw_comment = True
                in_block = True
                i += 2
                continue

            if raw.startswith("//", i):
                saw_comment = True
                break

            out_chars.append(raw[i])
            i += 1

        has_code = bool("".join(out_chars).strip())

        if has_code:
            sloc += 1
        elif saw_comment:
            comment_lines += 1

    comment_pct = (comment_lines / loc) if loc else None
    return loc, sloc, comment_lines, blank_lines, comment_pct

def _parse_hash_to_int(hash_value: object) -> Optional[int]:
    s = str(hash_value or "").strip()
    if not s:
        return None

    try:
        return int(s)
    except Exception:
        pass

    try:
        ss = s.lower()
        if ss.startswith("0x"):
            ss = ss[2:]
        return int(ss, 16)
    except Exception:
        return None


def _read_metadata(
    path: Path,
) -> Tuple[int, int, int, int, Optional[float], int, str, Optional[int], str]:
    try:
        data = Path(path).read_bytes()
        size = len(data)
        mtime = iso_utc(path.stat().st_mtime)
        h = blake2s_short(data)

        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1", errors="replace")

        loc, sloc, comment_lines, blank_lines, comment_pct = _count_kotlin_metrics(text)

        return loc, sloc, comment_lines, blank_lines, comment_pct, size, str(mtime), _parse_hash_to_int(h), text

    except Exception as _exc:
        swallowed("analyzer/kotlin/kotlin_folder_index:_read_metadata", _exc)
        return 0, 0, 0, 0, None, 0, "", None, ""


def _decl_names(pf: KotlinParsedFile) -> List[str]:
    out: List[str] = []

    for seq in (
        getattr(pf, "classes", None) or (),
        getattr(pf, "interfaces", None) or (),
        getattr(pf, "objects", None) or (),
        getattr(pf, "enums", None) or (),
        getattr(pf, "annotation_classes", None) or (),
        getattr(pf, "type_aliases", None) or (),
    ):
        for d in seq:
            nm = str(getattr(d, "name", "") or "").strip()
            if nm:
                out.append(nm)

    return sorted(set(out))


def _function_names(pf: KotlinParsedFile) -> List[str]:
    out: List[str] = []

    for d in (getattr(pf, "functions", None) or ()):
        nm = str(getattr(d, "name", "") or "").strip()
        if nm:
            out.append(nm)

    return sorted(set(out))


def _property_names(pf: KotlinParsedFile) -> List[str]:
    out: List[str] = []

    for d in (getattr(pf, "properties", None) or ()):
        nm = str(getattr(d, "name", "") or "").strip()
        if nm:
            out.append(nm)

    return sorted(set(out))


def _provider_declaration_kind(declaration: object, fallback: str) -> str:
    """
    Return the parser-emitted declaration kind when available, otherwise use
    the collection-specific fallback. The resolver consumes only the compact
    normalized kind; it does not infer language semantics from source text.
    """
    kind = str(getattr(declaration, "kind", "") or "").strip()
    return kind or fallback


def _is_package_visible_top_level_provider(declaration: object) -> bool:
    """
    Gate provider declarations for conservative file-level resolution.

    This intentionally excludes private/protected declarations and nested or
    local declarations. Source-set compatibility is evaluated later because
    it depends on the consumer/provider file pair.
    """
    visibility = str(
        getattr(declaration, "visibility", "public") or "public"
    ).strip()

    if visibility not in {"public", "internal"}:
        return False

    if not bool(getattr(declaration, "is_top_level", True)):
        return False

    if bool(getattr(declaration, "is_member", False)):
        return False

    if bool(getattr(declaration, "is_local", False)):
        return False

    return bool(str(getattr(declaration, "name", "") or "").strip())


def _iter_type_provider_declarations(
    pf: Optional[KotlinParsedFile],
) -> Iterable[Tuple[object, str]]:
    """
    Yield only declaration categories eligible for Level 2 type/annotation
    provider mapping. Function and property declarations are deliberately
    excluded; callable resolution remains a separate guarded route.
    """
    if pf is None:
        return

    groups: Tuple[Tuple[object, str], ...] = (
        (getattr(pf, "classes", None) or (), "class"),
        (getattr(pf, "interfaces", None) or (), "interface"),
        (getattr(pf, "objects", None) or (), "object"),
        (getattr(pf, "enums", None) or (), "enum"),
        (getattr(pf, "annotation_classes", None) or (), "annotation_class"),
        (getattr(pf, "type_aliases", None) or (), "typealias"),
    )

    for declarations, fallback_kind in groups:
        for declaration in declarations:
            if _is_package_visible_top_level_provider(declaration):
                yield declaration, _provider_declaration_kind(
                    declaration,
                    fallback_kind,
                )


def _source_set_family(file_id: str) -> str:
    """Infer only coarse Kotlin Multiplatform source-set families from paths."""
    parts = [part.lower() for part in to_posix(file_id).strip('/').split('/') if part]
    joined = '/'.join(parts)
    if any(part in {"common", "commonmain", "commontest"} for part in parts):
        return "common"
    if any("android" in part for part in parts):
        return "android"
    if any(part in {"jvm", "jvmmain", "jvmtest"} for part in parts):
        return "jvm"
    if any(part in {"js", "jsmain", "jstest", "web"} for part in parts):
        return "js"
    if any("wasm" in part for part in parts):
        return "wasm"
    if any("native" in part or part.startswith("ios") or part.startswith("macos") or part.startswith("linux") or part.startswith("mingw") for part in parts):
        return "native"
    return "unknown"


def _source_set_compatible(src_file: str, dst_file: str) -> bool:
    src = _source_set_family(src_file)
    dst = _source_set_family(dst_file)
    allowed = {
        "common": {"common", "unknown"},
        "jvm": {"common", "jvm", "unknown"},
        "android": {"common", "jvm", "android", "unknown"},
        "js": {"common", "js", "unknown"},
        "wasm": {"common", "wasm", "unknown"},
        "native": {"common", "native", "unknown"},
        "unknown": {"common", "jvm", "android", "js", "wasm", "native", "unknown"},
    }
    return dst in allowed[src]


def _evidence_value(evidence: object, key: str) -> Optional[str]:
    value = getattr(evidence, key, None)
    if value is None and isinstance(evidence, Mapping):
        value = evidence.get(key)
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _evidence_type_args(evidence: object) -> Tuple[str, ...]:
    value = getattr(evidence, "type_arguments", None)
    if value is None and isinstance(evidence, Mapping):
        value = evidence.get("type_arguments")
    return _tuple_strs(value)

def _evidence_reference_role(evidence: object) -> str:
    value = getattr(evidence, "reference_role", None)
    if value is None and isinstance(evidence, Mapping):
        value = evidence.get("reference_role")

    role = str(value or "primary_type").strip()
    return role or "primary_type"


def _evidence_parent_reference(evidence: object) -> Optional[str]:
    value = getattr(evidence, "parent_reference", None)
    if value is None and isinstance(evidence, Mapping):
        value = evidence.get("parent_reference")

    if value is None:
        return None

    value = str(value).strip()
    return value or None


def _evidence_type_argument_depth(evidence: object) -> int:
    value = getattr(evidence, "type_argument_depth", None)
    if value is None and isinstance(evidence, Mapping):
        value = evidence.get("type_argument_depth")

    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0

def _evidence_symbol_role(evidence: object) -> str:
    value = getattr(evidence, "symbol_role", None)
    if value is None and isinstance(evidence, Mapping):
        value = evidence.get("symbol_role")

    role = str(value or "type_reference").strip()
    return role or "type_reference"


def _evidence_type_parameter_owner(evidence: object) -> Optional[str]:
    value = getattr(evidence, "type_parameter_owner", None)
    if value is None and isinstance(evidence, Mapping):
        value = evidence.get("type_parameter_owner")

    if value is None:
        return None

    value = str(value).strip()
    return value or None

def _evidence_bool(
    evidence: object,
    key: str,
    *,
    default: bool = False,
) -> bool:
    value = getattr(evidence, key, None)
    if value is None and isinstance(evidence, Mapping):
        value = evidence.get(key)

    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)

    normalized = str(value).strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no", ""}:
        return False
    return default


def _evidence_location(
    evidence: object,
    key: str,
) -> Optional[int]:
    value = getattr(evidence, key, None)
    if value is None and isinstance(evidence, Mapping):
        value = evidence.get(key)

    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None

    return parsed if parsed >= 0 else None


def _evidence_is_gated_type_reference(evidence: object) -> bool:
    """
    Require parser-provided syntax gates for new Level 2 resolution routes.

    Older CLI payloads decode with conservative defaults and therefore do not
    accidentally activate these new heuristic routes until the parser model
    and parser implementation are both deployed.
    """
    if _evidence_symbol_role(evidence) != "type_reference":
        return False

    if not _evidence_bool(
        evidence,
        "is_unqualified",
        default=False,
    ):
        return False

    if not _evidence_bool(
        evidence,
        "is_eligible_for_symbol_resolution",
        default=False,
    ):
        return False

    return bool(_evidence_value(evidence, "base_name"))


def _structured_reference_evidence(pf: Optional[KotlinParsedFile]) -> List[object]:
    """
    Return only primary type expressions that are currently eligible for
    conservative heuristic edge resolution.

    Nested generic type arguments are intentionally preserved in parser/node
    evidence but excluded here until their resolver policy is enabled.
    """
    if pf is None:
        return []

    # Annotation evidence is intentionally omitted from graph resolution.
    out: List[object] = []
    for field in ("refs_supertype", "refs_qualified", "refs_type"):
        out.extend(getattr(pf, field, None) or ())

    seen: Set[Tuple[str, str, str, str, str, str, int]] = set()
    unique: List[object] = []

    for evidence in out:
        if _evidence_reference_role(evidence) != "primary_type":
            continue

        key = (
            _evidence_value(evidence, "raw") or "",
            _evidence_value(evidence, "base_name") or "",
            _evidence_value(evidence, "qualified_name") or "",
            _evidence_value(evidence, "source_kind") or "type_reference",
            _evidence_reference_role(evidence),
            _evidence_parent_reference(evidence) or "",
            _evidence_type_argument_depth(evidence),
        )

        if not key[0] or key in seen:
            continue

        seen.add(key)
        unique.append(evidence)

    return unique

def _reference_record(
    evidence: object,
    *,
    resolution: str,
    provider_declaration_kind: Optional[str] = None,
    imported_packages: Iterable[str] = (),
) -> Dict[str, object]:
    packages = sorted(
        {
            str(package).strip()
            for package in imported_packages
            if str(package).strip()
        }
    )

    record: Dict[str, object] = {
        "matched_symbol": _evidence_value(evidence, "base_name"),
        "resolution": resolution,
        "source_kind": _evidence_value(evidence, "source_kind") or "type_reference",
        "raw_reference": _evidence_value(evidence, "raw"),
        "qualified": bool(_evidence_value(evidence, "qualified_name")),
        "qualified_name": _evidence_value(evidence, "qualified_name"),
        "is_unqualified": _evidence_bool(
            evidence,
            "is_unqualified",
            default=False,
        ),
        "is_eligible_for_symbol_resolution": _evidence_bool(
            evidence,
            "is_eligible_for_symbol_resolution",
            default=False,
        ),
        "reference_role": _evidence_reference_role(evidence),
        "parent_reference": _evidence_parent_reference(evidence),
        "type_argument_depth": _evidence_type_argument_depth(evidence),
        "symbol_role": _evidence_symbol_role(evidence),
        "type_parameter_owner": _evidence_type_parameter_owner(evidence),
        "type_arguments": list(_evidence_type_args(evidence)),
        "line": _evidence_location(evidence, "line"),
        "column": _evidence_location(evidence, "column"),
        "heuristic": True,
    }

    if provider_declaration_kind:
        record["provider_declaration_kind"] = provider_declaration_kind

    if packages:
        record["imported_packages"] = packages

    return record


def _call_bool(evidence: object, key: str) -> bool:
    value = getattr(evidence, key, None)
    if value is None and isinstance(evidence, Mapping):
        value = evidence.get(key)
    return bool(value)


def _call_name(evidence: object) -> Optional[str]:
    value = _evidence_value(evidence, "name")
    if not value:
        return None
    return value


def _call_reference_record(
    evidence: object,
    *,
    resolution: str,
    imported_packages: Iterable[str] = (),
) -> Dict[str, object]:
    packages = sorted(
        {
            str(package).strip()
            for package in imported_packages
            if str(package).strip()
        }
    )

    return {
        "matched_symbol": _call_name(evidence),
        "resolution": resolution,
        "source_kind": _evidence_value(
            evidence,
            "source_kind",
        ) or "unqualified_direct_call",
        "raw_reference": _call_name(evidence),
        "qualified": bool(_evidence_value(evidence, "qualified_name")),
        "qualified_name": _evidence_value(evidence, "qualified_name"),
        "reference_role": "primary_callee",
        "symbol_role": "callable_reference",
        "is_unqualified_direct_call": _call_bool(
            evidence,
            "is_unqualified_direct_call",
        ),
        "shadowed_by_local_function": _call_bool(
            evidence,
            "shadowed_by_local_function",
        ),
        "shadowed_by_parameter": _call_bool(
            evidence,
            "shadowed_by_parameter",
        ),
        "shadowed_by_local_value": _call_bool(
            evidence,
            "shadowed_by_local_value",
        ),
        "shadowed_by_property": _call_bool(
            evidence,
            "shadowed_by_property",
        ),
        "shadowed_by_consumer_declaration": _call_bool(
            evidence,
            "shadowed_by_consumer_declaration",
        ),
        "imported_packages": packages,
        "heuristic": True,
    }


def _structured_call_evidence(pf: Optional[KotlinParsedFile]) -> List[object]:
    """
    Return parser-emitted direct-call evidence for the narrowly scoped
    wildcard-call resolver.

    This function deliberately retains shadowed observations so the resolver
    can count and serialize suppression reasons. It excludes qualified and
    member-call shapes from v1 resolution.
    """
    if pf is None:
        return []

    out: List[object] = []
    seen: Set[Tuple[str, str, str, bool]] = set()

    for evidence in getattr(pf, "refs_call", None) or ():
        name = _call_name(evidence)
        source_kind = (
            _evidence_value(evidence, "source_kind")
            or "unqualified_direct_call"
        )
        is_unqualified = _call_bool(evidence, "is_unqualified_direct_call")

        if not name:
            continue
        if source_kind != "unqualified_direct_call":
            continue
        if not is_unqualified:
            continue

        key = (
            name,
            source_kind,
            _evidence_value(evidence, "qualified_name") or "",
            is_unqualified,
        )
        if key in seen:
            continue

        seen.add(key)
        out.append(evidence)

    return out


def _consumer_declared_names(pf: Optional[KotlinParsedFile]) -> Set[str]:
    """
    Return consumer-owned names that must outrank wildcard-import lookup.

    This is a defense in depth guard in addition to parser-provided lexical
    shadowing flags. It blocks file-level declarations, including recursive
    calls to locally declared functions.
    """
    if pf is None:
        return set()

    out: Set[str] = set()

    for name in _decl_names(pf):
        clean = str(name).strip()
        if clean:
            out.add(clean.rsplit(".", 1)[-1])

    for name in _function_names(pf):
        clean = str(name).strip()
        if clean:
            out.add(clean.rsplit(".", 1)[-1])

    for name in _property_names(pf):
        clean = str(name).strip()
        if clean:
            out.add(clean.rsplit(".", 1)[-1])

    return out


def _explicit_imported_names(pf: Optional[KotlinParsedFile]) -> Set[str]:
    """
    Return names explicitly imported by the consumer.

    v1 does not resolve callable imports directly. Therefore an explicit
    import or alias with the same simple name suppresses wildcard lookup,
    rather than allowing a wildcard package to guess over a higher-priority
    binding.
    """
    if pf is None:
        return set()

    out: Set[str] = set()

    for imp in getattr(pf, "imports", None) or ():
        if bool(getattr(imp, "is_wildcard", False)):
            continue

        alias = str(getattr(imp, "alias", "") or "").strip()
        path = str(getattr(imp, "path", "") or "").strip()
        name = alias or path.rsplit(".", 1)[-1]

        if name:
            out.add(name)

    return out


def _internal_wildcard_packages(
    pf: Optional[KotlinParsedFile],
    package_to_files: Mapping[str, Set[str]],
) -> Set[str]:
    """
    Return exact internal packages imported with Kotlin's all-under syntax.

    A wildcard import constrains the candidate namespace; it never produces
    package-to-all-files edges by itself.
    """
    if pf is None:
        return set()

    out: Set[str] = set()

    for imp in getattr(pf, "imports", None) or ():
        if not bool(getattr(imp, "is_wildcard", False)):
            continue

        package_name = str(getattr(imp, "path", "") or "").strip()
        if package_name and package_name in package_to_files:
            out.add(package_name)

    return out


def _build_indexes(
    parsed_by_rel: Mapping[str, KotlinParsedFile],
) -> Tuple[
    Dict[str, str],
    Dict[str, Set[str]],
    Dict[str, str],
    Dict[str, Set[str]],
    Dict[Tuple[str, str], Set[str]],
    Dict[Tuple[str, str], Set[str]],
    Dict[Tuple[str, str], Dict[str, str]],
]:
    fq_decl_to_file: Dict[str, str] = {}
    package_to_files: Dict[str, Set[str]] = {}
    file_id_to_package: Dict[str, str] = {}
    simple_symbol_to_files: Dict[str, Set[str]] = {}
    package_symbol_to_files: Dict[Tuple[str, str], Set[str]] = {}
    package_callable_to_files: Dict[Tuple[str, str], Set[str]] = {}
    package_type_provider_kinds: Dict[Tuple[str, str], Dict[str, str]] = {}

    for rel, pf in parsed_by_rel.items():
        file_id = to_posix(str(rel))
        pkg = (getattr(pf, "package_name", None) or "").strip()
        if pkg:
            file_id_to_package[file_id] = pkg
            package_to_files.setdefault(pkg, set()).add(file_id)

        # Declared types support the existing type-reference resolver.
        for nm in _decl_names(pf):
            simple_symbol_to_files.setdefault(nm, set()).add(file_id)
            if pkg:
                package_symbol_to_files.setdefault((pkg, nm), set()).add(file_id)
                fq = fq_decl(pkg, nm)
                if fq and fq not in fq_decl_to_file:
                    fq_decl_to_file[fq] = file_id

        # Level 2 type/annotation resolver indexes only package-visible,
        # top-level declarations. The per-file kind map permits a candidate
        # to carry exact provider provenance without serializing raw parser
        # declaration objects through later artifacts.
        if pkg:
            for declaration, fallback_kind in _iter_type_provider_declarations(pf):
                name = str(getattr(declaration, "name", "") or "").strip()
                if not name:
                    continue

                package_type_provider_kinds.setdefault(
                    (pkg, name),
                    {},
                ).setdefault(file_id, fallback_kind)

        # v1 wildcard-call resolver indexes only package-visible top-level,
        # non-extension functions. It deliberately excludes members,
        # extensions, constructors, private functions, and unknown shapes.
        if pkg:
            for function in getattr(pf, "functions", None) or ():
                name = str(getattr(function, "name", "") or "").strip()
                visibility = str(
                    getattr(function, "visibility", "public") or "public"
                ).strip()

                if (
                    not name
                    or "." in name
                    or bool(getattr(function, "is_member", False))
                    or not bool(getattr(function, "is_top_level", True))
                    or bool(getattr(function, "is_extension", False))
                    or visibility not in {"public", "internal"}
                ):
                    continue

                package_callable_to_files.setdefault(
                    (pkg, name),
                    set(),
                ).add(file_id)

    return (
        fq_decl_to_file,
        package_to_files,
        file_id_to_package,
        simple_symbol_to_files,
        package_symbol_to_files,
        package_callable_to_files,
        package_type_provider_kinds,
    )

def _cache_get(
    parse_cache: Mapping[str, KotlinParsedFile],
    *,
    rel: str,
    path: Path,
    root: Path,
) -> Optional[KotlinParsedFile]:
    rel_posix = to_posix(str(rel))
    candidates = [rel, rel_posix]

    try:
        candidates.append(str(path.resolve(strict=False)))
        candidates.append(to_posix(str(path.resolve(strict=False))))
    except Exception:
        pass

    try:
        p2 = (root / rel_posix).resolve(strict=False)
        candidates.append(str(p2))
        candidates.append(to_posix(str(p2)))
    except Exception:
        pass

    for key in candidates:
        if key and key in parse_cache:
            return parse_cache[key]

    return None


def _parse_kotlin_files(
    *,
    root: Path,
    kotlin_files: Sequence[Path],
    cfg: object,
    parsed_cache: Optional[Mapping[str, KotlinParsedFile]],
    explicit_files_mode: bool,
) -> Dict[str, KotlinParsedFile]:
    parsed_by_rel: Dict[str, KotlinParsedFile] = {}

    if isinstance(parsed_cache, Mapping) and parsed_cache:
        _diag_print(cfg, "using_cache", **_diag_sample_map(parsed_cache))

        for p in kotlin_files:
            rel = repo_rel(p, root)
            rel_posix = to_posix(rel)
            cached = _cache_get(parsed_cache, rel=rel_posix, path=p, root=root)
            if cached is not None:
                parsed_by_rel[rel_posix] = cached

        _diag_print(
            cfg,
            "using_cache_done",
            requested=len(kotlin_files),
            parsed=len(parsed_by_rel),
        )

    missing_files = [
        p
        for p in kotlin_files
        if to_posix(repo_rel(p, root)) not in parsed_by_rel
    ]

    if not missing_files:
        _diag_print(
            cfg,
            "parse_strategy",
            use_directory_batch=False,
            explicit_files_mode=bool(explicit_files_mode),
            kotlin_files=len(kotlin_files),
            missing_files=0,
            parsed_from_cache=len(parsed_by_rel),
            reason="all_files_from_cache",
        )
        return parsed_by_rel

    if parsed_cache:
        _diag_print(
            cfg,
            "cache_partial_miss",
            missing=len(missing_files),
            requested=len(kotlin_files),
        )

    # PVIZ-031: bounded explicit-file batch. The production bucket always
    # passes an explicit file list; those exact files (never a directory walk
    # of the scan root) are parsed in as few JVM starts as possible via
    # `kotlinparser_cli --files-from`. Only ok batch records are accepted:
    # every file whose batch record is missing or not ok, and every file of a
    # chunk whose batch invocation failed, is parsed by the per-file path, so
    # results equal per-file parsing exactly. Results are inserted in
    # missing_files order, as per-file parsing does.
    batch_enabled = bool(getattr(cfg, "kotlin_use_directory_batch", True))
    batch_min = _positive_int(getattr(cfg, "kotlin_batch_min_files", None), 2)
    batch_max = _positive_int(getattr(cfg, "kotlin_batch_max_files", None), 256)
    use_batch = batch_enabled and len(missing_files) >= batch_min

    _diag_print(
        cfg,
        "parse_strategy",
        use_directory_batch=False,
        use_file_list_batch=bool(use_batch),
        explicit_files_mode=bool(explicit_files_mode),
        kotlin_files=len(kotlin_files),
        missing_files=len(missing_files),
        parsed_from_cache=len(parsed_by_rel),
        kotlin_use_directory_batch=batch_enabled,
        batch_min_files=batch_min,
        batch_max_files=batch_max,
        reason=(
            "file_list_batch"
            if use_batch
            else ("batch_disabled" if not batch_enabled else "below_batch_threshold")
        ),
    )

    batch_ok: Dict[str, KotlinParsedFile] = {}

    if use_batch:
        t_batch = time.perf_counter()
        chunks = [missing_files[i:i + batch_max] for i in range(0, len(missing_files), batch_max)]
        total_records = 0
        rejected_not_ok = 0
        unmatched_records = 0
        failed_chunks = 0

        for chunk in chunks:
            wanted = {str(p): p for p in chunk}
            try:
                recs = parse_kotlin_file_list(chunk, cfg=cfg)
            except Exception as e:
                failed_chunks += 1
                _diag_print(
                    cfg,
                    "file_list_batch_chunk_failed",
                    files=len(chunk),
                    exc_type=type(e).__name__,
                    exc=str(e)[:300],
                )
                continue

            for pf in recs:
                total_records += 1
                key = str(pf.file_path)
                p = wanted.pop(key, None)
                if p is None:
                    unmatched_records += 1
                    continue
                if not pf.ok:
                    rejected_not_ok += 1
                    continue
                batch_ok[key] = pf

        _diag_print(
            cfg,
            "file_list_batch_done",
            chunks=len(chunks),
            failed_chunks=failed_chunks,
            requested=len(missing_files),
            accepted=len(batch_ok),
            total_records=total_records,
            rejected_not_ok=rejected_not_ok,
            unmatched_records=unmatched_records,
            ms=int((time.perf_counter() - t_batch) * 1000),
        )

    t_file = time.perf_counter()
    fallback_files = [p for p in missing_files if str(p) not in batch_ok]

    if fallback_files:
        _diag_print(
            cfg,
            "per_file_fallback_begin",
            files=len(fallback_files),
            existing_parsed=len(parsed_by_rel),
            reason=("batch_incomplete_or_not_ok" if use_batch else "batch_not_used"),
        )

    per_file_ok = 0
    per_file_error = 0
    per_file_empty = 0
    sample_errors: List[str] = []

    for p in missing_files:
        rel = to_posix(repo_rel(p, root))

        pf_batch = batch_ok.get(str(p))
        if pf_batch is not None:
            parsed_by_rel[rel] = pf_batch
            continue

        try:
            recs = parse_kotlin_path(p, cfg=cfg)

            if recs:
                chosen = None
                for pf in recs:
                    try:
                        pf_rel = to_posix(repo_rel(Path(pf.file_path).resolve(strict=False), root))
                        if pf_rel == rel:
                            chosen = pf
                            break
                    except Exception:
                        pass

                parsed_by_rel[rel] = chosen or recs[0]
                per_file_ok += 1
            else:
                parsed_by_rel[rel] = KotlinParsedFile(
                    ok=False,
                    parse_status="error",
                    file_path=p,
                    error="kotlinparser_cli returned no parse records",
                )
                per_file_empty += 1

        except Exception as e:
            err = f"kotlin_cli_error:{type(e).__name__}:{str(e)[:200]}"
            parsed_by_rel[rel] = KotlinParsedFile(
                ok=False,
                parse_status="error",
                file_path=p,
                error=err,
            )
            per_file_error += 1

            if len(sample_errors) < 5:
                sample_errors.append(f"{rel}:{err}")

    if fallback_files:
        _diag_print(
            cfg,
            "per_file_fallback_done",
            parsed=len(parsed_by_rel),
            attempted=len(fallback_files),
            ok=per_file_ok,
            empty=per_file_empty,
            errors=per_file_error,
            sample_errors=sample_errors,
            ms=int((time.perf_counter() - t_file) * 1000),
        )

    return parsed_by_rel


def _positive_int(value: object, default: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else default


def _resolve_symbol_edges(
    *,
    file_id: str,
    pf: Optional[KotlinParsedFile],
    fq_decl_to_file: Mapping[str, str],
    file_id_to_package: Mapping[str, str],
    package_to_files: Mapping[str, Set[str]],
    simple_symbol_to_files: Mapping[str, Set[str]],
    package_symbol_to_files: Mapping[Tuple[str, str], Set[str]],
    max_symbol_edges_per_file: int,
) -> Tuple[Dict[str, List[Dict[str, object]]], Dict[str, int], int]:
    """Resolve only structured type evidence into conservative heuristic candidates."""
    local_decls = set(_decl_names(pf)) if pf is not None else set()
    local_type_parameters = {"T", "R", "E", "K", "V", "S", "U"}
    out: Dict[str, List[Dict[str, object]]] = {}
    reason_counts: Dict[str, int] = {}
    rejected_incompatible = 0
    pkg = file_id_to_package.get(file_id)

    def add_candidate(candidate: str, evidence: object, resolution: str) -> None:
        nonlocal rejected_incompatible
        if not candidate or candidate == file_id:
            return
        if not _source_set_compatible(file_id, candidate):
            rejected_incompatible += 1
            return
        if candidate not in out and len(out) >= max_symbol_edges_per_file:
            return
        rec = _reference_record(evidence, resolution=resolution)
        bucket = out.setdefault(candidate, [])
        if rec not in bucket:
            bucket.append(rec)
            reason_counts[resolution] = reason_counts.get(resolution, 0) + 1

    for evidence in _structured_reference_evidence(pf):
        if _evidence_symbol_role(evidence) != "type_reference":
            continue

        base = _evidence_value(evidence, "base_name")
        qualified = _evidence_value(evidence, "qualified_name")

        if (
            not base
            or base in local_decls
            or base in local_type_parameters
            or base in _KOTLIN_IGNORE_SYMBOLS
        ):
            continue

        # Exact qualified declaration target takes precedence over every fallback.
        if qualified:
            target = fq_decl_to_file.get(qualified)
            if target:
                add_candidate(target, evidence, "qualified_type")
                continue

        if pkg:
            candidates = set(package_symbol_to_files.get((pkg, base), ()))
            candidates.discard(file_id)
            if len(candidates) == 1:
                add_candidate(next(iter(candidates)), evidence, "same_package_symbol")
                continue

        candidates = {
            candidate
            for candidate in simple_symbol_to_files.get(base, ())
            if candidate != file_id
            and _source_set_compatible(file_id, candidate)
        }

        if len(candidates) == 1:
            add_candidate(next(iter(candidates)), evidence, "global_symbol")

    return out, reason_counts, rejected_incompatible


def _resolve_construction_candidates(
    *,
    file_id: str,
    pf: Optional[KotlinParsedFile],
    file_id_to_package: Mapping[str, str],
    package_symbol_to_files: Mapping[Tuple[str, str], Set[str]],
    simple_symbol_to_files: Mapping[str, Set[str]],
    package_type_provider_kinds: Mapping[Tuple[str, str], Mapping[str, str]],
    max_symbol_edges_per_file: int,
) -> Tuple[Dict[str, List[Dict[str, object]]], int]:
    """
    Heuristically resolve capitalized, unqualified direct calls (`Foo(...)`)
    to internal type declarations (construction/instantiation evidence).

    Kotlin has no `new` keyword, so a constructor call is syntactically
    identical to a function call. We only treat a call as construction when:
      - the callee name is capitalized (Kotlin type-naming convention),
      - the parser's lexical-shadowing flags rule out a local function,
        parameter, value, or property with that name, and
      - the name resolves, via the same same-package/global-uniqueness
        policy used elsewhere in this module, to a file that is already
        known (via package_type_provider_kinds) to declare a type
        (class/object/enum/annotation_class) with that exact name.

    A capitalized call that does not resolve to a known type provider is
    left unresolved rather than guessed; it may be an ordinary capitalized
    function (unusual but legal Kotlin style).
    """
    if pf is None:
        return {}, 0

    local_decls = set(_decl_names(pf))
    out: Dict[str, List[Dict[str, object]]] = {}
    rejected_incompatible = 0
    pkg = file_id_to_package.get(file_id)

    def add_candidate(candidate: str, evidence: object) -> None:
        nonlocal rejected_incompatible
        if not candidate or candidate == file_id:
            return
        if not _source_set_compatible(file_id, candidate):
            rejected_incompatible += 1
            return
        if candidate not in out and len(out) >= max_symbol_edges_per_file:
            return
        rec = _call_reference_record(evidence, resolution="construction_capitalized_call")
        bucket = out.setdefault(candidate, [])
        if rec not in bucket:
            bucket.append(rec)

    for evidence in getattr(pf, "refs_call", None) or ():
        name = _call_name(evidence)
        if not name or not name[0].isupper():
            continue
        if not _call_bool(evidence, "is_unqualified_direct_call"):
            continue
        if (
            _call_bool(evidence, "shadowed_by_local_function")
            or _call_bool(evidence, "shadowed_by_parameter")
            or _call_bool(evidence, "shadowed_by_local_value")
            or _call_bool(evidence, "shadowed_by_property")
            or _call_bool(evidence, "shadowed_by_consumer_declaration")
        ):
            continue
        if name in local_decls:
            continue

        target: Optional[str] = None

        if pkg:
            providers_here = package_type_provider_kinds.get((pkg, name), {})
            same_pkg_candidates = {
                fid
                for fid in package_symbol_to_files.get((pkg, name), set())
                if fid != file_id and fid in providers_here
            }
            if len(same_pkg_candidates) == 1:
                target = next(iter(same_pkg_candidates))

        if target is None:
            type_candidates: Set[str] = set()
            for fid in simple_symbol_to_files.get(name, set()):
                if fid == file_id:
                    continue
                fid_pkg = file_id_to_package.get(fid)
                if fid_pkg and fid in package_type_provider_kinds.get((fid_pkg, name), {}):
                    type_candidates.add(fid)
            if len(type_candidates) == 1:
                target = next(iter(type_candidates))

        if target:
            add_candidate(target, evidence)

    return out, rejected_incompatible


def _iter_gated_type_annotation_evidence(
    pf: Optional[KotlinParsedFile],
) -> Iterable[Tuple[object, str]]:
    """
    Yield parser-gated observations for the new Level 2 routes.

    The parser owns syntactic eligibility. This layer only enforces the
    normalized gates and labels the relationship family for resolution.
    """
    if pf is None:
        return

    seen: Set[Tuple[str, str, str, str, int, Optional[int], Optional[int]]] = set()

    fields: Tuple[Tuple[str, str], ...] = (
        ("refs_supertype", "type"),
        ("refs_type", "type"),
        ("refs_annotation", "annotation"),
    )

    for field, family in fields:
        for evidence in getattr(pf, field, None) or ():
            if not _evidence_is_gated_type_reference(evidence):
                continue

            key = (
                family,
                _evidence_value(evidence, "raw") or "",
                _evidence_value(evidence, "base_name") or "",
                _evidence_value(evidence, "source_kind") or "type_reference",
                _evidence_type_argument_depth(evidence),
                _evidence_location(evidence, "line"),
                _evidence_location(evidence, "column"),
            )
            if not key[1] or key in seen:
                continue

            seen.add(key)
            yield evidence, family


def _resolve_gated_type_annotation_edges(
    *,
    file_id: str,
    pf: Optional[KotlinParsedFile],
    file_id_to_package: Mapping[str, str],
    package_to_files: Mapping[str, Set[str]],
    package_type_provider_kinds: Mapping[Tuple[str, str], Mapping[str, str]],
    max_symbol_edges_per_file: int,
    existing_candidates: Optional[Mapping[str, List[Dict[str, object]]]] = None,
) -> Tuple[
    Dict[str, List[Dict[str, object]]],
    Dict[str, int],
    int,
    Dict[str, int],
]:
    """
    Resolve only parser-gated unqualified type and annotation observations.

    Routes:
      - same-package type/annotation reference
      - internal wildcard-import type/annotation reference

    Package membership or a wildcard import never proves an edge by itself.
    A code-level reference, unique compatible provider file, and source-set
    compatibility are all required.
    """
    out: Dict[str, List[Dict[str, object]]] = {
        target: list(records)
        for target, records in (existing_candidates or {}).items()
    }
    reason_counts: Dict[str, int] = {}
    stats: Dict[str, int] = {
        "observed": 0,
        "files_with_observations": 0,
        "same_package_resolved_records": 0,
        "same_package_ambiguous": 0,
        "same_package_unresolved": 0,
        "wildcard_resolved_records": 0,
        "wildcard_ambiguous": 0,
        "wildcard_unresolved": 0,
        "consumer_shadowed": 0,
        "explicit_import_blocked": 0,
        "cap_rejected": 0,
    }
    rejected_incompatible = 0

    observations = list(_iter_gated_type_annotation_evidence(pf))
    if observations:
        stats["files_with_observations"] = 1

    consumer_names = _consumer_declared_names(pf)
    explicit_import_names = _explicit_imported_names(pf)
    wildcard_packages = _internal_wildcard_packages(pf, package_to_files)
    consumer_package = file_id_to_package.get(file_id)

    def compatible_providers(
        providers: Mapping[str, str],
    ) -> Dict[str, str]:
        nonlocal rejected_incompatible
        out_providers: Dict[str, str] = {}

        for candidate, provider_kind in providers.items():
            if candidate == file_id:
                continue
            if _source_set_compatible(file_id, candidate):
                out_providers[candidate] = provider_kind
            else:
                rejected_incompatible += 1

        return out_providers

    def add_candidate(
        candidate: str,
        provider_kind: str,
        evidence: object,
        *,
        resolution: str,
        imported_packages: Iterable[str] = (),
    ) -> bool:
        is_new_target = candidate not in out
        if is_new_target and len(out) >= max_symbol_edges_per_file:
            stats["cap_rejected"] += 1
            return False

        record = _reference_record(
            evidence,
            resolution=resolution,
            provider_declaration_kind=provider_kind,
            imported_packages=imported_packages,
        )
        bucket = out.setdefault(candidate, [])
        if record in bucket:
            return False

        bucket.append(record)
        reason_counts[resolution] = reason_counts.get(resolution, 0) + 1
        return True

    for evidence, family in observations:
        stats["observed"] += 1
        symbol = _evidence_value(evidence, "base_name")
        if not symbol or symbol in _KOTLIN_IGNORE_SYMBOLS:
            continue

        if symbol in consumer_names:
            stats["consumer_shadowed"] += 1
            continue

        same_package_providers: Dict[str, str] = {}
        if consumer_package:
            same_package_providers = compatible_providers(
                package_type_provider_kinds.get(
                    (consumer_package, symbol),
                    {},
                )
            )

        if len(same_package_providers) == 1:
            candidate, provider_kind = next(
                iter(same_package_providers.items())
            )
            route = (
                "same_package_annotation_reference"
                if family == "annotation"
                else "same_package_type_reference"
            )
            if add_candidate(
                candidate,
                provider_kind,
                evidence,
                resolution=route,
            ):
                stats["same_package_resolved_records"] += 1
            continue

        if len(same_package_providers) > 1:
            stats["same_package_ambiguous"] += 1
            continue

        stats["same_package_unresolved"] += 1

        # An explicit import has a higher-priority binding than a wildcard
        # package import. It blocks only wildcard fallback, not the
        # same-package route already evaluated above.
        if symbol in explicit_import_names:
            stats["explicit_import_blocked"] += 1
            continue

        wildcard_providers: Dict[str, str] = {}
        matched_packages: Set[str] = set()
        for package_name in wildcard_packages:
            providers = compatible_providers(
                package_type_provider_kinds.get((package_name, symbol), {})
            )
            if providers:
                matched_packages.add(package_name)
                wildcard_providers.update(providers)

        if len(wildcard_providers) == 1:
            candidate, provider_kind = next(iter(wildcard_providers.items()))
            route = (
                "wildcard_import_annotation_reference"
                if family == "annotation"
                else "wildcard_import_type_reference"
            )
            if add_candidate(
                candidate,
                provider_kind,
                evidence,
                resolution=route,
                imported_packages=matched_packages,
            ):
                stats["wildcard_resolved_records"] += 1
            continue

        if len(wildcard_providers) > 1:
            stats["wildcard_ambiguous"] += 1
        else:
            stats["wildcard_unresolved"] += 1

    return out, reason_counts, rejected_incompatible, stats


def _resolve_wildcard_callable_edges(
    *,
    file_id: str,
    pf: Optional[KotlinParsedFile],
    package_to_files: Mapping[str, Set[str]],
    package_callable_to_files: Mapping[Tuple[str, str], Set[str]],
    max_symbol_edges_per_file: int,
    existing_candidates: Optional[Mapping[str, List[Dict[str, object]]]] = None,
) -> Tuple[
    Dict[str, List[Dict[str, object]]],
    Dict[str, int],
    int,
    Dict[str, int],
]:
    """
    Resolve only unqualified direct calls against package-visible top-level
    callable exports constrained by an internal wildcard import.

    This is intentionally not a call graph and does not perform Kotlin
    overload, receiver, extension, or compiler semantic resolution.
    """
    out: Dict[str, List[Dict[str, object]]] = {
        target: list(records)
        for target, records in (existing_candidates or {}).items()
    }
    reason_counts: Dict[str, int] = {}
    stats: Dict[str, int] = {
        "observed": 0,
        "files_with_observations": 0,
        "no_internal_wildcard": 0,
        "consumer_shadowed": 0,
        "explicit_import_blocked": 0,
        "ignored_symbol": 0,
        "unresolved": 0,
        "ambiguous": 0,
        "resolved_records": 0,
        "resolved_new_targets": 0,
        "cap_rejected": 0,
    }
    rejected_incompatible = 0

    call_evidence = _structured_call_evidence(pf)
    if call_evidence:
        stats["files_with_observations"] = 1

    wildcard_packages = _internal_wildcard_packages(pf, package_to_files)
    consumer_names = _consumer_declared_names(pf)
    explicit_import_names = _explicit_imported_names(pf)

    for evidence in call_evidence:
        stats["observed"] += 1
        name = _call_name(evidence)

        if not name:
            continue

        if not wildcard_packages:
            stats["no_internal_wildcard"] += 1
            continue

        if name in _KOTLIN_IGNORE_SYMBOLS:
            stats["ignored_symbol"] += 1
            continue

        if (
            _call_bool(evidence, "shadowed_by_local_function")
            or _call_bool(evidence, "shadowed_by_parameter")
            or _call_bool(evidence, "shadowed_by_local_value")
            or _call_bool(evidence, "shadowed_by_property")
            or _call_bool(evidence, "shadowed_by_consumer_declaration")
            or name in consumer_names
        ):
            stats["consumer_shadowed"] += 1
            continue

        if name in explicit_import_names:
            stats["explicit_import_blocked"] += 1
            continue

        candidate_packages: Set[str] = set()
        candidates: Set[str] = set()

        for package_name in wildcard_packages:
            package_candidates = set(
                package_callable_to_files.get((package_name, name), ())
            )
            if package_candidates:
                candidate_packages.add(package_name)
                candidates.update(package_candidates)

        candidates.discard(file_id)

        compatible: Set[str] = set()
        for candidate in candidates:
            if _source_set_compatible(file_id, candidate):
                compatible.add(candidate)
            else:
                rejected_incompatible += 1

        if not compatible:
            stats["unresolved"] += 1
            continue

        if len(compatible) != 1:
            stats["ambiguous"] += 1
            continue

        candidate = next(iter(compatible))
        is_new_target = candidate not in out

        if is_new_target and len(out) >= max_symbol_edges_per_file:
            stats["cap_rejected"] += 1
            continue

        record = _call_reference_record(
            evidence,
            resolution="wildcard_top_level_callable",
            imported_packages=candidate_packages,
        )
        bucket = out.setdefault(candidate, [])

        if record not in bucket:
            bucket.append(record)
            reason_counts["wildcard_top_level_callable"] = (
                reason_counts.get("wildcard_top_level_callable", 0) + 1
            )
            stats["resolved_records"] += 1

            if is_new_target:
                stats["resolved_new_targets"] += 1

    return out, reason_counts, rejected_incompatible, stats


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def build_folder_index(
    root: Path,
    cfg,
    files: Optional[Sequence[Path]] = None,
    *,
    parsed_cache: Optional[Dict[str, KotlinParsedFile]] = None,
) -> Tuple[FolderIndex, Dict[str, KotlinParsedFile]]:
    t0 = time.perf_counter()
    root = Path(root).resolve()

    # Kotlin tests are part of the all-source graph. They are classified below
    # rather than filtered out during discovery.
    configured_include_tests = bool(getattr(cfg, "include_tests", False))
    include_kts = bool(getattr(cfg, "include_kts", True))

    mb = getattr(cfg, "max_file_bytes", None)
    if not isinstance(mb, int) or mb <= 0:
        mb = getattr(cfg, "max_bytes_per_file", None)
    max_bytes = mb if isinstance(mb, int) and mb > 0 else None

    max_symbol_edges_per_file = getattr(cfg, "kotlin_max_symbol_edges_per_file", None)
    if not isinstance(max_symbol_edges_per_file, int) or max_symbol_edges_per_file <= 0:
        max_symbol_edges_per_file = 25

    enable_symbol_edges = bool(getattr(cfg, "kotlin_enable_symbol_edges", True))

    try:
        setattr(cfg, "repo_root", str(root))
    except Exception:
        pass

    log_event("KOTLIN_FOLDER_INDEX:build_enter", root=str(root))

    explicit_files_mode = files is not None

    if files is None:
        kotlin_files = _iter_kotlin_files(
            root,
            include_tests=True,
            include_kts=include_kts,
        )

        discovered_test_files = sum(
            1 for path in kotlin_files if _is_kotlin_test_file(path, root)
        )

        log_event(
            "KOTLIN_FOLDER_INDEX:iter_files_end",
            root=str(root),
            count=len(kotlin_files),
            test_files=discovered_test_files,
            mode="full_repo",
            configured_include_tests=configured_include_tests,
        )
    else:
        suffixes = _KOTLIN_PRIMARY_EXTS | (_KOTLIN_SCRIPT_EXTS if include_kts else frozenset())
        tmp: List[Path] = []
        skipped_outside = 0
        skipped_non_kotlin = 0

        for p in files:
            try:
                ap = Path(p).resolve()
            except Exception:
                continue

            if not ap.is_file() or ap.suffix.lower() not in suffixes:
                skipped_non_kotlin += 1
                continue

            try:
                ap.relative_to(root)
                tmp.append(ap)
            except Exception:
                skipped_outside += 1

        kotlin_files = sorted(set(tmp), key=lambda x: to_posix(str(x)))
        discovered_test_files = sum(
            1 for path in kotlin_files if _is_kotlin_test_file(path, root)
        )

        log_event(
            "KOTLIN_FOLDER_INDEX:iter_files_end",
            root=str(root),
            count=len(kotlin_files),
            test_files=discovered_test_files,
            mode="bucket",
            skipped_outside=skipped_outside,
            skipped_non_kotlin=skipped_non_kotlin,
            configured_include_tests=configured_include_tests,
        )

    t_parse = time.perf_counter()

    parsed_by_rel = _parse_kotlin_files(
        root=root,
        kotlin_files=kotlin_files,
        cfg=cfg,
        parsed_cache=parsed_cache,
        explicit_files_mode=explicit_files_mode,
    )

    log_event(
        "KOTLIN_FOLDER_INDEX:parse_done",
        files=len(kotlin_files),
        parsed=len(parsed_by_rel),
        ms=int((time.perf_counter() - t_parse) * 1000),
    )

    (
        fq_decl_to_file,
        package_to_files,
        file_id_to_package,
        simple_symbol_to_files,
        package_symbol_to_files,
        package_callable_to_files,
        package_type_provider_kinds,
    ) = _build_indexes(parsed_by_rel)

    try:
        cfg.kotlin_parse_cache = dict(parsed_by_rel)
        cfg.kotlin_fq_decl_to_file = dict(fq_decl_to_file)
        cfg.kotlin_package_to_files = {k: sorted(v) for k, v in package_to_files.items()}
        cfg.kotlin_file_id_to_package = dict(file_id_to_package)
        cfg.kotlin_simple_symbol_to_files = {
            k: sorted(v) for k, v in simple_symbol_to_files.items()
        }
        cfg.kotlin_package_symbol_to_files = {
            f"{pkg}.{sym}": sorted(v)
            for (pkg, sym), v in package_symbol_to_files.items()
        }
        cfg.kotlin_package_callable_to_files = {
            f"{pkg}.{name}": sorted(v)
            for (pkg, name), v in package_callable_to_files.items()
        }
        cfg.kotlin_package_type_provider_kinds = {
            f"{pkg}.{symbol}": dict(sorted(provider_kinds.items()))
            for (pkg, symbol), provider_kinds in package_type_provider_kinds.items()
        }
    except Exception:
        pass

    files_map: Dict[str, FileEntry] = {}
    parse_issues: List[str] = []

    internal_edge_count = 0
    explicit_internal_edge_count = 0
    symbol_internal_edge_count = 0
    symbol_source_set_rejected_count = 0
    symbol_reason_totals: Dict[str, int] = {}

    wildcard_callable_observation_count = 0
    wildcard_callable_file_count = 0
    wildcard_callable_no_internal_wildcard_count = 0
    wildcard_callable_consumer_shadowed_count = 0
    wildcard_callable_explicit_import_blocked_count = 0
    wildcard_callable_ignored_symbol_count = 0
    wildcard_callable_unresolved_count = 0
    wildcard_callable_ambiguous_count = 0
    wildcard_callable_resolved_record_count = 0
    wildcard_callable_resolved_new_target_count = 0
    wildcard_callable_cap_rejected_count = 0
    wildcard_callable_source_set_rejected_count = 0

    gated_type_observation_count = 0
    gated_type_file_count = 0
    gated_type_same_package_resolved_record_count = 0
    gated_type_same_package_ambiguous_count = 0
    gated_type_same_package_unresolved_count = 0
    gated_type_wildcard_resolved_record_count = 0
    gated_type_wildcard_ambiguous_count = 0
    gated_type_wildcard_unresolved_count = 0
    gated_type_consumer_shadowed_count = 0
    gated_type_explicit_import_blocked_count = 0
    gated_type_cap_rejected_count = 0
    gated_type_source_set_rejected_count = 0

    for path in kotlin_files:
        rel = to_posix(repo_rel(path, root))
        file_id = rel
        pf = parsed_by_rel.get(rel)
        is_test_file = _is_kotlin_test_file(path, root)

        loc, sloc, comment_lines, blank_lines, comment_pct, size, mtime, hash_int, text = _read_metadata(path)
        eligible = not (isinstance(max_bytes, int) and max_bytes > 0 and size > max_bytes)

        imports_all_raw: Tuple[str, ...] = ()
        mapped: List[str] = []
        external_specs: List[str] = []
        resolved_internal_specs: Set[str] = set()

        if not eligible:
            parse_status = "skipped"
            error = f"file_too_large:{size}"
            loc_code = loc

        elif pf is None:
            parse_status = "error"
            error = "missing_from_parse_cache"
            loc_code = loc

        else:
            parse_status = "ok" if pf.parse_status == "ok" and pf.ok else (pf.parse_status or "error")
            error = pf.error
            loc_code = pf.loc_code or loc

            imports_set: Set[str] = set()
            for imp in (pf.imports or []):
                spec = normalize_kotlin_import_spec(
                    getattr(imp, "path", "") or "",
                    is_wildcard=bool(getattr(imp, "is_wildcard", False)),
                )
                if spec:
                    imports_set.add(spec)

            imports_all_raw = tuple(sorted(imports_set))

            for spec in imports_all_raw:
                results = resolve_kotlin_import(
                    spec,
                    fq_decl_to_file=fq_decl_to_file,
                    package_to_files=package_to_files,
                )

                internal_targets = [
                    to_posix(rr.resolved)
                    for rr in results
                    if rr.kind == "internal" and rr.resolved
                ]

                if internal_targets:
                    mapped.extend(internal_targets)
                    resolved_internal_specs.add(spec)
                else:
                    external_specs.append(spec)

        if parse_status != "ok":
            parse_issues.append(f"{file_id}: {error or parse_status}")

        explicit_import_edges = set(x for x in mapped if x and x != file_id)
        explicit_internal_edge_count += len(explicit_import_edges)

        symbol_edges: Set[str] = set()
        symbol_candidates: Dict[str, List[Dict[str, object]]] = {}
        construction_candidates: Dict[str, List[Dict[str, object]]] = {}
        rejected_incompatible = 0
        gated_type_stats: Dict[str, int] = {}
        wildcard_stats: Dict[str, int] = {}
        if enable_symbol_edges and eligible and parse_status == "ok":
            symbol_candidates, reason_counts, rejected_incompatible = _resolve_symbol_edges(
                file_id=file_id,
                pf=pf,
                fq_decl_to_file=fq_decl_to_file,
                file_id_to_package=file_id_to_package,
                package_to_files=package_to_files,
                simple_symbol_to_files=simple_symbol_to_files,
                package_symbol_to_files=package_symbol_to_files,
                max_symbol_edges_per_file=max_symbol_edges_per_file,
            )

            (
                symbol_candidates,
                gated_type_reason_counts,
                gated_type_rejected_incompatible,
                gated_type_stats,
            ) = _resolve_gated_type_annotation_edges(
                file_id=file_id,
                pf=pf,
                file_id_to_package=file_id_to_package,
                package_to_files=package_to_files,
                package_type_provider_kinds=package_type_provider_kinds,
                max_symbol_edges_per_file=max_symbol_edges_per_file,
                existing_candidates=symbol_candidates,
            )

            (
                symbol_candidates,
                wildcard_reason_counts,
                wildcard_rejected_incompatible,
                wildcard_stats,
            ) = _resolve_wildcard_callable_edges(
                file_id=file_id,
                pf=pf,
                package_to_files=package_to_files,
                package_callable_to_files=package_callable_to_files,
                max_symbol_edges_per_file=max_symbol_edges_per_file,
                existing_candidates=symbol_candidates,
            )

            rejected_incompatible += gated_type_rejected_incompatible
            rejected_incompatible += wildcard_rejected_incompatible
            symbol_edges = set(symbol_candidates)

            construction_candidates, construction_rejected_incompatible = (
                _resolve_construction_candidates(
                    file_id=file_id,
                    pf=pf,
                    file_id_to_package=file_id_to_package,
                    package_symbol_to_files=package_symbol_to_files,
                    simple_symbol_to_files=simple_symbol_to_files,
                    package_type_provider_kinds=package_type_provider_kinds,
                    max_symbol_edges_per_file=max_symbol_edges_per_file,
                )
            )
            rejected_incompatible += construction_rejected_incompatible

            for reason, count in reason_counts.items():
                symbol_reason_totals[reason] = (
                    symbol_reason_totals.get(reason, 0) + int(count)
                )

            for reason, count in gated_type_reason_counts.items():
                symbol_reason_totals[reason] = (
                    symbol_reason_totals.get(reason, 0) + int(count)
                )

            for reason, count in wildcard_reason_counts.items():
                symbol_reason_totals[reason] = (
                    symbol_reason_totals.get(reason, 0) + int(count)
                )

        gated_type_observation_count += int(
            gated_type_stats.get("observed", 0)
        )
        gated_type_file_count += int(
            gated_type_stats.get("files_with_observations", 0)
        )
        gated_type_same_package_resolved_record_count += int(
            gated_type_stats.get("same_package_resolved_records", 0)
        )
        gated_type_same_package_ambiguous_count += int(
            gated_type_stats.get("same_package_ambiguous", 0)
        )
        gated_type_same_package_unresolved_count += int(
            gated_type_stats.get("same_package_unresolved", 0)
        )
        gated_type_wildcard_resolved_record_count += int(
            gated_type_stats.get("wildcard_resolved_records", 0)
        )
        gated_type_wildcard_ambiguous_count += int(
            gated_type_stats.get("wildcard_ambiguous", 0)
        )
        gated_type_wildcard_unresolved_count += int(
            gated_type_stats.get("wildcard_unresolved", 0)
        )
        gated_type_consumer_shadowed_count += int(
            gated_type_stats.get("consumer_shadowed", 0)
        )
        gated_type_explicit_import_blocked_count += int(
            gated_type_stats.get("explicit_import_blocked", 0)
        )
        gated_type_cap_rejected_count += int(
            gated_type_stats.get("cap_rejected", 0)
        )
        gated_type_source_set_rejected_count += int(
            gated_type_rejected_incompatible
            if enable_symbol_edges and eligible and parse_status == "ok"
            else 0
        )

        wildcard_callable_observation_count += int(
            wildcard_stats.get("observed", 0)
        )
        wildcard_callable_file_count += int(
            wildcard_stats.get("files_with_observations", 0)
        )
        wildcard_callable_no_internal_wildcard_count += int(
            wildcard_stats.get("no_internal_wildcard", 0)
        )
        wildcard_callable_consumer_shadowed_count += int(
            wildcard_stats.get("consumer_shadowed", 0)
        )
        wildcard_callable_explicit_import_blocked_count += int(
            wildcard_stats.get("explicit_import_blocked", 0)
        )
        wildcard_callable_ignored_symbol_count += int(
            wildcard_stats.get("ignored_symbol", 0)
        )
        wildcard_callable_unresolved_count += int(
            wildcard_stats.get("unresolved", 0)
        )
        wildcard_callable_ambiguous_count += int(
            wildcard_stats.get("ambiguous", 0)
        )
        wildcard_callable_resolved_record_count += int(
            wildcard_stats.get("resolved_records", 0)
        )
        wildcard_callable_resolved_new_target_count += int(
            wildcard_stats.get("resolved_new_targets", 0)
        )
        wildcard_callable_cap_rejected_count += int(
            wildcard_stats.get("cap_rejected", 0)
        )
        wildcard_callable_source_set_rejected_count += int(
            wildcard_rejected_incompatible
            if enable_symbol_edges and eligible and parse_status == "ok"
            else 0
        )

        symbol_internal_edge_count += len(symbol_edges - explicit_import_edges)
        symbol_source_set_rejected_count += rejected_incompatible

        imports_internal = tuple(sorted(explicit_import_edges))
        symbol_internal = tuple(sorted(symbol_edges))
        imports_external_fe = tuple(sorted(set(external_specs)))

        internal_edge_count += len(imports_internal)

        imports_runtime = imports_internal
        imports_runtime_internal = imports_internal

        if pf is not None and (
            imports_external_fe
            or imports_all_raw
            or getattr(pf, "imports_all_raw", None) is None
        ):
            try:
                from dataclasses import replace as _dc_replace

                update: Dict[str, object] = {}

                if imports_external_fe:
                    update["imports_external"] = list(imports_external_fe)

                if not getattr(pf, "imports_all_raw", None) and imports_all_raw:
                    raw = [s[:-2] if s.endswith(".*") else s for s in imports_all_raw]
                    update["imports_all_raw"] = raw

                if update:
                    pf = _dc_replace(pf, **update)
                    parsed_by_rel[rel] = pf
            except Exception:
                pass

        style_counts = {
            "internal": len(imports_internal),
            "external": len(imports_external_fe),
            "explicit_internal": len(explicit_import_edges),
            "symbol_internal": len(symbol_edges - explicit_import_edges),
            "symbol_source_set_rejected": rejected_incompatible,
            "wildcard_callable_observations": int(
                wildcard_stats.get("observed", 0)
            ),
            "wildcard_callable_resolved_records": int(
                wildcard_stats.get("resolved_records", 0)
            ),
            "wildcard_callable_resolved_new_targets": int(
                wildcard_stats.get("resolved_new_targets", 0)
            ),
            "wildcard_callable_ambiguous": int(
                wildcard_stats.get("ambiguous", 0)
            ),
            "wildcard_callable_consumer_shadowed": int(
                wildcard_stats.get("consumer_shadowed", 0)
            ),
            "wildcard_callable_explicit_import_blocked": int(
                wildcard_stats.get("explicit_import_blocked", 0)
            ),
            "gated_type_observations": int(
                gated_type_stats.get("observed", 0)
            ),
            "gated_type_same_package_resolved_records": int(
                gated_type_stats.get("same_package_resolved_records", 0)
            ),
            "gated_type_wildcard_resolved_records": int(
                gated_type_stats.get("wildcard_resolved_records", 0)
            ),
            "gated_type_same_package_ambiguous": int(
                gated_type_stats.get("same_package_ambiguous", 0)
            ),
            "gated_type_wildcard_ambiguous": int(
                gated_type_stats.get("wildcard_ambiguous", 0)
            ),
            "gated_type_consumer_shadowed": int(
                gated_type_stats.get("consumer_shadowed", 0)
            ),
            "gated_type_explicit_import_blocked": int(
                gated_type_stats.get("explicit_import_blocked", 0)
            ),
        }

        kotlin_language_facts = {
            # Persist test provenance for NodeFacts/canonical merge. The final
            # summary should prefer this explicit signal over filename heuristics.
            "is_test_file": is_test_file,
            "package": getattr(pf, "package_name", None) if pf is not None else None,
            "imports_external": list(imports_external_fe),
            "classes": [
                str(getattr(d, "name", "") or "")
                for d in (getattr(pf, "classes", None) or ())
                if str(getattr(d, "name", "") or "").strip()
            ] if pf is not None else [],
            "interfaces": [
                str(getattr(d, "name", "") or "")
                for d in (getattr(pf, "interfaces", None) or ())
                if str(getattr(d, "name", "") or "").strip()
            ] if pf is not None else [],
            "objects": [
                str(getattr(d, "name", "") or "")
                for d in (getattr(pf, "objects", None) or ())
                if str(getattr(d, "name", "") or "").strip()
            ] if pf is not None else [],
            "enums": [
                str(getattr(d, "name", "") or "")
                for d in (getattr(pf, "enums", None) or ())
                if str(getattr(d, "name", "") or "").strip()
            ] if pf is not None else [],
            "annotation_classes": [
                str(getattr(d, "name", "") or "")
                for d in (getattr(pf, "annotation_classes", None) or ())
                if str(getattr(d, "name", "") or "").strip()
            ] if pf is not None else [],
            "type_aliases": [
                str(getattr(d, "name", "") or "")
                for d in (getattr(pf, "type_aliases", None) or ())
                if str(getattr(d, "name", "") or "").strip()
            ] if pf is not None else [],
            "functions": _function_names(pf) if pf is not None else [],
            "properties": _property_names(pf) if pf is not None else [],
            # Raw call observations are consumed during resolver execution and
            # intentionally omitted from the persisted folder index. Successful
            # callable evidence survives in symbol_reference_candidates, while
            # compact aggregate counters are retained in import_style_counts
            # and folder-index metadata.
            #
            # FileEntry.imports_all remains the canonical persisted import list;
            # do not mirror it under language_facts.kotlin.
            "references": {
                "type": [_reference_record(e, resolution="parser_evidence") for e in (getattr(pf, "refs_type", None) or ())],
                "supertype": [_reference_record(e, resolution="parser_evidence") for e in (getattr(pf, "refs_supertype", None) or ())],
                "annotation": [_reference_record(e, resolution="parser_evidence") for e in (getattr(pf, "refs_annotation", None) or ())],
                "qualified": [_reference_record(e, resolution="parser_evidence") for e in (getattr(pf, "refs_qualified", None) or ())],
            },
            "symbol_reference_candidates": symbol_candidates,
            "construction_candidates": construction_candidates,
            "source_set_family": _source_set_family(file_id),
        }

        fe = FileEntry(
            id=file_id,
            file=rel,
            name=Path(rel).name,
            parse_status=parse_status,

            # v1.9: preserve raw Kotlin import specs from parser.
            imports_all=imports_all_raw,

            # Graph-facing resolved internal file targets.
            imports_internal=imports_internal,
            imports_runtime=imports_runtime,
            imports_runtime_internal=imports_runtime_internal,

            symbol_internal=symbol_internal,
            imports_external=imports_external_fe,
            language_facts={
                "kotlin": kotlin_language_facts,
            },

            loc=loc if loc else None,
            sloc=loc_code if loc_code else None,
            comment_lines=comment_lines if comment_lines else None,
            blank_lines=blank_lines if blank_lines else None,
            comment_pct=comment_pct,
            size_bytes=size if size else None,
            mtime=mtime if mtime else None,
            hash=hash_int,
            import_style_counts=style_counts,
            error_snippet=error,
            eligible=eligible,
        )

        files_map[file_id] = fe
    total_loc = sum(int(getattr(fe, "loc", 0) or 0) for fe in files_map.values())
    total_sloc = sum(int(getattr(fe, "sloc", 0) or 0) for fe in files_map.values())
    total_comment_lines = sum(int(getattr(fe, "comment_lines", 0) or 0) for fe in files_map.values())
    total_blank_lines = sum(int(getattr(fe, "blank_lines", 0) or 0) for fe in files_map.values())
    comment_pct_total = (total_comment_lines / total_loc) if total_loc else None
    parsed_count = sum(1 for fe in files_map.values() if fe.parse_status == "ok")
    eligible_count = sum(1 for fe in files_map.values() if bool(getattr(fe, "eligible", True)))
    external_import_count = sum(
        len(getattr(fe, "imports_external", ()) or ())
        for fe in files_map.values()
    )
    test_file_count = sum(
        1
        for fe in files_map.values()
        if isinstance(getattr(fe, "language_facts", None), Mapping)
        and isinstance(getattr(fe, "language_facts", {}).get("kotlin"), Mapping)
        and getattr(fe, "language_facts", {}).get("kotlin", {}).get("is_test_file") is True
    )

    meta = {
        "created": str(iso_utc()),
        "root": str(to_posix(root.resolve())),
        "language": "kotlin",
        "eligible_count": str(int(eligible_count)),
        "test_file_count": str(int(test_file_count)),
        "external_import_count": str(int(external_import_count)),
        "parsed_count": str(int(parsed_count)),
        "internal_edge_count": str(int(internal_edge_count)),
        "explicit_internal_edge_count": str(int(explicit_internal_edge_count)),
        "symbol_internal_edge_count": str(int(symbol_internal_edge_count)),
        "symbol_source_set_rejected_count": str(int(symbol_source_set_rejected_count)),
        "parse_issues_count": str(len(parse_issues)),
        "total_loc": str(int(total_loc)),
        "total_sloc": str(int(total_sloc)),
        "total_comment_lines": str(int(total_comment_lines)),
        "total_blank_lines": str(int(total_blank_lines)),
        "comment_pct": str(comment_pct_total if comment_pct_total is not None else ""),
        "fq_decl_index_count": str(len(fq_decl_to_file)),
        "package_index_count": str(len(package_to_files)),
        "file_package_index_count": str(len(file_id_to_package)),
        "simple_symbol_index_count": str(len(simple_symbol_to_files)),
        "package_symbol_index_count": str(len(package_symbol_to_files)),
        "package_callable_index_count": str(len(package_callable_to_files)),
        "package_type_provider_index_count": str(
            len(package_type_provider_kinds)
        ),
        "gated_type_observation_count": str(
            int(gated_type_observation_count)
        ),
        "gated_type_file_count": str(
            int(gated_type_file_count)
        ),
        "gated_type_same_package_resolved_record_count": str(
            int(gated_type_same_package_resolved_record_count)
        ),
        "gated_type_same_package_ambiguous_count": str(
            int(gated_type_same_package_ambiguous_count)
        ),
        "gated_type_same_package_unresolved_count": str(
            int(gated_type_same_package_unresolved_count)
        ),
        "gated_type_wildcard_resolved_record_count": str(
            int(gated_type_wildcard_resolved_record_count)
        ),
        "gated_type_wildcard_ambiguous_count": str(
            int(gated_type_wildcard_ambiguous_count)
        ),
        "gated_type_wildcard_unresolved_count": str(
            int(gated_type_wildcard_unresolved_count)
        ),
        "gated_type_consumer_shadowed_count": str(
            int(gated_type_consumer_shadowed_count)
        ),
        "gated_type_explicit_import_blocked_count": str(
            int(gated_type_explicit_import_blocked_count)
        ),
        "gated_type_cap_rejected_count": str(
            int(gated_type_cap_rejected_count)
        ),
        "gated_type_source_set_rejected_count": str(
            int(gated_type_source_set_rejected_count)
        ),
        "wildcard_callable_observation_count": str(
            int(wildcard_callable_observation_count)
        ),
        "wildcard_callable_file_count": str(
            int(wildcard_callable_file_count)
        ),
        "wildcard_callable_no_internal_wildcard_count": str(
            int(wildcard_callable_no_internal_wildcard_count)
        ),
        "wildcard_callable_consumer_shadowed_count": str(
            int(wildcard_callable_consumer_shadowed_count)
        ),
        "wildcard_callable_explicit_import_blocked_count": str(
            int(wildcard_callable_explicit_import_blocked_count)
        ),
        "wildcard_callable_ignored_symbol_count": str(
            int(wildcard_callable_ignored_symbol_count)
        ),
        "wildcard_callable_unresolved_count": str(
            int(wildcard_callable_unresolved_count)
        ),
        "wildcard_callable_ambiguous_count": str(
            int(wildcard_callable_ambiguous_count)
        ),
        "wildcard_callable_resolved_record_count": str(
            int(wildcard_callable_resolved_record_count)
        ),
        "wildcard_callable_resolved_new_target_count": str(
            int(wildcard_callable_resolved_new_target_count)
        ),
        "wildcard_callable_cap_rejected_count": str(
            int(wildcard_callable_cap_rejected_count)
        ),
        "wildcard_callable_source_set_rejected_count": str(
            int(wildcard_callable_source_set_rejected_count)
        ),
    }

    if symbol_reason_totals:
        top = sorted(symbol_reason_totals.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
        meta["symbol_reason_top"] = ",".join(f"{k}:{v}" for k, v in top)

    idx = FolderIndex(schema=FOLDER_INDEX_SCHEMA, meta=meta, files=files_map)

    log_event(
        "KOTLIN_FOLDER_INDEX:build_return",
        root=str(root),
        eligible=eligible_count,
        test_files=test_file_count,
        parsed=parsed_count,
        internal_edges=internal_edge_count,
        explicit_internal_edges=explicit_internal_edge_count,
        symbol_internal_edges=symbol_internal_edge_count,
        gated_type_observations=gated_type_observation_count,
        gated_type_same_package_resolved=gated_type_same_package_resolved_record_count,
        gated_type_wildcard_resolved=gated_type_wildcard_resolved_record_count,
        parse_issues=len(parse_issues),
        total_loc=total_loc,
        total_sloc=total_sloc,
        total_comment_lines=total_comment_lines,
        total_blank_lines=total_blank_lines,
        comment_pct=comment_pct_total,
        total_ms=int((time.perf_counter() - t0) * 1000),
    )

    return idx, parsed_by_rel


def save_folder_index(idx: FolderIndex, path: Path) -> None:
    files_payload: Dict[str, dict] = {}

    for k, v in idx.files.items():
        rec = asdict(v)
        if "id" in rec:
            rec["folder_id"] = rec.pop("id")
        files_payload[k] = rec

    atomic_write_json(
        {"schema": idx.schema, "meta": dict(idx.meta), "files": files_payload},
        Path(path),
    )


def load_folder_index(path: Path) -> FolderIndex:
    data = load_json_bytes(Path(path))
    if not isinstance(data, dict) or not data:
        raise ValueError(f"Invalid or empty FolderIndex JSON at {path}")

    if data.get("schema") != FOLDER_INDEX_SCHEMA:
        raise ValueError(f"Unexpected schema: {data.get('schema')}")

    files: Dict[str, FileEntry] = {}
    files_raw = data.get("files", {}) or {}
    if not isinstance(files_raw, Mapping):
        return FolderIndex(schema=data["schema"], meta=data.get("meta", {}), files=files)

    for key, rec in files_raw.items():
        if not isinstance(rec, Mapping):
            continue

        fid = rec.get("folder_id") or rec.get("id")
        if not fid:
            raise KeyError(f"Missing 'folder_id' (or legacy 'id') in record for {key}")

        file_id = to_posix(str(fid))
        file_path = to_posix(str(rec.get("file", file_id) or file_id))

        imports_all = _tuple_strs(rec.get("imports_all", ()))
        imports_internal = _tuple_strs(rec.get("imports_internal", ()))
        imports_runtime = _tuple_strs(
            rec.get("imports_runtime", imports_internal)
        )
        imports_runtime_internal = _tuple_strs(
            rec.get(
                "imports_runtime_internal",
                rec.get("imports_runtime", imports_internal),
            )
        )
        symbol_internal = _tuple_strs(rec.get("symbol_internal", ()))
        imports_external = _tuple_strs(rec.get("imports_external", ()))
        language_facts = _mapping_or_empty(rec.get("language_facts", {}))

        files[file_id] = FileEntry(
            id=file_id,
            file=file_path,
            name=str(rec.get("name", "")),
            parse_status=str(rec.get("parse_status", "ok")),
            imports_all=imports_all,
            imports_internal=imports_internal,
            imports_runtime=imports_runtime,
            imports_runtime_internal=imports_runtime_internal,
            symbol_internal=symbol_internal,
            imports_external=imports_external,
            language_facts=language_facts,
            loc=rec.get("loc"),
            sloc=rec.get("sloc"),
            comment_lines=rec.get("comment_lines"),
            blank_lines=rec.get("blank_lines"),
            comment_pct=rec.get("comment_pct"),
            size_bytes=rec.get("size_bytes"),
            mtime=rec.get("mtime"),
            hash=rec.get("hash"),
            import_style_counts=_mapping_or_empty(
                rec.get("import_style_counts", {})
            ),
            error_snippet=rec.get("error_snippet"),
            eligible=bool(rec.get("eligible", True)),
        )

    return FolderIndex(schema=data["schema"], meta=data.get("meta", {}), files=files)
