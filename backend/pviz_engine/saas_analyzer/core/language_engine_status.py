# SPDX-License-Identifier: AGPL-3.0-only
# core/language_engine_status.py
"""
Per-language analyzer engine observability (PVIZ-015 / PVIZ-029).

Several non-Python languages depend on an external helper (a compiled CLI or
a script requiring an interpreter) that may or may not actually be available
on the host running the analyzer. Historically, when a helper was missing,
the affected language simply produced few/no symbols with no bundle-visible
signal explaining why - a consuming agent could not tell "this repo has no
Go code" apart from "this repo has Go code but the Go helper could not run
on this host".

This module probes, once per run, which concrete engine each supported
language would use / did use on *this* host, and renders a small
deterministic per-language status record for every language actually
present in the analyzed repository. It intentionally does not spawn
subprocesses: engine availability is derived from the same lookup rules the
real dispatchers use (env var / PATH / repo-relative tool paths), which is
enough to answer "would this engine run here" without the cost or risk of
actually invoking external binaries just to build a status report.

Portability (PVIZ-240): the records are bundle content, so they never carry
the analyzer's own install location. A path under the analyzer backend root
(the deployed helpers, the bundled jar) is rendered analyzer-relative as
`<analyzer>/tools/...`; absolute helper paths stay in the run log. Paths
outside the analyzer (system interpreters, explicit operator overrides) are
host facts and stay as resolved.

Output feeds:
  - meta.language_analysis (this module's primary product)
  - core.degradation.DegradationCollector, for languages whose configured
    engine is unavailable/degraded on this host (so meta.analysis_health
    reflects it too)
"""

from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import os
import sys
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from analyzer.language_registry import (
    FAMILY_TO_CANONICAL as _DISCOVERY_LANG_TO_CANONICAL,
    CANONICAL_LANGUAGES as SUPPORTED_LANGUAGES,
)

# ---------------------------------------------------------------------------
# Contract vocabulary
# ---------------------------------------------------------------------------

ENGINE_KIND_NATIVE = "native"
ENGINE_KIND_IN_PROCESS = "in_process"
ENGINE_KIND_EXTERNAL = "external"
ENGINE_KIND_FALLBACK = "fallback"
ENGINE_KIND_UNAVAILABLE = "unavailable"

FIDELITY_FULL = "full"
FIDELITY_REDUCED = "reduced"
FIDELITY_UNAVAILABLE = "unavailable"

AVAILABILITY_AVAILABLE = "available"
AVAILABILITY_UNAVAILABLE = "unavailable"

# _DISCOVERY_LANG_TO_CANONICAL: discovery-manifest "lang" family values ->
# canonical language names used in this contract (and already used elsewhere
# in the bundle, e.g. node "lang"). SUPPORTED_LANGUAGES: the set of languages
# this contract reports on. Other discovery-manifest languages
# (json/yaml/markdown/css/...) are not analyzer engines and are intentionally
# out of scope. Both are derived from the single canonical registry
# (PVIZ-016) so they cannot drift from discovery/buckets/export.


@dataclass(frozen=True)
class EngineStatus:
    configured_engine: str
    engine_used: str
    engine_kind: str
    availability: str
    fidelity: str
    degraded: bool
    reason: str
    affected_capabilities: Tuple[str, ...] = ()
    # PVIZ-157: the trusted-resolved interpreter (JVM / ruby) an external
    # engine runs under; only emitted for engines that need one.
    interpreter: Optional[Dict[str, Any]] = None

    def to_dict(self, language: str) -> Dict[str, Any]:
        out = {
            "language": language,
            "configured_engine": self.configured_engine,
            "engine_used": self.engine_used,
            "engine_kind": self.engine_kind,
            "availability": self.availability,
            "fidelity": self.fidelity,
            "degraded": self.degraded,
            "reason": self.reason,
            "affected_capabilities": list(self.affected_capabilities),
        }
        if self.interpreter is not None:
            out["interpreter"] = dict(self.interpreter)
        return out


def _env(name: str) -> str:
    v = os.environ.get(name)
    return v.strip() if isinstance(v, str) else ""


def _backend_root() -> Path:
    # core/language_engine_status.py -> core/ -> backend/saas_analyzer/ -> backend/
    return Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# Python - always available (stdlib ast, in-process)
# ---------------------------------------------------------------------------

def _probe_python() -> EngineStatus:
    return EngineStatus(
        configured_engine="python_ast",
        engine_used="python_ast",
        engine_kind=ENGINE_KIND_NATIVE,
        availability=AVAILABILITY_AVAILABLE,
        fidelity=FIDELITY_FULL,
        degraded=False,
        reason="stdlib ast module; always available in-process, no external helper required",
    )


