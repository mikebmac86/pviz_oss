# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/go/go_package_identity.py
"""
Package-qualified Go identity substrate (PVIZ-078 / PVIZ-079, PASS-63).

One shared answer to "which package does this file belong to, and what does
qualifier `q` mean in this file", built once from a go_call_graph._GoIndex
(the same file -> package / import-qualifier tables every Go resolver
already uses -- no second resolution scheme). Consumers:

  * go_interface_satisfaction.GoInterfaceModel (PVIZ-077) -- owner and
    signature identity;
  * analyzer_store.method_ownership.build_go_method_ownership (PVIZ-078) --
    package-qualified receiver owner identity and cross-package embedding
    supertypes;
  * go_call_graph (PVIZ-079) -- the import path behind an external
    qualifier, handed to the external-symbol provider.

Identity
--------
- Package key: the canonical Go package id (directory). A directory holding
  two package clauses (`foo` + external test package `foo_test`) is split
  into `pkg[foo]` / `pkg[foo_test]` so their declarations never merge.
- Owner identity: `<package key>.<TypeName>` -- never a bare simple name, so
  two packages may declare the same type name without sharing identity.
- External qualifier: the normalized import path of a non-internal import
  (alias, or the import path's last element).
"""
from __future__ import annotations

import re

from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from analyzer.go.go_canonical import normalize_import_spec

REF_INTERNAL = "internal"
REF_EXTERNAL = "external"


class GoPackageIdentity:
    def __init__(self, gidx: Any) -> None:
        self.file_pkg_key: Dict[str, str] = {}
        self.pkg_id_target_key: Dict[str, Optional[str]] = {}
        self.file_internal_q: Dict[str, Dict[str, str]] = {}
        self.file_external_q: Dict[str, Dict[str, str]] = {}
        # pkg_key -> internal package keys it imports
        self.pkg_imports: Dict[str, Set[str]] = {}
        # pkg_key -> type name -> number of declarations seen
        self.declared_types: Dict[str, Dict[str, int]] = {}
        self._build(gidx)

    def _build(self, gidx: Any) -> None:
        parsed = getattr(gidx, "file_parsed", {}) or {}
        file_pkg = getattr(gidx, "file_pkg", {}) or {}
        names_by_pkg: Dict[str, Set[str]] = {}
        for rel_file in sorted(file_pkg):
            gp = parsed.get(rel_file)
            pname = str(getattr(gp, "package", "") or "") if gp is not None else ""
            names_by_pkg.setdefault(file_pkg[rel_file], set()).add(pname)

        for pkg_id, names in names_by_pkg.items():
            non_test = sorted(n for n in names if not n.endswith("_test"))
            if len(names) == 1:
                self.pkg_id_target_key[pkg_id] = pkg_id
            elif len(non_test) == 1:
                self.pkg_id_target_key[pkg_id] = f"{pkg_id}[{non_test[0]}]"
            else:
                self.pkg_id_target_key[pkg_id] = None  # importer target ambiguous

        file_qualifiers = getattr(gidx, "file_qualifiers", {}) or {}
        for rel_file in sorted(file_pkg):
            pkg_id = file_pkg[rel_file]
            gp = parsed.get(rel_file)
            pname = str(getattr(gp, "package", "") or "") if gp is not None else ""
            key = pkg_id if len(names_by_pkg.get(pkg_id, ())) <= 1 else f"{pkg_id}[{pname}]"
            self.file_pkg_key[rel_file] = key

            iq = dict(file_qualifiers.get(rel_file, {}) or {})
            self.file_internal_q[rel_file] = iq
            imported = self.pkg_imports.setdefault(key, set())
            for q in iq:
                target = self.import_target_key(rel_file, q)
                if target:
                    imported.add(target)
            ext: Dict[str, str] = {}
            for imp in (getattr(gp, "imports", None) or ()) if gp is not None else ():
                if not isinstance(imp, Mapping):
                    continue
                spec = normalize_import_spec(str(imp.get("path") or ""))
                alias = str(imp.get("name") or "").strip()
                if not spec or alias in ("_", "."):
                    continue
                for q in ([alias] if alias else default_import_qualifiers(spec)):
                    if q and q not in iq:
                        ext.setdefault(q, spec)
            self.file_external_q[rel_file] = ext

            if gp is None:
                continue
            types = self.declared_types.setdefault(key, {})
            seen_here: Set[str] = set()
            for td in getattr(gp, "type_decls", None) or ():
                if isinstance(td, Mapping) and td.get("name"):
                    seen_here.add(str(td["name"]))
                    types[str(td["name"])] = types.get(str(td["name"]), 0) + 1
            for sym in getattr(gp, "symbols", None) or ():
                # older parse output without type_decls
                if isinstance(sym, Mapping) and sym.get("kind") == "type" and sym.get("name"):
                    name = str(sym["name"])
                    if name not in seen_here:
                        seen_here.add(name)
                        types[name] = types.get(name, 0) + 1

    def import_target_key(self, rel_file: str, qualifier: str) -> Optional[str]:
        """Package key of an INTERNAL import qualifier in `rel_file`, or None."""
        pkg_id = self.file_internal_q.get(rel_file, {}).get(qualifier)
        if not pkg_id:
            return None
        return self.pkg_id_target_key.get(pkg_id, pkg_id)

    def external_import_path(self, rel_file: str, qualifier: str) -> Optional[str]:
        """Import path behind a NON-internal qualifier in `rel_file`, or None
        (internal, unknown, blank or dot import)."""
        if not qualifier or qualifier in self.file_internal_q.get(rel_file, {}):
            return None
        return self.file_external_q.get(rel_file, {}).get(qualifier)

    def owner_identity(self, rel_file: str, type_name: str) -> Optional[str]:
        """`<package key>.<TypeName>` for a type declared in `rel_file`'s
        own package, or None when the file is not indexed."""
        key = self.file_pkg_key.get(rel_file)
        if not key or not type_name:
            return None
        return f"{key}.{type_name}"

    def resolve_type_ref(self, rel_file: str, qualifier: str, name: str) -> Optional[Tuple[str, str]]:
        """Exact package-qualified meaning of the type reference `name` /
        `qualifier.name` written in `rel_file`:

          (REF_INTERNAL, "<package key>.<name>") -- the target package
              declares `name` exactly once (or the old parse format only
              lists it);
          (REF_EXTERNAL, "<import path>")       -- the qualifier is a
              non-internal import;
          None -- unknown qualifier, dot import, ambiguous importer target,
              undeclared or multiply-declared name (never guessed)."""
        if not name:
            return None
        if qualifier:
            target = self.import_target_key(rel_file, qualifier)
            if target is None:
                ext = self.external_import_path(rel_file, qualifier)
                return (REF_EXTERNAL, ext) if ext else None
        else:
            target = self.file_pkg_key.get(rel_file)
            if not target:
                return None
        if self.declared_types.get(target, {}).get(name) != 1:
            return None
        return (REF_INTERNAL, f"{target}.{name}")


