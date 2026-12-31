# SPDX-License-Identifier: AGPL-3.0-only
# services/analyzer_engine.py
"""
The analyzer: backend/pviz_engine/saas_analyzer, the only analyzer in the application.

There is no engine selection. The former legacy analyzer (backend/saas_analyzer) and the
engine-selection settings (services/engine_identity.REMOVED_ENGINE_SETTINGS) were removed in P3
(PVIZ-RELAUNCH-005); a worker started with one of them set refuses to start
(`refuse_removed_engine_settings`), so a stale configuration cannot be mistaken for a
working one.

Only the analysis worker loads the engine (services.analyzer, called from
workers.analysis_task). The API enqueues by dotted name and never imports it.

The engine uses folder-as-root imports (`from analyzer.config import ...`), so it is
loaded by putting pviz_engine/saas_analyzer on sys.path. The loader refuses to start if
anything else already provides one of its top-level names (ENGINE_TOP_LEVEL).

While the engine runs, `engine_runtime_env()` adjusts os.environ:

  * removes helper-path overrides (HELPER_OVERRIDE_ENV). The engine would honour them
    over its own analyzer-relative helpers and skip their build-identity check;
  * points GEM_HOME/GEM_PATH at the engine's private gem directory, which holds prism
    REQUIRED_PRISM_VERSION (the image also sets them globally).

The Go standard-library source lives at the engine goextract's own GOROOT.

Some degradations are silent: an old prism, a missing GOROOT src/ or a missing
proto/prisma grammar all still report `analysis_health=complete`. `preflight()` checks
for each of them. The analysis worker runs it at start-up and refuses to take jobs
(exit 78) if any check fails; the image build runs it too.

    python -m services.analyzer_engine preflight [--json]   # exit 0 ready, 78 not ready
"""
from __future__ import annotations

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

import contextlib
import importlib.machinery
import json
import os
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from services.analysis_scope import ScopeExclusion
from services.engine_identity import ENGINE_NAME, engine_version, refuse_removed_engine_settings

EX_CONFIG = 78

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ENGINE_ROOT = BACKEND_ROOT / "pviz_engine"
ANALYZER_DIR = ENGINE_ROOT / "saas_analyzer"

# Top-level modules the engine provides when its folder is the import root.
ENGINE_TOP_LEVEL = ("adapters", "analyzer", "analyzer_store", "cli", "contracts", "core",
                    "diagnostics", "i_o")
# Some engine modules fall back to `saas_analyzer.*` imports for an alternate source
# layout. Nothing may provide that package in the application: if a run imports it,
# the output came from a second copy of the code and is refused.
FOREIGN_PACKAGE = "saas_analyzer"

# Helper locations and Java-parser settings the engine honours over its own
# analyzer-relative helpers (and their aliases). Removed while it runs.
HELPER_OVERRIDE_ENV = (
    "PVIZ_GOEXTRACT_BIN", "PVIZ_GOEXTRACT_PATH",
    "PVIZ_RUSTPARSER_BIN", "PVIZ_RUSTPARSER_CLI", "PVIZ_RUSTPARSER_CLI_PATH", "RUSTPARSER_CLI",
    "PVIZ_KOTLINPARSER_BIN", "PVIZ_KOTLINPARSER_CLI",
    "PVIZ_RUBY_EXTRACT", "PVIZ_RUBYPARSER_BIN",
    "PVIZ_JAVAPARSER_JAR", "PVIZ_JAVAPARSER_CLASSPATH", "PVIZ_JAVAPARSER_ROOT",
    "PVIZ_JAVA_PARSER_ENGINE", "PVIZ_JAVAPARSER_INVOKE_MODE", "PVIZ_JAVAPARSER_MAIN_CLASS",
    "PVIZ_JAVAPARSER_LANG", "PVIZ_JAVAPARSER_DEBUG",
)