# ---------------------------------------------------------------------------
# TypeScript / JavaScript - in-process tree-sitter via tree-sitter-language-pack
# ---------------------------------------------------------------------------

def _probe_ts_js() -> EngineStatus:
    try:
        import tree_sitter_language_pack as _pack  # type: ignore
        from tree_sitter_language_pack import get_parser  # type: ignore

        get_parser("javascript")
        get_parser("typescript")
        get_parser("tsx")
    except Exception as e:
        return EngineStatus(
            configured_engine="tree_sitter_language_pack",
            engine_used="unavailable",
            engine_kind=ENGINE_KIND_UNAVAILABLE,
            availability=AVAILABILITY_UNAVAILABLE,
            fidelity=FIDELITY_UNAVAILABLE,
            degraded=True,
            reason=f"tree-sitter-language-pack unavailable in-process: {type(e).__name__}: {str(e)[:160]}",
            affected_capabilities=("symbol extraction", "import graph", "JSX/TSX parsing"),
        )

    return EngineStatus(
        configured_engine="tree_sitter_language_pack",
        engine_used="tree_sitter_language_pack",
        engine_kind=ENGINE_KIND_IN_PROCESS,
        availability=AVAILABILITY_AVAILABLE,
        fidelity=FIDELITY_FULL,
        degraded=False,
        reason="tree-sitter-language-pack parsers (javascript/typescript/tsx) initialized in-process",
    )


# ---------------------------------------------------------------------------
# Interpreters (PVIZ-157) - JVM for Java/Kotlin, ruby for the Ruby extractor
# ---------------------------------------------------------------------------

def _interpreter_status_resolution(key: str, language: str):
    """The interpreter `language`'s bucket executed in this run when recorded,
    else the resolution of that language's cfg pin (PVIZ-214: recorded by the
    buckets even when the pin is unusable, which never falls through),
    otherwise the same trusted resolution the runners use unpinned (explicit env, JAVA_HOME, then the PATH's absolute
    entries). The scanned repository is never consulted."""
    from analyzer.helper_resolution import (
        INTERPRETER_SPECS, configured_interpreter, executed_helper, resolve_interpreter,
    )

    executed = executed_helper(key, scope=language)
    if executed is not None:
        return executed, True
    configured = configured_interpreter(language, key)
    if configured is not None:
        return configured, False
    return resolve_interpreter(INTERPRETER_SPECS[key]), False


def _interpreter_record(key: str, language: str) -> Dict[str, Any]:
    res, executed = _interpreter_status_resolution(key, language)
    return {
        "key": key,
        "path": str(res.path) if res.available else None,
        "source": res.source,
        "executed": executed,
    }


def _interpreter_found_text(key: str, language: str) -> str:
    res, executed = _interpreter_status_resolution(key, language)
    verb = "executed" if executed else "resolved"
    return f"{res.path} ({verb}, source: {res.source})"


# ---------------------------------------------------------------------------
# Java - auto/javaparser/regex, mirrors analyzer/java/java_parse/engine.py
# ---------------------------------------------------------------------------

def _java_engine_choice() -> str:
    v = _env("PVIZ_JAVA_PARSER_ENGINE").lower() or "auto"
    return v if v in {"auto", "regex", "javaparser"} else "auto"


def _javaparser_jar_path() -> Tuple[Optional[Path], str]:
    """
    PVIZ-030: resolve the JavaParser CLI fat jar the same way
    analyzer/java/java_parse/javaparser_engine.py._jar_path() does:

      1. PVIZ_JAVAPARSER_JAR env override, if set.
      2. Repo-relative autodiscovery: backend/tools/javaparser_cli/build/libs/pviz-javaparser-cli-all.jar
    """
    jar = _env("PVIZ_JAVAPARSER_JAR")
    if jar:
        jar_path = Path(jar).expanduser()
        try:
            jar_path = jar_path.resolve()
        except Exception:
            pass
        if not jar_path.exists() or not jar_path.is_file():
            return None, f"PVIZ_JAVAPARSER_JAR points to a missing file: {jar_path}"
        return jar_path, f"javaparser CLI jar resolved from PVIZ_JAVAPARSER_JAR: {jar_path}"

    candidate = _backend_root() / "tools" / "javaparser_cli" / "build" / "libs" / "pviz-javaparser-cli-all.jar"
    if candidate.exists() and candidate.is_file():
        # PVIZ-247: a jar with a stale recorded build identity is never
        # selected implicitly (javaparser_engine._repo_relative_jar_candidate).
        from analyzer.helper_build_identity import artifact_identity

        ident = artifact_identity("javaparser_cli", candidate, _backend_root())
        if ident.stale:
            return None, (
                f"{ident.reason}; it is never selected implicitly -- rebuild it from the current source "
                "(see tools/HELPER_PACKAGING.md) or set PVIZ_JAVAPARSER_JAR"
            )
        return candidate, f"javaparser CLI jar found at repo-relative path: {candidate}"

    return None, (
        "PVIZ_JAVAPARSER_JAR is not set and no bundled jar was found at the expected "
        f"repo-relative path ({candidate})"
    )


