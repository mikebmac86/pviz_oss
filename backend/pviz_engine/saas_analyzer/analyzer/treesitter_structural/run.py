# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/treesitter_structural/run.py
"""Bucket runners and engine probes of the tree-sitter structural languages (analyzer/bucket_languages.py):
`cpp` (C / C++), `swift`, `scala`. A runner builds the fact document in-process (extract.py) and writes the
artifact set with the shared structural builder; the run is a syntax-mode analysis (no type checker)."""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import time
from pathlib import Path
from typing import Any, Dict, List

_COMMENTS = (("//",), ("/*", "*/"))
_GRAMMARS = {"cpp": ("c", "cpp"), "swift": ("swift",), "scala": ("scala",)}


def _run(language: str, *, scan_root: Path, artifact_dir: Path, files: List[Path]) -> Dict[str, Any]:
    from analyzer.structural.artifacts import build_artifacts
    from analyzer.structural.bucket import _empty_artifacts, _log, _rel_paths
    from analyzer.structural.model import StructuralModel

    from .extract import build_facts

    t0 = time.time()
    artifact_dir = Path(artifact_dir)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    sources = _rel_paths(Path(scan_root), files)
    if not sources:
        _empty_artifacts(artifact_dir, language, language)
        return {"meta": {"files_requested": 0}}
    try:
        facts = build_facts(language, sources)
    except Exception as e:
        _empty_artifacts(artifact_dir, language, language)
        return {"meta": {"error": f"{type(e).__name__}: {str(e)[:300]}", "files_requested": len(sources)}}
    clang: Dict[str, Any] = {}
    macros = facts.pop("_macros", None)
    if language == "cpp":
        # 2026-12-03: the calls are bound by clang's front end where it can parse the unit without a build; the
        # syntax rows stay wherever it cannot (clang_refine.py)
        from .clang_refine import refine

        clang = refine(facts, Path(scan_root), sources, macros or ())
    model = StructuralModel.from_facts(facts, language=language, in_scope=sources)
    del facts
    counts = build_artifacts(model, scan_root=Path(scan_root), artifact_dir=artifact_dir, bucket=language,
                             sources=sources, comment_syntax=_COMMENTS)
    missing = sorted(set(sources) - set(model.files))
    coverage = {"files_requested": len(sources), "files_failed": counts["parse"]["error"] + len(missing),
                "files_with_warnings": counts["parse"]["recovered"], "analysis_mode": model.mode,
                **{k: v for k, v in clang.items() if isinstance(v, (int, str, bool))}}
    _log(f"{language.upper()}:bucket_done", files=len(sources), mode=model.mode, call_status=counts["call_status"],
         edges=counts["edges"], total_s=round(time.time() - t0, 2))
    return {"meta": {"coverage": coverage, "counts": counts, "helper": model.helper,
                     "total_s": round(time.time() - t0, 2)}}


def analyze_files_cpp(*, scan_root: Path, artifact_dir: Path, files: List[Path], cfg: Any = None) -> Dict[str, Any]:
    return _run("cpp", scan_root=scan_root, artifact_dir=artifact_dir, files=files)


def analyze_files_swift(*, scan_root: Path, artifact_dir: Path, files: List[Path], cfg: Any = None) -> Dict[str, Any]:
    return _run("swift", scan_root=scan_root, artifact_dir=artifact_dir, files=files)


def analyze_files_scala(*, scan_root: Path, artifact_dir: Path, files: List[Path], cfg: Any = None) -> Dict[str, Any]:
    return _run("scala", scan_root=scan_root, artifact_dir=artifact_dir, files=files)


def _probe(language: str):
    """Full when the language's verified grammars load."""
    from core.language_engine_status import (
        AVAILABILITY_AVAILABLE, AVAILABILITY_UNAVAILABLE, ENGINE_KIND_IN_PROCESS, FIDELITY_FULL, FIDELITY_UNAVAILABLE,
        EngineStatus,
    )

    problem = None
    try:
        import tree_sitter_language_pack as tslp

        for g in _GRAMMARS[language]:
            tslp.get_parser(g).parse("x")
    except Exception as e:
        swallowed("analyzer/treesitter_structural/run:_probe", e)
        problem = f"grammar unavailable: {type(e).__name__}: {str(e)[:200]}"
    if problem is None and language == "cpp":
        # 2026-12-03: C / C++ calls are bound by clang's front end when libclang and the toolchain's headers are
        # here (clang_refine.py); without them the analysis is the syntax one, and the status says which
        from .clang_refine import availability

        missing = availability()
        if missing is None:
            return EngineStatus(configured_engine="tree-sitter+clang", engine_used="tree-sitter+clang",
                                engine_kind=ENGINE_KIND_IN_PROCESS, availability=AVAILABILITY_AVAILABLE,
                                fidelity=FIDELITY_FULL, degraded=False,
                                reason="tree-sitter grammars c, cpp load; calls bound by clang without a build "
                                       "(clang-no-build analysis)")
        return EngineStatus(configured_engine="tree-sitter+clang", engine_used="tree-sitter",
                            engine_kind=ENGINE_KIND_IN_PROCESS, availability=AVAILABILITY_AVAILABLE,
                            fidelity=FIDELITY_FULL, degraded=False,
                            reason=f"tree-sitter grammars c, cpp load (syntax-mode analysis: {missing})")
    if problem is None:
        return EngineStatus(configured_engine="tree-sitter", engine_used="tree-sitter", engine_kind=ENGINE_KIND_IN_PROCESS,
                            availability=AVAILABILITY_AVAILABLE, fidelity=FIDELITY_FULL, degraded=False,
                            reason=f"tree-sitter grammars {', '.join(_GRAMMARS[language])} load (syntax-mode analysis)")
    return EngineStatus(configured_engine="tree-sitter", engine_used="none", engine_kind=ENGINE_KIND_IN_PROCESS,
                        availability=AVAILABILITY_UNAVAILABLE, fidelity=FIDELITY_UNAVAILABLE, degraded=True,
                        reason=problem, affected_capabilities=(f"{language}_nodes", f"{language}_edges",
                                                               f"{language}_call_graph"))


def probe_cpp():
    return _probe("cpp")


def probe_swift():
    return _probe("swift")


def probe_scala():
    return _probe("scala")
