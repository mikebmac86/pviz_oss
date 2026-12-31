# SPDX-License-Identifier: AGPL-3.0-only
# saas_analyzer/analyzer/java/canonical_java.py
from __future__ import annotations

"""
Canonical Java naming and import-resolution helpers.

Import-resolution contract:
  - Explicit type imports resolve to the declaring internal file when known.
  - Static imports resolve to their owning internal type when known.
  - Non-static package wildcard imports never fan out to every file in a
    package. They resolve only through parser-provided, fully qualified
    reference evidence supplied via refs_fq.
"""

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Set


@dataclass(frozen=True)
class ResolveResult:
    kind: str                 # "internal" | "external"
    spec: str                 # normalized import spec
    resolved: Optional[str]   # internal file_id when internal
    reason: str = ""


def normalize_java_import_spec(
    target: str,
    *,
    is_wildcard: bool,
    is_static: bool,
) -> str:
    """
    Normalize Java import syntax.

    Canonical representation:
      - wildcard: "<target>.*"
      - static:   "static:<target>" or "static:<target>.*"

    The function tolerates callers that already include a wildcard suffix or
    a static prefix, preventing duplicate forms such as "static:static:..."
    or "...*.*".

    Examples:
        normalize_java_import_spec(
            "io.kestra.cli.App",
            is_wildcard=False,
            is_static=False,
        )
        -> "io.kestra.cli.App"

        normalize_java_import_spec(
            "io.kestra.cli",
            is_wildcard=True,
            is_static=False,
        )
        -> "io.kestra.cli.*"

        normalize_java_import_spec(
            "io.kestra.core.utils.Rethrow",
            is_wildcard=True,
            is_static=True,
        )
        -> "static:io.kestra.core.utils.Rethrow.*"
    """
    base = (target or "").strip()
    if not base:
        return ""

    if base.startswith("static:"):
        is_static = True
        base = base[len("static:"):].strip()
    elif base.startswith("static "):
        is_static = True
        base = base[len("static "):].strip()

    if base.endswith(".*"):
        is_wildcard = True
        base = base[:-2].strip()

    if not base:
        return ""

    normalized = f"{base}.*" if is_wildcard else base
    return f"static:{normalized}" if is_static else normalized


# ---------------------------------------------------------------------------
# Java-specific canonicalization helpers
# ---------------------------------------------------------------------------

def derive_package_from_path(file_path: str) -> Optional[str]:
    """
    Derive Java package from a conventional source path.

    Examples:
        "kestra-develop/cli/src/main/java/io/kestra/cli/AbstractCommand.java"
        -> "io.kestra.cli"

        "kestra-develop/core/src/test/java/io/kestra/core/utils/TestUtils.java"
        -> "io.kestra.core.utils"

    Returns None when the path does not follow a recognized Java source-root
    convention.
    """
    normalized = (file_path or "").replace("\\", "/")

    for java_src in (
        "/src/main/java/",
        "/src/test/java/",
        "/src/integrationTest/java/",
        "/src/integration-test/java/",
        "/src/it/java/",
    ):
        if java_src not in normalized:
            continue

        after_java = normalized.split(java_src, 1)[1]
        if "/" not in after_java:
            return None

        package_path = after_java.rsplit("/", 1)[0].strip("/")
        return package_path.replace("/", ".") if package_path else None

    return None


def derive_classname_from_path(file_path: str) -> Optional[str]:
    """
    Extract a simple Java source-file class name.

    Examples:
        "kestra-develop/cli/src/main/java/io/kestra/cli/AbstractCommand.java"
        -> "AbstractCommand"
    """
    normalized = (file_path or "").replace("\\", "/")
    if normalized.endswith(".java"):
        return normalized.rsplit("/", 1)[-1][:-5] or None
    return None