def _javaparser_available() -> Tuple[bool, str]:
    jar_path, why = _javaparser_jar_path()
    if jar_path is None:
        return False, why

    java, _ = _interpreter_status_resolution("java_runtime", "java")
    if not java.available:
        return False, f"JavaParser CLI requires a JVM: {java.reason}"

    return True, f"{why} and java runtime {_interpreter_found_text('java_runtime', 'java')}"


def _probe_java() -> EngineStatus:
    choice = _java_engine_choice()

    if choice == "regex":
        return EngineStatus(
            configured_engine="regex",
            engine_used="regex",
            engine_kind=ENGINE_KIND_FALLBACK,
            availability=AVAILABILITY_AVAILABLE,
            fidelity=FIDELITY_REDUCED,
            degraded=True,
            reason="PVIZ_JAVA_PARSER_ENGINE=regex explicitly configured; regex engine lacks type resolution and classpath-aware references",
            affected_capabilities=("fully-qualified type resolution", "classpath-aware references", "AST-based parse-error detection"),
        )

    available, why = _javaparser_available()

    if choice == "javaparser":
        if available:
            return EngineStatus(
                configured_engine="javaparser",
                engine_used="javaparser",
                engine_kind=ENGINE_KIND_EXTERNAL,
                availability=AVAILABILITY_AVAILABLE,
                fidelity=FIDELITY_FULL,
                degraded=False,
                reason=why,
            )
        return EngineStatus(
            configured_engine="javaparser",
            engine_used="unavailable",
            engine_kind=ENGINE_KIND_UNAVAILABLE,
            availability=AVAILABILITY_UNAVAILABLE,
            fidelity=FIDELITY_UNAVAILABLE,
            degraded=True,
            reason=f"PVIZ_JAVA_PARSER_ENGINE=javaparser forced, but javaparser is unavailable and there is no fallback in this mode: {why}",
            affected_capabilities=("Java symbol extraction", "Java import graph", "Java type/annotation facts"),
        )

    # auto
    if available:
        return EngineStatus(
            configured_engine="auto(javaparser>regex)",
            engine_used="javaparser",
            engine_kind=ENGINE_KIND_EXTERNAL,
            availability=AVAILABILITY_AVAILABLE,
            fidelity=FIDELITY_FULL,
            degraded=False,
            reason=why,
        )

    return EngineStatus(
        configured_engine="auto(javaparser>regex)",
        engine_used="regex_fallback",
        engine_kind=ENGINE_KIND_FALLBACK,
        availability=AVAILABILITY_UNAVAILABLE,
        fidelity=FIDELITY_REDUCED,
        degraded=True,
        reason=f"javaparser engine unavailable on this host ({why}); auto mode fell back to the weaker regex engine",
        affected_capabilities=("fully-qualified type resolution", "classpath-aware references", "AST-based parse-error detection"),
    )


# ---------------------------------------------------------------------------
# Go - single external engine (goextract), no fallback
# ---------------------------------------------------------------------------

def _goextract_executed_helper() -> Optional[str]:
    # PVIZ-104: the helper the Go bucket actually ran in this process (set by
    # GoBatchParser only after a successful, well-formed goextract result).
    mod = sys.modules.get("analyzer.go.go_parse_dispatch")
    parser = getattr(mod, "_singleton", None) if mod is not None else None
    executed = getattr(parser, "last_executed_helper", None) if parser is not None else None
    return executed if isinstance(executed, str) and executed else None