ENGINE_GEM_HOME_ENV = "PVIZ_ENGINE_GEM_HOME"
DEFAULT_ENGINE_GEM_HOME = "/opt/pviz-ref/gems"
# The prism version the engine's Ruby extractor was validated with (Phase 1).
REQUIRED_PRISM_VERSION = "1.9.0"
# Stdlib packages whose source must be present under the engine's GOROOT.
GOROOT_SAMPLE_PACKAGES = ("runtime", "fmt", "net/http", "encoding/json", "context")


class EngineConfigError(RuntimeError):
    """The analyzer is misconfigured or cannot be loaded."""


# --------------------------------------------------------------------- engine

@dataclass(frozen=True)
class AnalyzerEngine:
    """Entry points of the engine. `runtime()` wraps every call into it."""
    name: str
    version: str
    build_llm_bundle_headless: Callable[..., Any]
    AnalyzerCfg: Callable[..., Any]
    runtime: Callable[[], contextlib.AbstractContextManager] = field(default=contextlib.nullcontext)
    # Sources the engine leaves out of the analysis (services.analysis_scope).
    scope_exclusions: Tuple[ScopeExclusion, ...] = ()


_ENGINE_LOCK = threading.Lock()
_ENGINE: Optional[AnalyzerEngine] = None


def _from_engine(module: Any) -> bool:
    origin = getattr(module, "__file__", None)
    if origin:
        paths = [origin]
    else:  # namespace package
        paths = list(getattr(module, "__path__", []) or [])
    try:
        return bool(paths) and all(Path(p).resolve().is_relative_to(ANALYZER_DIR) for p in paths)
    except OSError:
        return False


def _foreign_top_level() -> List[str]:
    """Loaded modules under an engine top-level name that don't come from the engine."""
    return sorted(name for name, mod in list(sys.modules.items())
                  if name.split(".", 1)[0] in ENGINE_TOP_LEVEL and mod is not None
                  and not _from_engine(mod))


def _shadowed_top_level() -> List[str]:
    """Engine top-level names that something outside the engine already provides."""
    out = []
    for name in ENGINE_TOP_LEVEL:
        if name in sys.modules:
            continue
        search = [p for p in sys.path if Path(p or ".").resolve() != ANALYZER_DIR]
        spec = importlib.machinery.PathFinder.find_spec(name, search)
        if spec is not None:
            out.append(f"{name} ({spec.origin or 'namespace package'})")
    return out


def load_engine() -> AnalyzerEngine:
    """The analyzer (loaded once per process). Raises EngineConfigError if it is missing
    or if another module already provides one of its top-level names."""
    global _ENGINE
    with _ENGINE_LOCK:
        if _ENGINE is not None:
            return _ENGINE
        if not (ANALYZER_DIR / "core" / "json_export.py").is_file():
            raise EngineConfigError(f"analyzer not found at {ANALYZER_DIR}")
        clashes = _foreign_top_level() + _shadowed_top_level()
        if clashes:
            raise EngineConfigError(
                "cannot load the analyzer: its top-level module names are already "
                f"provided elsewhere: {', '.join(clashes)}")
        if str(ANALYZER_DIR) not in sys.path:
            sys.path.insert(0, str(ANALYZER_DIR))

        from analyzer.config import AnalyzerCfg
        from analyzer.ignore_policy import policy_for
        from analyzer.java.java_config import JavaAnalyzerCfg
        from analyzer.java.java_folder_index import _is_test_java_path
        from core.json_export import build_llm_bundle_headless

        foreign = _foreign_top_level()
        if foreign:
            raise EngineConfigError(f"analyzer resolved modules outside {ANALYZER_DIR}: "
                                    f"{', '.join(foreign[:10])}")
        _ENGINE = AnalyzerEngine(ENGINE_NAME, engine_version(), build_llm_bundle_headless, AnalyzerCfg,
                                 engine_runtime_env,
                                 _scope_exclusions(AnalyzerCfg, JavaAnalyzerCfg, _is_test_java_path, policy_for))
        return _ENGINE