def build_go_package_identity(*, idx: Any, bp: Any, module_path: Optional[str], repo_root: Any,
                              go_index: Any = None) -> GoPackageIdentity:
    from pathlib import Path

    from analyzer.go.go_call_graph import _build_go_index

    # go_index: the analysis's shared _GoIndex (fork patch 0028, EL02 Gate E); None builds it.
    gidx = go_index if go_index is not None else _build_go_index(idx=idx, bp=bp, module_path=module_path, repo_root=Path(repo_root))
    return GoPackageIdentity(gidx)


class _ParseCacheIndex:
    """Minimal _GoIndex stand-in for callers that only hold a
    {file id: parsed file} cache: package = the file's directory, no
    import is known to be internal."""

    def __init__(self, parse_cache: Mapping[str, Any]) -> None:
        self.file_pkg: Dict[str, str] = {}
        self.file_parsed: Dict[str, Any] = {}
        self.file_qualifiers: Dict[str, Dict[str, str]] = {}
        for rel_file, gp in (parse_cache or {}).items():
            if gp is None or str(getattr(gp, "parse_status", "") or "") == "error":
                continue
            rel = str(rel_file).replace("\\", "/")
            self.file_pkg[str(rel_file)] = rel.rsplit("/", 1)[0] if "/" in rel else "."
            self.file_parsed[str(rel_file)] = gp


def fallback_go_package_identity(parse_cache: Mapping[str, Any]) -> GoPackageIdentity:
    return GoPackageIdentity(_ParseCacheIndex(parse_cache))


_MAJOR_VERSION_ELEMENT = re.compile(r"^v[0-9]+$")


def default_import_qualifiers(spec: str) -> List[str]:
    """Qualifiers an UN-aliased import of a non-repository package may be
    referenced by: the path's last element (the pre-F02 rule) and, for a
    Go-modules major-version suffix (`github.com/labstack/echo/v4`,
    `github.com/go-chi/chi/v5`), the element before it -- the package name
    such modules declare (FW-12, campaign PVIZ-FRAMEWORK-20261020 pass F02;
    `golang.org/x/tools` ImportPathToAssumedName's version rule only)."""
    parts = [p for p in (spec or "").split("/") if p]
    if not parts:
        return []
    out = [parts[-1]]
    if len(parts) >= 2 and _MAJOR_VERSION_ELEMENT.match(parts[-1]):
        out.append(parts[-2])
    return out