def _goextract_available() -> Tuple[bool, str]:
    # PVIZ-104: same trusted resolution as the Go bucket (env override, then
    # the analyzer-relative deployed helper); the scanned repository is never
    # consulted. If the bucket already executed a helper in this process
    # (e.g. one supplied by explicit configuration), report that exact path.
    from analyzer.go.go_helper_resolution import (
        SOURCE_UNAVAILABLE,
        analyzer_relative_helper_path,
        analyzer_relative_stale_identity,
        non_native_helper_name,
        resolve_trusted_goextract_bin,
    )

    executed = _goextract_executed_helper()
    if executed:
        return True, f"goextract helper executed by the Go bucket: {executed}"

    resolved, source = resolve_trusted_goextract_bin()
    if source != SOURCE_UNAVAILABLE and resolved is not None:
        if source.startswith("env:"):
            env_name = source.split(":", 1)[1]
            if resolved.exists():
                return True, f"goextract helper resolved from {env_name}: {resolved}"
            return False, f"{env_name} points to a missing file: {resolved}"
        return True, f"goextract helper found at analyzer-relative path: {resolved}"

    stale = analyzer_relative_stale_identity()
    if stale is not None:
        # PVIZ-158: present but proven built from other source.
        return False, f"{stale.reason}; it is never selected implicitly (rebuild it, see tools/HELPER_PACKAGING.md)"

    candidate = analyzer_relative_helper_path()
    other_name = non_native_helper_name()
    other_candidate = candidate.with_name(other_name)
    if other_candidate.exists():
        return False, (
            f"only a {other_name} artifact is present at {other_candidate}; "
            f"it cannot execute on this host's platform"
        )

    return False, f"goextract helper binary not found (expected {candidate})"


def _probe_go() -> EngineStatus:
    available, why = _goextract_available()
    if available:
        return EngineStatus(
            configured_engine="goextract",
            engine_used="goextract",
            engine_kind=ENGINE_KIND_EXTERNAL,
            availability=AVAILABILITY_AVAILABLE,
            fidelity=FIDELITY_FULL,
            degraded=False,
            reason=why,
        )
    return EngineStatus(
        configured_engine="goextract",
        engine_used="unavailable",
        engine_kind=ENGINE_KIND_UNAVAILABLE,
        availability=AVAILABILITY_UNAVAILABLE,
        fidelity=FIDELITY_UNAVAILABLE,
        degraded=True,
        reason=why,
        affected_capabilities=("Go symbol extraction", "Go import graph", "Go struct/interface facts"),
    )


# ---------------------------------------------------------------------------
# Kotlin - kotlinparser_cli launcher, requires a JVM
# ---------------------------------------------------------------------------

def _helper_status_resolution(key: str):
    """
    PVIZ-106: the helper engine status reports. It is the helper the bucket
    actually executed in this run (recorded by the runner) when one exists.
    Otherwise it is the same trusted resolution the runner uses: env override,
    then the analyzer-relative deployed helper, then PATH only by explicit
    opt-in. The scanned repository is never consulted.
    """
    from analyzer.helper_resolution import HELPER_SPECS, executed_helper, resolve_helper

    executed = executed_helper(key)
    if executed is not None:
        return executed, True
    return resolve_helper(HELPER_SPECS[key]), False


def _helper_found_text(key: str, cli: Path) -> str:
    res, executed = _helper_status_resolution(key)
    if res.path is not None and Path(res.path) == Path(cli):
        if executed:
            return f"{key} executed by the bucket at {cli} (source: {res.source})"
        return f"{key} resolved at {cli} (source: {res.source})"
    return f"{key} resolved at {cli}"


def _helper_unavailable_text(key: str) -> str:
    res, _ = _helper_status_resolution(key)
    return res.reason


def _kotlinparser_cli_path() -> Optional[Path]:
    res, _ = _helper_status_resolution("kotlinparser_cli")
    return res.path if res.available else None


def _probe_kotlin() -> EngineStatus:
    cli = _kotlinparser_cli_path()
    if cli is None:
        return EngineStatus(
            configured_engine="kotlinparser_cli",
            engine_used="unavailable",
            engine_kind=ENGINE_KIND_UNAVAILABLE,
            availability=AVAILABILITY_UNAVAILABLE,
            fidelity=FIDELITY_UNAVAILABLE,
            degraded=True,
            reason=_helper_unavailable_text("kotlinparser_cli"),
            affected_capabilities=("Kotlin symbol extraction", "Kotlin import graph", "Kotlin declaration facts"),
        )

    java, _ = _interpreter_status_resolution("java_runtime", "kotlin")
    if not java.available:
        return EngineStatus(
            configured_engine="kotlinparser_cli",
            engine_used="unavailable",
            engine_kind=ENGINE_KIND_UNAVAILABLE,
            availability=AVAILABILITY_UNAVAILABLE,
            fidelity=FIDELITY_UNAVAILABLE,
            degraded=True,
            reason=f"kotlinparser_cli launcher found at {cli}, but it requires a JVM: {java.reason}",
            affected_capabilities=("Kotlin symbol extraction", "Kotlin import graph", "Kotlin declaration facts"),
        )

    return EngineStatus(
        configured_engine="kotlinparser_cli",
        engine_used="kotlinparser_cli",
        engine_kind=ENGINE_KIND_EXTERNAL,
        availability=AVAILABILITY_AVAILABLE,
        fidelity=FIDELITY_FULL,
        degraded=False,
        reason=f"{_helper_found_text('kotlinparser_cli', cli)} and java runtime {_interpreter_found_text('java_runtime', 'kotlin')}",
    )