def _scope_exclusions(analyzer_cfg: Callable[[], Any], java_cfg: Callable[[], Any],
                      is_java_test: Callable[..., bool],
                      ignore_policy_for: Optional[Callable[[Path], Any]] = None) -> Tuple[ScopeExclusion, ...]:
    """Sources the engine leaves out of an analysis run with `analyzer_cfg()` (what
    services.analyzer passes).

    ignore_policy (REMEDIATION Phase 5 item 3): the engine's one ignore policy leaves out what the
    repository's own `.gitignore` ignores, vendored directories (`Pods`, `bower_components`, ..) and
    minified files (analyzer/ignore_policy.py). The pre-scan has its own, older directory list and still
    counts some of them; without this declaration a repository whose code is mostly a committed
    dependency directory would look like a materially incomplete analysis. The predicate is the
    policy's own decision for the file.

    java_test_sources: the Java bucket takes include_tests from the run's config, else from
    JavaAnalyzerCfg (core/build_pipeline/buckets.py) and drops test sources with
    `_is_test_java_path` in both of its walk modes (analyzer/java/java_folder_index.py)."""
    out: Tuple[ScopeExclusion, ...] = ()
    if ignore_policy_for is not None:
        from services.repo_scan import SUPPORTED_EXTENSIONS

        def _ignored(path: Path, root: Path) -> bool:
            try:
                rel = Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
            except ValueError:
                return False
            return ignore_policy_for(Path(root)).excluded(rel) is not None

        out += (ScopeExclusion("ignore_policy", frozenset(SUPPORTED_EXTENSIONS), _ignored),)
    if not getattr(analyzer_cfg(), "include_tests", java_cfg().include_tests):
        out += (ScopeExclusion("java_test_sources", frozenset({".java"}),
                               lambda path, root: bool(is_java_test(path, root))),)
    return out


def bundle_health(bundle_path: Any) -> str:
    """One-line summary of a bundle's self-reported health, for worker logs."""
    try:
        with open(bundle_path, encoding="utf-8") as f:
            meta = (json.load(f) or {}).get("meta") or {}
        degradations = meta.get("pipeline_degradations") or []
        degraded = sorted(str(r.get("language")) for r in (meta.get("language_analysis") or [])
                          if isinstance(r, dict) and r.get("degraded"))
        return (f"analysis_health={meta.get('analysis_health', 'unknown')} "
                f"pipeline_degradations={len(degradations)} degraded_languages={','.join(degraded) or 'none'}")
    except Exception as e:
        swallowed("services/analyzer_engine:bundle_health", e)
        return f"unavailable ({type(e).__name__})"


# ---------------------------------------------------------------- engine runtime

def engine_gem_home() -> str:
    return (os.environ.get(ENGINE_GEM_HOME_ENV) or "").strip() or DEFAULT_ENGINE_GEM_HOME


def engine_env_changes() -> Dict[str, Optional[str]]:
    """os.environ changes for an engine run (None = remove the variable)."""
    gem_home = engine_gem_home()
    changes: Dict[str, Optional[str]] = {name: None for name in HELPER_OVERRIDE_ENV}
    changes.update({"GEM_HOME": gem_home, "GEM_PATH": gem_home})
    return changes


_ENV_LOCK = threading.RLock()


@contextlib.contextmanager
def engine_runtime_env() -> Iterator[None]:
    """Apply engine_env_changes() to os.environ, restore it afterwards, and fail if the
    engine imported a second copy of itself (FOREIGN_PACKAGE) while it ran."""
    with _ENV_LOCK:
        foreign_loaded_before = FOREIGN_PACKAGE in sys.modules
        saved = {name: os.environ.get(name) for name in engine_env_changes()}
        try:
            for name, value in engine_env_changes().items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            yield
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
        if not foreign_loaded_before and FOREIGN_PACKAGE in sys.modules:
            raise EngineConfigError(f"the analyzer imported a {FOREIGN_PACKAGE} package (an alternate-layout "
                                    "import fallback ran); refusing its output")


