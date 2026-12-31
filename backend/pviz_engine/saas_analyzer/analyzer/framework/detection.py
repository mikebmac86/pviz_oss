# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/detection.py
"""
Framework detection (FP01 `FRAMEWORK_DETECTED`, FW-02, pass F01).

For one language run: every manifest scope of the language's ecosystem that
holds at least one of the run's source files gets one Detection per catalog
framework with evidence:

  EXACT      a manifest dependency (own manifest or an ancestor workspace
             root) AND >= 1 import of the framework in the scope's source
             files; for a toolchain stdlib framework (Go net/http) an import
             inside a module scope (go.mod) is enough
  AMBIGUOUS  manifest dependency only (declared, never imported), or import
             only (no manifest declares it)

Never evidence: files under vendor/ node_modules/ third_party/ (a vendored
copy is an EXTERNAL `vendored_copy` diagnostics row), an in-repo package
that shares a framework's leaf name, a substring of a specifier.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer.framework import catalog
from analyzer.framework.imports import file_imports
from analyzer.framework.manifests import (
    LANGUAGE_ECOSYSTEM,
    ManifestIndex,
    build_manifest_index,
    is_vendored,
    rel_posix,
)
from analyzer_store import framework_facts as ff

# Bounded evidence: every manifest row, the first N importing files.
MAX_IMPORT_EVIDENCE = 5


def _read(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception as _exc:
        swallowed("analyzer/framework/detection:_read", _exc)
        return None


class DetectionResult:
    def __init__(self) -> None:
        self.detections: List[Dict[str, Any]] = []
        self.diagnostics: List[Dict[str, Any]] = []
        # (framework key, scope) -> status, for registrar proof by adapters
        self.status_by_scope: Dict[Tuple[str, str], str] = {}
        self.manifests: Optional[ManifestIndex] = None

    def detected(self, framework: str, scope: str) -> Optional[str]:
        return self.status_by_scope.get((framework, scope))

    def detected_for_file(self, framework: str, rel_file: str, ecosystem: str) -> Optional[str]:
        """Detection status of `framework` in the manifest scope holding
        `rel_file` (None: not detected there)."""
        if self.manifests is None:
            return None
        scope = self.manifests.scope_for(ecosystem, rel_file) or "."
        return self.detected(framework, scope)


def detect_frameworks(
    *,
    language: str,
    scan_root: Path,
    files: Iterable[Any],
    manifests: Optional[ManifestIndex] = None,
    texts: Optional[Mapping[str, str]] = None,
) -> DetectionResult:
    """`files`: the language run's source files (absolute paths or
    repo-relative ids). `texts`: optional rel id -> source already read."""
    res = DetectionResult()
    eco = LANGUAGE_ECOSYSTEM.get(language)
    specs = catalog.frameworks_for_language(language)
    if eco is None or not specs:
        return res
    root = Path(scan_root)
    idx = manifests if manifests is not None else build_manifest_index(root)
    res.manifests = idx

    rel_files: List[str] = []
    for f in files:
        p = Path(str(f))
        rel = rel_posix(p if p.is_absolute() else root / p, root)
        rel_files.append(rel)
    rel_files = sorted(set(rel_files))

    # scope -> framework -> [(file, spec)]
    imports_by_scope: Dict[str, Dict[str, List[Tuple[str, str]]]] = {}
    scopes_with_files: Set[str] = set()
    vendored_hits: Dict[str, Set[str]] = {}
    for rel in rel_files:
        if is_vendored(rel):
            for fw in specs:
                text = (texts or {}).get(rel)
                if text is None:
                    text = _read(root / rel) or ""
                if any(catalog.import_matches(fw, s) for s in file_imports(language, text)) or any(
                    ("/" + p.strip("/") + "/") in ("/" + rel) for p in fw.imports if "/" in p.strip("/")
                ):
                    vendored_hits.setdefault(fw.key, set()).add(rel)
            continue
        scope = idx.scope_for(eco, rel) or "."
        scopes_with_files.add(scope)
        text = (texts or {}).get(rel)
        if text is None:
            text = _read(root / rel)
        if not text:
            continue
        found = file_imports(language, text)
        if not found:
            continue
        for fw in specs:
            hits = [s for s in found if catalog.import_matches(fw, s)]
            if hits:
                imports_by_scope.setdefault(scope, {}).setdefault(fw.key, []).append((rel, hits[0]))

    has_module_manifest = set(idx.scopes(eco))
    for scope in sorted(scopes_with_files):
        deps = idx.visible_deps(eco, scope)
        for fw in specs:
            dep_hits = [d for d in deps if catalog.package_matches(fw, d.coordinate)]
            imp = sorted(imports_by_scope.get(scope, {}).get(fw.key, ()))
            manifest_hit = bool(dep_hits)
            import_hit = bool(imp)
            if not manifest_hit and not import_hit:
                continue
            if (manifest_hit and import_hit) or (fw.stdlib and import_hit and scope in has_module_manifest):
                status = ff.EXACT
            else:
                status = ff.AMBIGUOUS
            evidence: List[Dict[str, Any]] = []
            for d in sorted(dep_hits, key=lambda d: (d.file, d.coordinate)):
                ev: Dict[str, Any] = {"kind": "manifest", "file": d.file, "spec": d.coordinate}
                if d.version_spec:
                    ev["version_spec"] = d.version_spec
                evidence.append(ev)
            for rel, spec in imp[:MAX_IMPORT_EVIDENCE]:
                evidence.append({"kind": "import", "file": rel, "spec": spec})
            if len(imp) > MAX_IMPORT_EVIDENCE:
                evidence.append({"kind": "import_files_total", "count": len(imp)})
            versions = sorted({d.version for d in dep_hits if d.version})
            specs_v = sorted({d.version_spec for d in dep_hits if d.version_spec})
            res.detections.append(ff.make_detection(
                framework=fw.key, family=fw.family, language=language, scope=scope, status=status,
                evidence=evidence,
                version=versions[0] if len(versions) == 1 else None,
                version_spec=specs_v[0] if len(specs_v) == 1 and not versions else None,
            ))
            res.status_by_scope[(fw.key, scope)] = status

    # Vendored copies (Go vendor/modules.txt + vendored source files).
    if eco == "go":
        for scope, mods in sorted(idx.vendored_go_modules.items()):
            for fw in specs:
                for mod in mods:
                    if catalog.package_matches(fw, mod):
                        vendored_hits.setdefault(fw.key, set()).add(f"{scope}/vendor/modules.txt".lstrip("./") if scope != "." else "vendor/modules.txt")
    for key in sorted(vendored_hits):
        for rel in sorted(vendored_hits[key]):
            res.diagnostics.append({
                "framework": key,
                "language": language,
                "kind": "FRAMEWORK_DETECTED",
                "status": ff.EXTERNAL,
                "reason": "vendored_copy",
                "site": {"file": rel},
                "raw": rel,
                "rule": "detection.vendored_copy",
            })
    return res