def build_fq_typename(
    package: str,
    classname: str,
    inner_class: Optional[str] = None,
) -> str:
    """
    Build a fully-qualified Java type name.

    Examples:
        build_fq_typename("io.kestra.cli", "AbstractCommand")
        -> "io.kestra.cli.AbstractCommand"

        build_fq_typename("io.kestra.cli", "AbstractCommand", "LogLevel")
        -> "io.kestra.cli.AbstractCommand.LogLevel"
    """
    if not package or not classname:
        return ""

    fq = f"{package}.{classname}"
    if inner_class:
        fq = f"{fq}.{inner_class}"
    return fq


def resolve_java_type_name(
    name: str,
    *,
    package: Optional[str],
    imports_structured: Optional[Iterable[Dict[str, object]]],
    type_to_file: Dict[str, str],
) -> Optional[str]:
    """
    Best-effort, non-speculative resolution of a declared/used Java type name
    (as it appears in `extends`, `implements`, object-creation, or general
    type-usage evidence) to an internal file id.

    Resolution order, each step requiring a concrete match (never a guess):
      1. The name is already a fully-qualified type present in type_to_file.
      2. The name is a simple identifier matching the target of a non-wildcard,
         non-static import whose target resolves internally.
      3. The name is a simple identifier declared in the file's own package.

    PVIZ-152 (PASS-51): a single-type import of the simple name DECIDES it
    (JLS 6.4.1: it shadows same-package types). An import naming an external
    / unknown type therefore yields None -- never a same-package fallback
    (`import org.ext.Base; class Y extends Base` is not `o.b.Base`).

    Wildcard imports are intentionally not consulted here: a type reachable
    only through `import a.b.*` cannot be attributed to one specific type
    without parser-resolved FQ evidence (see resolve_java_import), and
    guessing would misattribute an edge.

    Returns the internal file id, or None when no safe resolution exists.
    """
    nm = (name or "").strip()
    if not nm:
        return None

    direct = type_to_file.get(nm)
    if direct:
        return direct

    if "." in nm:
        # Looks already-qualified but unknown to us; do not guess partial
        # matches against the type index.
        return None

    for imp in imports_structured or ():
        if not isinstance(imp, dict):
            continue
        if imp.get("is_wildcard") or imp.get("is_static"):
            continue
        target = str(imp.get("target") or "").strip()
        if target and target.rsplit(".", 1)[-1] == nm:
            return type_to_file.get(target) or None

    pkg = (package or "").strip()
    if pkg:
        hit = type_to_file.get(f"{pkg}.{nm}")
        if hit:
            return hit

    return None


def canonicalize_java_nodefacts(nodefacts: dict) -> dict:
    """
    Enhance Java NodeFacts with package and declaration FQ-name information.

    Existing parser-provided declared_types_fq values are preserved. FQ names
    are derived only when that richer source evidence is absent.
    """
    enhanced_nodes = {}

    for file_id, node in nodefacts.get("nodes", {}).items():
        enhanced = dict(node)

        if not enhanced.get("package"):
            derived_pkg = derive_package_from_path(str(file_id))
            if derived_pkg:
                enhanced["package"] = derived_pkg

        package = enhanced.get("package")
        current_fq = [
            str(value).strip()
            for value in (enhanced.get("declared_types_fq") or [])
            if str(value).strip()
        ]

        if not current_fq and package and enhanced.get("declared_types"):
            fq_names: List[str] = []

            for dtype in enhanced["declared_types"]:
                simple = str(dtype).strip()
                if not simple:
                    continue

                if simple.startswith(f"{package}."):
                    fq_name = simple
                elif "." in simple:
                    outer, inner = simple.split(".", 1)
                    fq_name = build_fq_typename(package, outer, inner)
                else:
                    fq_name = build_fq_typename(package, simple)

                if fq_name:
                    fq_names.append(fq_name)

            enhanced["declared_types_fq"] = sorted(set(fq_names))
        elif current_fq:
            enhanced["declared_types_fq"] = sorted(set(current_fq))

        enhanced_nodes[file_id] = enhanced

    result = dict(nodefacts)
    result["nodes"] = enhanced_nodes
    return result