# --------------------------------------------------------------------- preflight

def _check(checks: List[Dict[str, Any]], name: str, ok: bool, detail: Any) -> None:
    checks.append({"check": name, "ok": bool(ok), "detail": detail})


def _run_ruby_prism(gem_home: str) -> str:
    env = dict(os.environ, GEM_HOME=gem_home, GEM_PATH=gem_home)
    proc = subprocess.run(["ruby", "-rprism", "-e", "print Prism::VERSION"], capture_output=True,
                          text=True, timeout=30, env=env, check=False)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or "").strip()[:300] or f"ruby exited {proc.returncode}")
    return proc.stdout.strip()


def preflight() -> Dict[str, Any]:
    """Readiness of the engine in this image. Never raises."""
    checks: List[Dict[str, Any]] = []
    try:
        engine = load_engine()
        _check(checks, "engine_import", True,
               {"root": str(ANALYZER_DIR), "build": engine.build_llm_bundle_headless.__module__,
                "version": engine.version})
    except Exception as e:
        _check(checks, "engine_import", False, f"{type(e).__name__}: {e}")
        return {"engine": ENGINE_NAME, "ok": False, "checks": checks}

    with engine_runtime_env():
        _preflight_helpers(checks)
        _preflight_languages(checks)
        _preflight_prism(checks)
        _preflight_goroot(checks)
    _preflight_grammars(checks)
    return {"engine": ENGINE_NAME, "version": engine.version, "ok": all(c["ok"] for c in checks),
            "checks": checks}


def _preflight_helpers(checks: List[Dict[str, Any]]) -> None:
    try:
        from analyzer import helper_build_identity as hbi
        from analyzer.go.go_helper_resolution import resolve_trusted_goextract_bin
        from analyzer.helper_resolution import HELPER_SPECS, SOURCE_ANALYZER_RELATIVE, resolve_helper
        from analyzer.java.java_parse.javaparser_engine import _jar_path

        resolved: Dict[str, Any] = {}
        go_bin, go_src = resolve_trusted_goextract_bin()
        resolved["goextract"] = (go_bin, go_src)
        for key in ("kotlinparser_cli", "pviz-ruby-extract", "rustparser_cli"):
            r = resolve_helper(HELPER_SPECS[key])
            resolved[key] = (r.path, r.source)
        resolved["javaparser_cli"] = (_jar_path(), SOURCE_ANALYZER_RELATIVE)
        bad = {k: f"{src}: {p}" for k, (p, src) in resolved.items()
               if src != SOURCE_ANALYZER_RELATIVE or p is None
               or not Path(p).resolve().is_relative_to(ENGINE_ROOT)}
        _check(checks, "helpers_resolve_analyzer_relative", not bad,
               bad or {k: str(Path(p).relative_to(ENGINE_ROOT)) for k, (p, _) in resolved.items()})

        identities = hbi.check(ENGINE_ROOT)
        verdicts = {f"{i.key}:{Path(i.path).relative_to(ENGINE_ROOT)}": i.verdict for i in identities}
        keys = {i.key for i in identities}
        missing = sorted(set(hbi.COMPILED_HELPERS) - keys)
        not_fresh = {k: v for k, v in verdicts.items() if v != hbi.VERDICT_FRESH}
        _check(checks, "helper_build_identity_fresh", not missing and not not_fresh,
               {"verdicts": verdicts, "missing": missing})
    except Exception as e:
        _check(checks, "helpers", False, f"{type(e).__name__}: {e}")