# ---------------------------------------------------------------------------
# Rust - rustparser_cli, no fallback
# ---------------------------------------------------------------------------

def _rustparser_cli_path() -> Optional[Path]:
    res, _ = _helper_status_resolution("rustparser_cli")
    return res.path if res.available else None


def _rustparser_windows_only_artifact() -> Optional[Path]:
    from analyzer.helper_resolution import RUST_HELPER, wrong_platform_artifacts

    others = wrong_platform_artifacts(RUST_HELPER, _backend_root())
    return others[0] if others else None


def _probe_rust() -> EngineStatus:
    cli = _rustparser_cli_path()
    if cli is not None:
        return EngineStatus(
            configured_engine="rustparser_cli",
            engine_used="rustparser_cli",
            engine_kind=ENGINE_KIND_EXTERNAL,
            availability=AVAILABILITY_AVAILABLE,
            fidelity=FIDELITY_FULL,
            degraded=False,
            reason=_helper_found_text("rustparser_cli", cli),
        )

    # PVIZ-107: an explicit override that is set but unusable is reported as
    # such (it never falls through to another helper).
    res, _ = _helper_status_resolution("rustparser_cli")
    windows_artifact = _rustparser_windows_only_artifact()
    if res.rejected is not None or res.skipped_stale:
        reason = res.reason
    elif windows_artifact is not None:
        reason = (
            f"only a Windows PE artifact is present ({windows_artifact}); "
            f"no Linux-native rustparser_cli binary is available on this host"
        )
    else:
        reason = res.reason

    return EngineStatus(
        configured_engine="rustparser_cli",
        engine_used="unavailable",
        engine_kind=ENGINE_KIND_UNAVAILABLE,
        availability=AVAILABILITY_UNAVAILABLE,
        fidelity=FIDELITY_UNAVAILABLE,
        degraded=True,
        reason=reason,
        affected_capabilities=("Rust symbol extraction", "Rust use/mod graph", "Rust struct/enum/trait facts"),
    )


# ---------------------------------------------------------------------------
# Ruby - pviz-ruby-extract, requires a ruby interpreter
# ---------------------------------------------------------------------------

def _rubyparser_cli_path() -> Optional[Path]:
    res, _ = _helper_status_resolution("pviz-ruby-extract")
    return res.path if res.available else None


# PVIZ-033 (PASS-39): per-process Prism probe cache, keyed by resolved Ruby
# interpreter identity. Memory only: a fresh process (or a different
# interpreter / gem load path) re-probes. Tests reset it with
# `_reset_prism_probe_cache()`.
_PRISM_PROBE_ENV_KEYS = ("GEM_HOME", "GEM_PATH", "RUBYLIB", "RUBYOPT", "BUNDLE_GEMFILE")
_PRISM_PROBE_CACHE: Dict[Tuple[Any, ...], Tuple[bool, str]] = {}
_PRISM_PROBE_LOCK = threading.Lock()


def _reset_prism_probe_cache() -> None:
    with _PRISM_PROBE_LOCK:
        _PRISM_PROBE_CACHE.clear()


def _ruby_interpreter_identity(ruby_bin: str) -> Tuple[Any, ...]:
    """The resolved path as given (it appears verbatim in the reason text),
    its realpath and file stat (a replaced binary is a new interpreter), and
    the env vars that change where `require "prism"` looks for gems."""
    try:
        real = os.path.realpath(ruby_bin)
        st = os.stat(real)
        stat_id: Tuple[Any, ...] = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError as _exc:
        swallowed("core/language_engine_status:_ruby_interpreter_identity", _exc)
        real, stat_id = ruby_bin, ()
    return (ruby_bin, real, stat_id, tuple(os.environ.get(k) for k in _PRISM_PROBE_ENV_KEYS))


