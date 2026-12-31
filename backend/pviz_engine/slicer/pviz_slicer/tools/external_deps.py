# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.external_deps
===============================

What does the repository depend on that it does not contain? (REMEDIATION Phase 5 item 4)

Reads the per-file import facts of the bundle's `folders` section (`imports_external`, split by the analyzer
into `imports_stdlib` and `imports_third_party` where the language has that distinction) and groups them by
PACKAGE. The bundle's own `import_summary` lists the 20 most used third-party packages and names them by
the first dotted segment (`java` for `java.util.List`); this slice lists all of them, names a package the
way its ecosystem does, and says which files use it.

Package of an import, by the importing file's language:

  JavaScript / TypeScript   `@scope/name` or `name` (the part before the first sub-path); `node:x` is stdlib
  Python                    the first dotted segment
  Java / Kotlin             the first two segments (`java.util`, `com.google`), three for `com.` / `org.` / `io.`
  Go                        `host/owner/repo` for a hosted path, the first segment for the standard library
  Rust                      the crate (first `::` segment)
  C#                        the first two segments (`System.Collections`)
  PHP                       the first two segments of the namespace
  Ruby                      the first path segment of the require

Counts are imports as written, not resolved artefacts: an import of a package the repository does not
declare in a manifest looks the same as one it does.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set

from ..loader import BundleGraph

SCHEMA = "pviz.slice.external_deps.v1"
KINDS = ("third_party", "stdlib", "all")
_JS = {"js", "jsx", "ts", "tsx", "mjs", "cjs", "javascript", "typescript", "typescript_javascript"}


def _language_of(graph: BundleGraph, file_id: str, entry: Mapping[str, Any]) -> str:
    node = graph.nodes.get(file_id)
    lang = str(getattr(node, "language", "") or entry.get("language") or entry.get("lang") or "").lower()
    if lang:
        return lang
    ext = file_id.rsplit(".", 1)[-1].lower() if "." in file_id else ""
    return {"py": "python", "go": "go", "rs": "rust", "java": "java", "kt": "kotlin", "kts": "kotlin",
            "rb": "ruby", "cs": "csharp", "php": "php"}.get(ext, "javascript" if ext in _JS else ext)


def package_of(spec: str, language: str) -> str:
    s = str(spec or "").strip()
    lang = language.lower()
    if not s:
        return ""
    if lang in _JS:
        if s.startswith("node:"):
            return s.split("/", 1)[0]
        parts = s.split("/")
        return "/".join(parts[:2]) if s.startswith("@") and len(parts) >= 2 else parts[0]
    if lang == "go":
        parts = s.split("/")
        return "/".join(parts[:3]) if "." in parts[0] and len(parts) >= 3 else parts[0]
    if lang == "rust":
        return s.split("::", 1)[0]
    if lang == "ruby":
        return s.split("/", 1)[0]
    if lang == "php":
        parts = [p for p in s.replace("/", "\\").split("\\") if p]
        return "\\".join(parts[:2])
    if lang in ("java", "kotlin", "csharp"):
        parts = s.split(".")
        n = 3 if lang != "csharp" and parts[0] in ("com", "org", "io", "net") else 2
        return ".".join(parts[:n])
    return s.split(".", 1)[0]


def build_external_deps_slice(
    graph: BundleGraph,
    *,
    kind: str = "third_party",
    language: Optional[Sequence[str]] = None,
    path_prefix: Optional[str] = None,
    package: Optional[str] = None,
    top_n: int = 100,
    sample_files: int = 5,
) -> Dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}, got {kind!r}")
    files = (graph.folders or {}).get("files") if isinstance(graph.folders, Mapping) else None
    if not isinstance(files, Mapping):
        raise ValueError("this bundle has no folders.files section (per-file import facts)")
    langs = {str(x).lower() for x in (language or ()) if x}
    prefix = (path_prefix or "").replace("\\", "/").strip("/")

    usage: Counter = Counter()
    pkg_files: Dict[str, Set[str]] = {}
    pkg_kind: Dict[str, Set[str]] = {}
    pkg_langs: Dict[str, Set[str]] = {}
    pkg_specs: Dict[str, Counter] = {}
    files_seen = files_with_external = 0
    totals: Counter = Counter()

    for module_id, entry in sorted(files.items()):
        if not isinstance(entry, Mapping):
            continue
        file_id = str(entry.get("file") or module_id)
        if prefix and not (file_id == prefix or file_id.startswith(prefix + "/")):
            continue
        lang = _language_of(graph, file_id, entry)
        if langs and lang not in langs:
            continue
        files_seen += 1
        third = [s for s in entry.get("imports_third_party") or [] if isinstance(s, str) and s]
        std = [s for s in entry.get("imports_stdlib") or [] if isinstance(s, str) and s]
        ext = [s for s in entry.get("imports_external") or [] if isinstance(s, str) and s]
        if not third and not std:
            third = ext                   # a language without the stdlib split: every external import
        totals["third_party"] += len(third)
        totals["stdlib"] += len(std)
        chosen = []
        if kind in ("third_party", "all"):
            chosen += [(s, "third_party") for s in third]
        if kind in ("stdlib", "all"):
            chosen += [(s, "stdlib") for s in std]
        if chosen:
            files_with_external += 1
        for spec, k in chosen:
            pkg = package_of(spec, lang)
            if not pkg or (package and pkg != package):
                continue
            usage[pkg] += 1
            pkg_files.setdefault(pkg, set()).add(file_id)
            pkg_kind.setdefault(pkg, set()).add(k)
            pkg_langs.setdefault(pkg, set()).add(lang)
            pkg_specs.setdefault(pkg, Counter())[spec] += 1

    ranked = sorted(usage, key=lambda p: (-len(pkg_files[p]), -usage[p], p))
    limit = max(0, int(top_n))
    rows: List[Dict[str, Any]] = []
    for pkg in ranked[:limit]:
        fl = sorted(pkg_files[pkg])
        rows.append({
            "package": pkg,
            "kind": sorted(pkg_kind[pkg]),
            "languages": sorted(pkg_langs[pkg]),
            "file_count": len(fl),
            "import_count": int(usage[pkg]),
            "files": fl if package else fl[:max(0, int(sample_files))],
            "files_truncated": (not package) and len(fl) > max(0, int(sample_files)),
            "imports_as_written": [{"import": s, "count": n} for s, n in pkg_specs[pkg].most_common(10)],
        })
    return {
        "schema": SCHEMA,
        "summary": {
            "packages": len(ranked),
            "packages_returned": len(rows),
            "packages_truncated": len(ranked) > len(rows),
            "files_considered": files_seen,
            "files_with_selected_imports": files_with_external,
            "imports_third_party": int(totals["third_party"]),
            "imports_stdlib": int(totals["stdlib"]),
            "by_language": dict(sorted(Counter(name for p in ranked for name in pkg_langs[p]).items())),
        },
        "packages": rows,
        "filters": {"kind": kind, "language": sorted(langs) or None, "path_prefix": prefix or None,
                    "package": package, "top_n": limit},
        "notes": [
            "Imports as written in source, grouped by package name; not a resolved dependency list or an SBOM.",
            "A language without a standard-library split reports every external import as third_party.",
        ],
    }