def _preflight_languages(checks: List[Dict[str, Any]]) -> None:
    try:
        from core.language_engine_status import SUPPORTED_LANGUAGES, build_language_engine_status

        rows = build_language_engine_status(sorted(SUPPORTED_LANGUAGES))
        bad = {r["language"]: f"{r['availability']}/{r['fidelity']}: {r['reason']}"[:300] for r in rows
               if r.get("availability") != "available" or r.get("fidelity") != "full" or r.get("degraded")}
        _check(checks, "language_engines_full", not bad and bool(rows),
               bad or {r["language"]: r["engine_used"] for r in rows})
    except Exception as e:
        swallowed("services/analyzer_engine:_preflight_languages", e)
        _check(checks, "language_engines_full", False, f"{type(e).__name__}: {e}")


def _preflight_prism(checks: List[Dict[str, Any]]) -> None:
    gem_home = engine_gem_home()
    try:
        version = _run_ruby_prism(gem_home)
        _check(checks, "ruby_prism_version", version == REQUIRED_PRISM_VERSION,
               {"version": version, "required": REQUIRED_PRISM_VERSION, "gem_home": gem_home})
    except Exception as e:
        _check(checks, "ruby_prism_version", False, f"{type(e).__name__}: {e}")


def _preflight_goroot(checks: List[Dict[str, Any]]) -> None:
    try:
        from analyzer.go.go_external_symbols import resolve_goroot
        from analyzer.go.go_helper_resolution import resolve_trusted_goextract_bin

        go_bin, _ = resolve_trusted_goextract_bin()
        goroot, source = resolve_goroot(None, go_bin)
        missing = [p for p in GOROOT_SAMPLE_PACKAGES if goroot is None or not (goroot / "src" / p).is_dir()]
        version = ""
        if goroot is not None and (goroot / "VERSION").is_file():
            version = (goroot / "VERSION").read_text(encoding="utf-8", errors="ignore").splitlines()[0].strip()
        _check(checks, "go_stdlib_source", goroot is not None and not missing,
               {"goroot": str(goroot), "source": source, "version": version, "missing": missing})
    except Exception as e:
        swallowed("services/analyzer_engine:_preflight_goroot", e)
        _check(checks, "go_stdlib_source", False, f"{type(e).__name__}: {e}")


def _preflight_grammars(checks: List[Dict[str, Any]]) -> None:
    try:
        from services.grammar_check import REQUIRED_GRAMMARS, verify

        problems = verify()
        _check(checks, "tree_sitter_grammars", not problems,
               problems or {"grammars": len(REQUIRED_GRAMMARS), "includes": ["proto", "prisma"]})
    except Exception as e:
        _check(checks, "tree_sitter_grammars", False, f"{type(e).__name__}: {e}")


def verify_engine_or_exit(component: str) -> str:
    """Startup guard for the analysis worker. Returns the engine version.

    Exits 78 if a removed engine-selection setting is present, or if the preflight fails.
    The preflight runs in a child process so the worker (and every job it forks) starts
    without the engine loaded. There is no fallback: no other analyzer exists."""
    refuse_removed_engine_settings(component)
    try:
        proc = subprocess.run([sys.executable, "-m", "services.analyzer_engine", "preflight", "--json"],
                              cwd=str(BACKEND_ROOT), capture_output=True, text=True, timeout=600, check=False)
        report = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except Exception as e:
        swallowed("services/analyzer_engine:verify_engine_or_exit", e)
        proc, report = None, {"error": f"{type(e).__name__}: {e}"}
    if proc is None or proc.returncode != 0 or not report.get("ok"):
        print(f"[{component}] FATAL: the analyzer ({ANALYZER_DIR}) is not ready; refusing to start "
              f"(its output would silently degrade).", file=sys.stderr)
        for c in report.get("checks", []):
            if not c.get("ok"):
                print(f"[{component}]   - {c['check']}: {json.dumps(c['detail'])[:500]}", file=sys.stderr)
        if "error" in report:
            print(f"[{component}]   - preflight: {report['error']}", file=sys.stderr)
        elif proc is not None and proc.stderr.strip():
            print(f"[{component}]   - preflight stderr: {proc.stderr.strip()[-500:]}", file=sys.stderr)
        raise SystemExit(EX_CONFIG)
    version = report.get("version") or engine_version()
    print(f"[{component}] analyzer: {version} ({ANALYZER_DIR}); preflight OK: "
          f"{', '.join(c['check'] for c in report['checks'])}", flush=True)
    return version