def build_type_to_file_mapping(nodefacts: dict) -> Dict[str, str]:
    """
    Build FQ type name -> file_id mapping from enhanced Java NodeFacts.
    """
    type_to_file: Dict[str, str] = {}

    for file_id, node in nodefacts.get("nodes", {}).items():
        for fq_type in node.get("declared_types_fq", []) or []:
            fq = str(fq_type).strip()
            if fq:
                type_to_file[fq] = file_id

    return type_to_file


def build_package_to_files_mapping(nodefacts: dict) -> Dict[str, Set[str]]:
    """
    Build package name -> internal Java file IDs mapping.
    """
    package_to_files: Dict[str, Set[str]] = {}

    for file_id, node in nodefacts.get("nodes", {}).items():
        package = str(node.get("package") or "").strip()
        if package:
            package_to_files.setdefault(package, set()).add(file_id)

    return package_to_files


def canonicalize_java_folder_index(folder_index: dict, nodefacts: dict) -> dict:
    """
    Add compatibility resolution information to a Java FolderIndex payload.

    This helper does not create new dependencies. It maps existing resolved
    internal file IDs to the types declared in those files.
    """
    file_to_types: Dict[str, List[str]] = {}

    for file_id, node in nodefacts.get("nodes", {}).items():
        types = [
            str(value).strip()
            for value in (node.get("declared_types_fq") or [])
            if str(value).strip()
        ]
        if types:
            file_to_types[file_id] = sorted(set(types))

    enhanced_files = {}

    for key, file_data in folder_index.get("files", {}).items():
        enhanced = dict(file_data)

        imports_internal_files = enhanced.get("imports_internal", []) or []
        enhanced["imports_internal_files"] = imports_internal_files

        resolved_types: List[str] = []
        for internal_file in imports_internal_files:
            resolved_types.extend(file_to_types.get(internal_file, []))

        enhanced["imports_internal_resolved"] = sorted(set(resolved_types))
        enhanced_files[key] = enhanced

    result = dict(folder_index)
    result["files"] = enhanced_files
    return result


# ---------------------------------------------------------------------------
# Import resolution
# ---------------------------------------------------------------------------

def _split_normalized_import_spec(spec: str) -> tuple[bool, bool, str]:
    """
    Return:
      is_static, is_wildcard, base_target
    """
    value = (spec or "").strip()
    is_static = value.startswith("static:")

    if is_static:
        value = value[len("static:"):].strip()

    is_wildcard = value.endswith(".*")
    if is_wildcard:
        value = value[:-2].strip()

    return is_static, is_wildcard, value


def _stable_refs(refs_fq: Optional[Iterable[str]]) -> List[str]:
    if not refs_fq:
        return []

    return sorted(
        {
            str(ref).strip()
            for ref in refs_fq
            if ref is not None and str(ref).strip()
        }
    )


def _wildcard_reference_targets(
    *,
    package: str,
    refs_fq: Optional[Iterable[str]],
    type_to_file: Dict[str, str],
    package_to_files: Dict[str, Set[str]],
) -> List[str]:
    """
    Resolve a package-on-demand import only through concrete resolved references.

    A Java `import a.b.*` does not prove dependence on every source file in
    package `a.b`; it only makes types from that package available by simple
    name. We therefore require:
      1. a parser-resolved FQ reference,
      2. that reference to map to an internal type, and
      3. the resolved type's file to belong to the imported package.

    Checking file membership in package_to_files avoids matching types in a
    subpackage merely because their FQ name shares a string prefix.
    """
    package_files = package_to_files.get(package)
    if not package_files:
        return []

    targets: List[str] = []

    for ref_fq in _stable_refs(refs_fq):
        file_id = type_to_file.get(ref_fq)
        if file_id and file_id in package_files:
            targets.append(file_id)

    return sorted(set(targets))