def _prism_available_via_ruby(ruby_bin: str) -> Tuple[bool, str]:
    """Cached `_probe_prism_via_ruby`: the subprocess runs once per process
    per interpreter identity; available and unavailable results are both
    kept, so repeated language-engine-status builds report the same health
    without re-launching ruby."""
    key = _ruby_interpreter_identity(ruby_bin)
    with _PRISM_PROBE_LOCK:
        hit = _PRISM_PROBE_CACHE.get(key)
        if hit is None:
            hit = _probe_prism_via_ruby(ruby_bin)
            _PRISM_PROBE_CACHE[key] = hit
    return hit


def _probe_prism_via_ruby(ruby_bin: str) -> Tuple[bool, str]:
    """
    Prism is a real runtime gem dependency of pviz-ruby-extract, not something
    observable via a file-existence check. Unlike the other probes in this
    module (which intentionally avoid spawning subprocesses), this check
    actually shells out to the ruby interpreter with a short timeout:
    `require "prism"` either succeeds or it doesn't, and there is no
    path-based proxy for that fact.

    Absence must be diagnosed as an actionable dependency problem rather than
    silently treating "ruby binary present" as "full-fidelity Ruby parser".
    """
    import subprocess

    try:
        proc = subprocess.run(
            [ruby_bin, "-rprism", "-e", "print Prism::VERSION"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception as e:
        swallowed("core/language_engine_status:_probe_prism_via_ruby", e)
        return False, f"could not probe prism gem via {ruby_bin!r}: {type(e).__name__}: {str(e)[:160]}"

    if proc.returncode == 0 and proc.stdout.strip():
        return True, f"prism gem {proc.stdout.strip()} loadable via {ruby_bin!r}"

    stderr = (proc.stderr or "").strip()[:200]
    return False, f"`require \"prism\"` failed via {ruby_bin!r} (gem not installed): {stderr}"


def _probe_ruby() -> EngineStatus:
    cli = _rubyparser_cli_path()
    if cli is None:
        return EngineStatus(
            configured_engine="pviz-ruby-extract",
            engine_used="unavailable",
            engine_kind=ENGINE_KIND_UNAVAILABLE,
            availability=AVAILABILITY_UNAVAILABLE,
            fidelity=FIDELITY_UNAVAILABLE,
            degraded=True,
            reason=_helper_unavailable_text("pviz-ruby-extract"),
            affected_capabilities=("Ruby symbol extraction", "Ruby require graph", "Rails route/model facts"),
        )

    ruby, _ = _interpreter_status_resolution("ruby_runtime", "ruby")
    if not ruby.available:
        return EngineStatus(
            configured_engine="pviz-ruby-extract",
            engine_used="unavailable",
            engine_kind=ENGINE_KIND_UNAVAILABLE,
            availability=AVAILABILITY_UNAVAILABLE,
            fidelity=FIDELITY_UNAVAILABLE,
            degraded=True,
            reason=(
                f"pviz-ruby-extract found at {cli}, but it is a Ruby script requiring a "
                f"ruby interpreter: {ruby.reason}"
            ),
            affected_capabilities=("Ruby symbol extraction", "Ruby require graph", "Rails route/model facts"),
        )

    prism_ok, prism_why = _prism_available_via_ruby(str(ruby.path))
    if not prism_ok:
        return EngineStatus(
            configured_engine="pviz-ruby-extract",
            engine_used="pviz-ruby-extract+static_regex_fallback",
            engine_kind=ENGINE_KIND_EXTERNAL,
            availability=AVAILABILITY_AVAILABLE,
            fidelity=FIDELITY_REDUCED,
            degraded=True,
            reason=(
                f"{_helper_found_text('pviz-ruby-extract', cli)} and ruby interpreter "
                f"{_interpreter_found_text('ruby_runtime', 'ruby')}, "
                f"but the Prism gem dependency is unavailable ({prism_why}); the CLI honestly "
                f"degrades per-file to its static_regex_fallback extractor. Install the `prism` "
                f"gem (e.g. `gem install prism`) to restore full-fidelity AST parsing"
            ),
            affected_capabilities=(
                "Ruby AST-based symbol extraction",
                "Ruby precise call/constant reference evidence",
            ),
        )

    return EngineStatus(
        configured_engine="pviz-ruby-extract",
        engine_used="pviz-ruby-extract",
        engine_kind=ENGINE_KIND_EXTERNAL,
        availability=AVAILABILITY_AVAILABLE,
        fidelity=FIDELITY_FULL,
        degraded=False,
        reason=(
            f"{_helper_found_text('pviz-ruby-extract', cli)}, ruby interpreter "
            f"{_interpreter_found_text('ruby_runtime', 'ruby')}, "
            f"and {prism_why}; internal parser identity is prism_static_hybrid"
        ),
    )


def _with_interpreter(probe, key: str, language: str, needs_interpreter):
    """Attach the interpreter record to a status whenever the engine would
    run under that interpreter, i.e. its jar/launcher/script is present (not
    for Java's explicitly configured regex engine)."""
    def run() -> EngineStatus:
        status = probe()
        if not needs_interpreter():
            return status
        return replace(status, interpreter=_interpreter_record(key, language))
    return run


_PROBES = {
    "python": _probe_python,
    "typescript": _probe_ts_js,
    "javascript": _probe_ts_js,
    "java": _with_interpreter(
        _probe_java,
        "java_runtime",
        "java",
        lambda: _java_engine_choice() != "regex" and _javaparser_jar_path()[0] is not None,
    ),
    "go": _probe_go,
    "kotlin": _with_interpreter(_probe_kotlin, "java_runtime", "kotlin", lambda: _kotlinparser_cli_path() is not None),
    "rust": _probe_rust,
    "ruby": _with_interpreter(_probe_ruby, "ruby_runtime", "ruby", lambda: _rubyparser_cli_path() is not None),
}


def _registered_probe(target: str):
    """Fork patch 0042: a registered bucket language's own probe (analyzer/bucket_languages.py),
    resolved when it runs; a probe that cannot be loaded reports the engine unavailable."""
    def run() -> EngineStatus:
        from analyzer.bucket_languages import resolve

        try:
            return resolve(target)()
        except Exception as e:
            return EngineStatus(
                configured_engine=target, engine_used="none", engine_kind="external",
                availability=AVAILABILITY_UNAVAILABLE, fidelity=FIDELITY_UNAVAILABLE, degraded=True,
                reason=f"engine probe failed: {type(e).__name__}: {str(e)[:200]}",
            )
    return run


try:
    from analyzer.bucket_languages import registered as _registered_bucket_languages

    for _b in _registered_bucket_languages():
        _PROBES.setdefault(_b.canonical, _registered_probe(_b.probe))
except Exception:  # pragma: no cover - stdlib-only leaf
    pass


def present_languages_from_discovery(
    discovery_data: Optional[Dict[str, Any]],
    bundled_languages: Sequence[str] = (),
) -> List[str]:
    """
    Determine which supported languages are actually present in the analyzed
    repository, independent of whether the analyzer engine for that language
    produced any nodes.

    This matters precisely when an engine is fully unavailable: in that case
    bundled_languages (derived from canonical nodes) will NOT include the
    language, even though its source files are present. Falling back to
    node-derived languages only happens when no discovery manifest was
    produced for this run (defensive; normal runs always have one).
    """
    present: set = set()

    files = None
    if isinstance(discovery_data, dict):
        files = discovery_data.get("files")

    if isinstance(files, list):
        for row in files:
            if not isinstance(row, dict):
                continue
            lang = row.get("lang")
            canonical = _DISCOVERY_LANG_TO_CANONICAL.get(str(lang or "").strip().lower())
            if canonical:
                present.add(canonical)
    else:
        for lang in bundled_languages:
            canonical = str(lang or "").strip().lower()
            if canonical in SUPPORTED_LANGUAGES:
                present.add(canonical)

    return sorted(present & SUPPORTED_LANGUAGES)


def apply_language_degradations(degradation_collector: Any, language_analysis: Sequence[Dict[str, Any]]) -> None:
    """
    Push one DegradationCollector record per degraded language-engine entry.

    Severity is "high" when the language could not be analyzed at all this
    run (fidelity=unavailable) and "medium" when a weaker-but-real fallback
    ran (e.g. Java's regex fallback). Dedup/ordering is handled by
    DegradationCollector itself.
    """
    for entry in language_analysis:
        if not entry.get("degraded"):
            continue
        severity = "high" if entry.get("fidelity") == FIDELITY_UNAVAILABLE else "medium"
        degradation_collector.record(
            stage="language_engine",
            component=f"language_engine:{entry['language']}",
            affected_outputs=entry.get("affected_capabilities") or [entry["language"]],
            exc=RuntimeError(entry.get("reason") or "engine degraded"),
            fallback=f"engine_used={entry.get('engine_used')} fidelity={entry.get('fidelity')}",
            severity=severity,
        )


# PVIZ-RELAUNCH-013 (engine patch 0009): the probe above says whether a language's
# engine *can* run here; it cannot know whether it did. A bucket that failed at
# run time (a `<bucket>_bucket` degradation, PVIZ-080) or that could not analyze
# some of its files (`<bucket>_coverage`, with the counts in the degradation
# sidecar) must not stay "full".
_BUCKET_LANGUAGES: Dict[str, Tuple[str, ...]] = {
    "python": ("python",),  # fork patch 0117: not a bucket; the classic stage's `python_coverage`
    "ts": ("typescript", "javascript"),
    "go": ("go",),
    "java": ("java",),
    "rust": ("rust",),
    "kotlin": ("kotlin",),
    "ruby": ("ruby",),
}
try:  # fork patch 0042: registered bucket languages
    for _b in _registered_bucket_languages():
        _BUCKET_LANGUAGES.setdefault(_b.bucket, (_b.canonical,))
except Exception:  # pragma: no cover
    pass


_WARNING_DISCLOSURE_BUCKETS: Tuple[str, ...] = ("ts", "java")  # fork patch 0024 (Gate B); java: fork patch 0120


def apply_runtime_status(
    language_analysis: List[Dict[str, Any]],
    degradations: Sequence[Dict[str, Any]],
    language_coverage: Optional[Dict[str, Dict[str, Any]]] = None,
) -> None:
    """Lower each present language's fidelity to what its bucket achieved this run:
    unavailable after a hard bucket failure, reduced after a partial one. In place;
    adds `runtime` (and `coverage` when known). Called after
    apply_language_degradations, so it adds no second degradation record: the bucket
    stage already recorded one, which is what makes meta.analysis_health degraded."""
    by_lang = {str(e.get("language")): e for e in language_analysis if isinstance(e, dict)}
    coverage = language_coverage or {}
    for rec in degradations:
        comp = str(rec.get("component") or "")
        bucket, _, kind = comp.rpartition("_")
        if kind not in ("bucket", "coverage") or bucket not in _BUCKET_LANGUAGES:
            continue
        for lang in _BUCKET_LANGUAGES[bucket]:
            entry = by_lang.get(lang)
            if entry is None:
                continue
            if kind == "bucket":
                entry["fidelity"] = FIDELITY_UNAVAILABLE
                entry["runtime"] = {"status": "failed", "reason": str(rec.get("reason") or "")}
            elif entry.get("fidelity") != FIDELITY_UNAVAILABLE:
                entry["fidelity"] = FIDELITY_REDUCED
                entry["runtime"] = {"status": "partial", "reason": str(rec.get("reason") or "")}
            entry["degraded"] = True
            if isinstance(coverage.get(bucket), dict):
                entry["coverage"] = dict(coverage[bucket])
    # Fork patch 0024 (Gate B): TS/JS files that tree-sitter parsed only with syntax-error recovery are
    # analyzed (fidelity stays full, no degradation) but are disclosed: the bucket's coverage, with them in
    # files_with_warnings, is attached to an entry no degradation reached.
    for bucket in _WARNING_DISCLOSURE_BUCKETS:
        cov = coverage.get(bucket)
        if not isinstance(cov, dict) or int(cov.get("files_with_warnings") or 0) <= 0:
            continue
        for lang in _BUCKET_LANGUAGES[bucket]:
            entry = by_lang.get(lang)
            if entry is not None and "coverage" not in entry:
                entry["coverage"] = dict(cov)
    # 2026-12-03: the C / C++ bucket says how its calls were bound this run (by clang without a build, with the
    # counts of units, errors and call sites; or from the syntax only, and why): its coverage is always attached
    for bucket, cov in sorted(coverage.items()):
        if not isinstance(cov, dict) or "clang" not in cov:
            continue
        for lang in _BUCKET_LANGUAGES.get(bucket, ()):
            entry = by_lang.get(lang)
            if entry is not None and "coverage" not in entry:
                entry["coverage"] = dict(cov)


def build_language_engine_status(present_languages: Sequence[str]) -> List[Dict[str, Any]]:
    """
    Deterministic, bounded per-language engine-status list for every
    supported language actually present in the analyzed repository.

    Ordering is always alphabetical by language name, independent of probe
    execution order, discovery order, or which engine ran.
    """
    from analyzer.helper_resolution import portable_analyzer_value

    out: List[Dict[str, Any]] = []
    for lang in sorted(set(present_languages) & SUPPORTED_LANGUAGES):
        probe_fn = _PROBES.get(lang)
        if probe_fn is None:
            continue
        status = probe_fn()
        record = status.to_dict(lang)
        portable = portable_analyzer_value(record)
        if portable != record:
            # The absolute install paths stay in the log only (PVIZ-240).
            from diagnostics.logging import log_event

            log_event("LANGUAGE_STATUS:analyzer_paths", language=lang, reason=record.get("reason"),
                      interpreter=(record.get("interpreter") or {}).get("path"))
        out.append(portable)
    return out