def record_helper_identity(toolchains_dir: Path) -> List[Dict[str, Any]]:
    """Build time only: record the identity of the helpers backend/Dockerfile just
    built into pviz_engine/tools/HELPER_BUILD_IDENTITY.json, the way the engine's
    own `helper_build_identity build` does. Records for artifacts that are not on
    disk (the engine's Windows builds) are kept as they are.

    toolchains_dir/<helper>.txt holds two lines: the toolchain, then the build command."""
    load_engine()
    from analyzer import helper_build_identity as hbi

    kotlin_bin = "tools/kotlinparser_cli/build/install/kotlinparser_cli/bin/kotlinparser_cli"
    built = [
        ("goextract", "tools/goextract/goextract"),
        ("rustparser_cli", "tools/rustparser_cli/target/release/rustparser_cli"),
        ("javaparser_cli", "tools/javaparser_cli/build/libs/pviz-javaparser-cli-all.jar"),
        ("kotlinparser_cli", kotlin_bin),
        # installDist also writes the Windows launcher into the image; it is checked like the launcher above, so it is
        # recorded with the rebuilt sources too (a kept record would carry the previous sources' digest)
        ("kotlinparser_cli", kotlin_bin + ".bat"),
        # LANGUAGE-EXPANSION-01: the C# extractor (identity = its deterministic assembly)
        ("pviz-csharp-extract", "tools/csharpextract/bin/pviz-csharp-extract.dll"),
    ]
    new = []
    for key, rel in built:
        if key not in hbi.COMPILED_HELPERS or not (toolchains_dir / f"{key}.txt").is_file():
            continue  # an engine / image without this helper (older engine revisions)
        if rel.endswith(".bat") and not (ENGINE_ROOT / rel).is_file():
            continue  # a Gradle install without the Windows launcher
        toolchain, command = (toolchains_dir / f"{key}.txt").read_text(encoding="utf-8").splitlines()[:2]
        platform = hbi.artifact_platform(ENGINE_ROOT / rel)
        new.append(hbi._record(key, platform, rel, toolchain.strip(), command.strip(), ENGINE_ROOT))
    replaced = {(r["helper"], r["path"]) for r in new}
    kept = [r for r in hbi.load_manifest(ENGINE_ROOT).get("artifacts", [])
            if (r.get("helper"), r.get("path")) not in replaced]
    hbi._write_manifest(kept + new, ENGINE_ROOT)
    return new


def main(argv: List[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "preflight"
    if cmd == "record-helper-identity" and len(argv) == 3:
        for r in record_helper_identity(Path(argv[2])):
            print(f"recorded {r['helper']:16s} {r['platform']:7s} {r['sha256'][:16]} {r['path']}")
        return 0
    if cmd != "preflight":
        print(f"usage: {argv[0]} preflight [--json] | record-helper-identity <toolchains-dir>", file=sys.stderr)
        return 2
    report = preflight()
    if "--json" in argv:
        print(json.dumps(report, indent=2, default=str))
    else:
        for c in report["checks"]:
            print(f"{'ok  ' if c['ok'] else 'FAIL'} {c['check']}: {json.dumps(c['detail'], default=str)[:300]}")
        print(f"ENGINE_PREFLIGHT={'PASS' if report['ok'] else 'FAIL'} ({report.get('version', ENGINE_NAME)})")
    return 0 if report["ok"] else EX_CONFIG


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