def resolve_java_import(
    spec: str,
    *,
    type_to_file: Dict[str, str],
    package_to_files: Dict[str, Set[str]],
    refs_fq: Optional[Iterable[str]] = None,
) -> List[ResolveResult]:
    """
    Resolve one normalized Java import conservatively.

    Rules:
      - explicit type import:
          resolve to the declaring internal file when known;
      - explicit/static member import:
          resolve to the owning type when known;
      - static wildcard import:
          resolve to the concrete owner type when known;
      - package wildcard import:
          resolve only to internal types proven by refs_fq; never expand to
          every file in the package.

    `refs_fq` is optional to maintain compatibility with existing callers.
    Without it, package wildcard imports remain unresolved and will be
    classified by the caller as internal-unresolved or external metadata.

    Examples:
        resolve_java_import(
            "io.kestra.core.plugins.PluginManager",
            type_to_file={
                "io.kestra.core.plugins.PluginManager":
                    "core/.../PluginManager.java"
            },
            package_to_files={},
        )
        -> [ResolveResult(kind="internal", ..., resolved="core/.../PluginManager.java")]

        resolve_java_import(
            "io.kestra.cli.*",
            type_to_file={
                "io.kestra.cli.App": "cli/.../App.java",
                "io.kestra.cli.Hidden": "cli/.../Hidden.java",
            },
            package_to_files={
                "io.kestra.cli": {
                    "cli/.../App.java",
                    "cli/.../Hidden.java",
                }
            },
            refs_fq=["io.kestra.cli.App"],
        )
        -> [ResolveResult(
               kind="internal",
               spec="io.kestra.cli.*",
               resolved="cli/.../App.java",
               reason="wildcard_resolved_reference",
           )]
    """
    normalized = (spec or "").strip()
    if not normalized:
        return []

    is_static, is_wildcard, base = _split_normalized_import_spec(normalized)
    if not base:
        return [
            ResolveResult(
                kind="external",
                spec=normalized,
                resolved=None,
                reason="empty_import_target",
            )
        ]

    if is_static:
        # A static wildcard's target is an owner type, not a package.
        if is_wildcard:
            owner_file = type_to_file.get(base)
            if owner_file:
                return [
                    ResolveResult(
                        kind="internal",
                        spec=normalized,
                        resolved=owner_file,
                        reason="static_wildcard_owner",
                    )
                ]

            return [
                ResolveResult(
                    kind="external",
                    spec=normalized,
                    resolved=None,
                    reason="static_wildcard_owner_not_found",
                )
            ]

        # Static explicit import may be represented as:
        #   static:com.acme.Flags.ENABLED
        # so first try it directly, then try the owner type.
        direct_file = type_to_file.get(base)
        if direct_file:
            return [
                ResolveResult(
                    kind="internal",
                    spec=normalized,
                    resolved=direct_file,
                    reason="static_direct_type",
                )
            ]

        if "." in base:
            owner = base.rsplit(".", 1)[0]
            owner_file = type_to_file.get(owner)
            if owner_file:
                return [
                    ResolveResult(
                        kind="internal",
                        spec=normalized,
                        resolved=owner_file,
                        reason="static_member_owner",
                    )
                ]

        return [
            ResolveResult(
                kind="external",
                spec=normalized,
                resolved=None,
                reason="static_owner_not_found",
            )
        ]

    if is_wildcard:
        targets = _wildcard_reference_targets(
            package=base,
            refs_fq=refs_fq,
            type_to_file=type_to_file,
            package_to_files=package_to_files,
        )

        if targets:
            return [
                ResolveResult(
                    kind="internal",
                    spec=normalized,
                    resolved=file_id,
                    reason="wildcard_resolved_reference",
                )
                for file_id in targets
            ]

        return [
            ResolveResult(
                kind="external",
                spec=normalized,
                resolved=None,
                reason="package_wildcard_requires_resolved_reference",
            )
        ]

    # Explicit non-static type import.
    file_id = type_to_file.get(base)
    if file_id:
        return [
            ResolveResult(
                kind="internal",
                spec=normalized,
                resolved=file_id,
                reason="explicit_type",
            )
        ]

    return [
        ResolveResult(
            kind="external",
            spec=normalized,
            resolved=None,
            reason="type_not_found",
        )
    ]
