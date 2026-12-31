# SPDX-License-Identifier: AGPL-3.0-only
"""
Trusted external-helper resolution for Kotlin, Ruby and Rust (PVIZ-105/106/107).

This module applies the PASS-32 Go trust model (analyzer/go/go_helper_resolution.py)
to the other external parser helpers. The analyzed repository (scan root) is
DATA and never a source of analyzer executables. A helper is resolved ONLY
from, in order:

  1. explicit trusted configuration (an operator-supplied cfg value);
  2. explicit environment override (per-helper variables, first set wins);
  3. the analyzer-relative deployed helper under the single analyzer backend
     root (<backend>/tools/...), never any other ancestor directory;
  4. PATH, only when the operator opts in with PVIZ_HELPER_ALLOW_PATH=1;
  5. unavailable (fail-safe: the caller must not execute anything).

An explicit value (config or environment) that is set but unusable (missing,
a directory, or a wrong-platform artifact) is a bad configuration. It
resolves to UNAVAILABLE and never falls through to a later stage, so the
helper that runs is always the helper the operator configured.

Packaging convention (PVIZ-032, see backend/tools/HELPER_PACKAGING.md):
POSIX hosts execute only the extension-less native name (ELF binary or shell
/Ruby launcher script). Windows hosts execute only the .exe/.bat name. Every
other artifact next to them (the other platform's .exe/.pdb/.bat, `*.d`
dependency files, `.bak`/`.new`/`.pre-*` snapshots) is never selected. The
resolver ignores wrong-platform artifacts; engine status reports them when
they are the only thing present.

Build identity (PVIZ-158, PASS-85; PVIZ-247 added the Gradle helpers
kotlinparser_cli/javaparser_cli): implicit analyzer-relative discovery
never selects a compiled helper artifact (goextract, rustparser_cli,
kotlinparser_cli) whose
recorded build identity proves it was built from other source than the
current tree (analyzer/helper_build_identity.py). Such an artifact is skipped
like a missing one and the resolution names it in `skipped_stale`. Explicit
overrides are not checked.

Engine status must describe the helper that actually executes. Runners call
record_executed() with the resolution they used, and
core/language_engine_status reports that record when one exists. Otherwise it
reports the result of this same resolver. buckets.py resets the records at
the start of every bucket run. Records are per language (PVIZ-240 retired the
process-global last-writer-wins record): a helper is filed under its own
language, an interpreter shared by several engines under the language whose
runner executed it.

Interpreters (PVIZ-157, PASS-54). The Java CLI, the Kotlin launcher and the
Ruby extractor need a JVM / ruby. `resolve_interpreter` resolves them from,
in order: explicit configuration, the explicit environment override
(PVIZ_JAVA_BIN / PVIZ_RUBY_BIN), JAVA_HOME (java only), then the system PATH
restricted to absolute directories (empty/relative PATH entries resolve
against the working directory, which may be the scanned repository, and are
never searched). As for helpers, a set-but-unusable explicit value is
unavailable and never falls through. Runners execute exactly the resolved
interpreter (`java_launcher_env`, `ruby_script_command`) and record it under
the interpreter key, and engine status reports it.
"""

from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import os
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

SOURCE_CONFIG = "config"
SOURCE_ANALYZER_RELATIVE = "analyzer_relative"
SOURCE_PATH_OPT_IN = "path_opt_in"
SOURCE_UNAVAILABLE = "unavailable"

SOURCE_SYSTEM_PATH = "system_path"

PATH_OPT_IN_ENV = "PVIZ_HELPER_ALLOW_PATH"

# Suffixes that are never a POSIX-executable helper.
_WINDOWS_ONLY_SUFFIXES = frozenset({".exe", ".bat", ".cmd", ".dll", ".pdb"})


@dataclass(frozen=True)
class HelperSpec:
    key: str
    language: str
    env_vars: Tuple[str, ...]
    posix_name: str
    windows_name: str
    # Directories relative to the analyzer backend root, in priority order.
    relative_dirs: Tuple[str, ...]

    def native_name(self) -> str:
        return self.windows_name if os.name == "nt" else self.posix_name

    def non_native_name(self) -> str:
        return self.posix_name if os.name == "nt" else self.windows_name


KOTLIN_HELPER = HelperSpec(
    key="kotlinparser_cli",
    language="kotlin",
    env_vars=("PVIZ_KOTLINPARSER_BIN",),
    posix_name="kotlinparser_cli",
    windows_name="kotlinparser_cli.bat",
    relative_dirs=("tools/kotlinparser_cli/build/install/kotlinparser_cli/bin",),
)

RUBY_HELPER = HelperSpec(
    key="pviz-ruby-extract",
    language="ruby",
    env_vars=("PVIZ_RUBYPARSER_BIN", "PVIZ_RUBY_EXTRACT"),
    posix_name="pviz-ruby-extract",
    windows_name="pviz-ruby-extract.bat",
    relative_dirs=("tools/rubyextract/bin", "tools/rubyextract/exe"),
)

RUST_HELPER = HelperSpec(
    key="rustparser_cli",
    language="rust",
    # PVIZ_RUSTPARSER_BIN is canonical; the others are the legacy
    # rust_folder_index aliases, kept as explicit overrides.
    env_vars=("PVIZ_RUSTPARSER_BIN", "PVIZ_RUSTPARSER_CLI", "PVIZ_RUSTPARSER_CLI_PATH", "RUSTPARSER_CLI"),
    posix_name="rustparser_cli",
    windows_name="rustparser_cli.exe",
    relative_dirs=("tools/rustparser_cli/target/release", "tools/rustparser_cli/target/debug"),
)

# Go keeps its own resolver (go_helper_resolution.py). It is listed here only
# so that the packaging convention covers every native helper.
GO_HELPER = HelperSpec(
    key="goextract",
    language="go",
    env_vars=("PVIZ_GOEXTRACT_BIN", "PVIZ_GOEXTRACT_PATH"),
    posix_name="goextract",
    windows_name="goextract.exe",
    relative_dirs=("tools/goextract",),
)

# Fork patch 0047: the C# extractor (self-contained .NET publish; apphost in bin/)
CSHARP_HELPER = HelperSpec(
    key="pviz-csharp-extract",
    language="csharp",
    env_vars=("PVIZ_CSHARP_EXTRACT_BIN",),
    posix_name="pviz-csharp-extract",
    windows_name="pviz-csharp-extract.exe",
    relative_dirs=("tools/csharpextract/bin",),
)

# Fork patch 0050: the PHP extractor (a PHP script run by the trusted php interpreter, -n)
PHP_HELPER = HelperSpec(
    key="pviz-php-extract",
    language="php",
    env_vars=("PVIZ_PHP_EXTRACT_BIN",),
    posix_name="pviz-php-extract.php",
    windows_name="pviz-php-extract.php",
    relative_dirs=("tools/phpextract/bin",),
)

HELPER_SPECS: Dict[str, HelperSpec] = {
    s.key: s for s in (GO_HELPER, KOTLIN_HELPER, RUBY_HELPER, RUST_HELPER, CSHARP_HELPER, PHP_HELPER)
}


def analyzer_backend_root() -> Path:
    # helper_resolution.py -> analyzer/ -> saas_analyzer/ -> backend/
    return Path(__file__).resolve().parents[2]


ANALYZER_ROOT_LABEL = "<analyzer>"


def _analyzer_root_prefixes() -> Tuple[str, ...]:
    roots = {str(analyzer_backend_root()), os.path.abspath(str(Path(__file__).parents[2]))}
    out = []
    for r in roots:
        out.extend((r + "/", r + "\\"))
    # Longest first, so a nested spelling never leaves a partial prefix.
    return tuple(sorted(set(out), key=lambda x: (-len(x), x)))


def portable_analyzer_value(value: Any) -> Any:
    """PVIZ-240: `value` (str / list / tuple / dict, recursively) with every
    path under the analyzer backend root rewritten analyzer-relative, as
    `<analyzer>/tools/...`, so portable bundle content is identical for the
    same analyzer build at any install path. Other paths are kept."""
    prefixes = _analyzer_root_prefixes()

    def conv(v: Any) -> Any:
        if isinstance(v, str):
            for pre in prefixes:
                if pre in v:
                    v = v.replace(pre, ANALYZER_ROOT_LABEL + "/")
            return v
        if isinstance(v, dict):
            return {k: conv(x) for k, x in v.items()}
        if isinstance(v, list):
            return [conv(x) for x in v]
        if isinstance(v, tuple):
            return tuple(conv(x) for x in v)
        return v

    return conv(value)


@dataclass(frozen=True)
class HelperResolution:
    key: str
    path: Optional[Path]
    source: str
    reason: str
    # The explicit value that was rejected, when source is unavailable
    # because of a bad explicit configuration.
    rejected: Optional[Path] = None
    # PVIZ-158: analyzer-relative artifacts skipped because their recorded
    # build identity is stale, with the reason for the first one.
    skipped_stale: Tuple[Path, ...] = ()
    stale_reason: str = ""

    @property
    def available(self) -> bool:
        return self.path is not None and self.source != SOURCE_UNAVAILABLE

    def describe(self) -> str:
        return f"{self.path} (source: {self.source})" if self.path is not None else self.reason


def _as_path(value: Any) -> Optional[Path]:
    if value is None:
        return None
    if isinstance(value, Path):
        return value if str(value).strip() else None
    if isinstance(value, str):
        s = value.strip()
        return Path(s) if s else None
    return None


def is_wrong_platform_artifact(path: Path) -> bool:
    """True for an artifact this host's platform cannot execute: on POSIX a
    Windows suffix or a PE ("MZ") image; on Windows an ELF image."""
    try:
        if os.name != "nt" and path.suffix.lower() in _WINDOWS_ONLY_SUFFIXES:
            return True
        with open(path, "rb") as fh:
            head = fh.read(4)
    except OSError as _exc:
        swallowed("analyzer/helper_resolution:is_wrong_platform_artifact", _exc)
        return False
    if os.name == "nt":
        return head == b"\x7fELF"
    return head[:2] == b"MZ"


def _explicit_problem(path: Path) -> Optional[str]:
    try:
        if not path.exists():
            return "points to a missing file"
        if path.is_dir():
            return "points to a directory, not a helper executable"
    except OSError as exc:
        swallowed("analyzer/helper_resolution:_explicit_problem", exc)
        return f"cannot be inspected ({type(exc).__name__})"
    if is_wrong_platform_artifact(path):
        return "points to a wrong-platform artifact that cannot execute on this host"
    return None


def _explicit(spec: HelperSpec, path: Path, source: str, label: str) -> HelperResolution:
    problem = _explicit_problem(path)
    if problem is None:
        return HelperResolution(spec.key, path, source, f"{spec.key} resolved from {label}: {path}")
    return HelperResolution(
        spec.key,
        None,
        SOURCE_UNAVAILABLE,
        f"{label} {problem}: {path}; explicit helper overrides never fall through to another {spec.key}",
        rejected=path,
    )


def stale_build_identity(spec: HelperSpec, path: Path, backend_root: Optional[Path] = None):
    """The BuildIdentity of `path` when it is proven stale, else None."""
    from analyzer.helper_build_identity import COMPILED_HELPERS, artifact_identity

    if spec.key not in COMPILED_HELPERS:
        return None
    ident = artifact_identity(spec.key, path, backend_root)
    return ident if ident.stale else None


def analyzer_relative_candidates(spec: HelperSpec, backend_root: Optional[Path] = None) -> Tuple[Path, ...]:
    root = backend_root if backend_root is not None else analyzer_backend_root()
    return tuple(root / d / spec.native_name() for d in spec.relative_dirs)


def wrong_platform_artifacts(spec: HelperSpec, backend_root: Optional[Path] = None) -> Tuple[Path, ...]:
    root = backend_root if backend_root is not None else analyzer_backend_root()
    out = []
    for d in spec.relative_dirs:
        p = root / d / spec.non_native_name()
        try:
            if p.is_file():
                out.append(p)
        except OSError:
            pass
    return tuple(out)


def path_opt_in_enabled() -> bool:
    return os.environ.get(PATH_OPT_IN_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def resolve_helper(
    spec: HelperSpec,
    explicit: Any = None,
    *,
    backend_root: Optional[Path] = None,
) -> HelperResolution:
    p = _as_path(explicit)
    if p is not None:
        return _explicit(spec, p, SOURCE_CONFIG, "configured path")

    for env_name in spec.env_vars:
        p = _as_path(os.environ.get(env_name, ""))
        if p is not None:
            return _explicit(spec, p, f"env:{env_name}", env_name)

    stale: list = []
    for candidate in analyzer_relative_candidates(spec, backend_root):
        try:
            if not candidate.is_file():
                continue
        except OSError:
            continue
        ident = stale_build_identity(spec, candidate, backend_root)
        if ident is not None:
            stale.append(ident)
            continue
        reason = f"{spec.key} found at analyzer-relative path: {candidate}"
        if stale:
            reason += f" (skipped stale build {stale[0].path})"
        return HelperResolution(
            spec.key,
            candidate,
            SOURCE_ANALYZER_RELATIVE,
            reason,
            skipped_stale=tuple(i.path for i in stale),
            stale_reason=stale[0].reason if stale else "",
        )
    stale_paths = tuple(i.path for i in stale)
    stale_reason = stale[0].reason if stale else ""

    if path_opt_in_enabled():
        try:
            found = shutil.which(spec.native_name())
        except Exception:
            found = None
        if found:
            fp = Path(found)
            if not is_wrong_platform_artifact(fp):
                return HelperResolution(
                    spec.key, fp, SOURCE_PATH_OPT_IN, f"{spec.key} found on PATH ({PATH_OPT_IN_ENV} opt-in): {fp}",
                    skipped_stale=stale_paths, stale_reason=stale_reason,
                )

    expected = analyzer_relative_candidates(spec, backend_root)
    others = wrong_platform_artifacts(spec, backend_root)
    if stale:
        reason = (
            f"{stale_reason}; it is never selected implicitly -- rebuild it from the current source "
            f"(see tools/HELPER_PACKAGING.md) or configure an explicit {spec.key} override"
        )
    elif others:
        reason = (
            f"only a wrong-platform {spec.non_native_name()} artifact is present ({others[0]}); "
            f"it cannot execute on this host's platform (expected {expected[0]})"
        )
    else:
        reason = (
            f"{spec.key} not found via configuration, {', '.join(spec.env_vars)}, "
            f"or the analyzer-relative deployed helper (expected {expected[0]})"
        )
        if not path_opt_in_enabled():
            reason += f"; PATH is not searched unless {PATH_OPT_IN_ENV}=1"
    return HelperResolution(
        spec.key, None, SOURCE_UNAVAILABLE, reason, skipped_stale=stale_paths, stale_reason=stale_reason
    )


# ---------------------------------------------------------------------------
# Interpreters (PVIZ-157)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InterpreterSpec:
    key: str
    command: str
    env_vars: Tuple[str, ...]
    # Directory-style override whose <home>/bin/<command> is the interpreter.
    home_env: Optional[str] = None

    def native_command(self) -> str:
        return f"{self.command}.exe" if os.name == "nt" else self.command


JAVA_INTERPRETER = InterpreterSpec(key="java_runtime", command="java", env_vars=("PVIZ_JAVA_BIN",), home_env="JAVA_HOME")
RUBY_INTERPRETER = InterpreterSpec(key="ruby_runtime", command="ruby", env_vars=("PVIZ_RUBY_BIN",))

PHP_INTERPRETER = InterpreterSpec(key="php_runtime", command="php", env_vars=("PVIZ_PHP_BIN",))  # fork patch 0050

INTERPRETER_SPECS: Dict[str, InterpreterSpec] = {
    s.key: s for s in (JAVA_INTERPRETER, RUBY_INTERPRETER, PHP_INTERPRETER)
}


def trusted_search_path() -> str:
    """os.environ PATH with empty and relative entries removed."""
    dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d and os.path.isabs(d)]
    return os.pathsep.join(dirs)


def _which_trusted(name: str) -> Optional[Path]:
    try:
        found = shutil.which(name, path=trusted_search_path())
    except Exception:
        found = None
    return Path(found) if found else None


def _interpreter_problem(path: Path) -> Optional[str]:
    problem = _explicit_problem(path)
    if problem is not None:
        return problem.replace("helper executable", "interpreter")
    if not os.access(path, os.X_OK):
        return "points to a file that is not executable"
    return None


def _explicit_interpreter(spec: InterpreterSpec, value: Path, source: str, label: str) -> HelperResolution:
    # A bare command name (no directory part) is looked up on the trusted PATH.
    if not value.is_absolute() and value.parent == Path("."):
        found = _which_trusted(str(value))
        if found is None:
            return HelperResolution(
                spec.key,
                None,
                SOURCE_UNAVAILABLE,
                f"{label} names {str(value)!r}, which is not on the trusted PATH (absolute entries only); "
                f"explicit interpreter overrides never fall through",
                rejected=value,
            )
        value = found
    problem = _interpreter_problem(value)
    if problem is None:
        return HelperResolution(spec.key, value, source, f"{spec.command} interpreter resolved from {label}: {value}")
    return HelperResolution(
        spec.key,
        None,
        SOURCE_UNAVAILABLE,
        f"{label} {problem}: {value}; explicit interpreter overrides never fall through",
        rejected=value,
    )


def resolve_interpreter(spec: InterpreterSpec, explicit: Any = None) -> HelperResolution:
    p = _as_path(explicit)
    if p is not None:
        return _explicit_interpreter(spec, p, SOURCE_CONFIG, "configured interpreter")

    for env_name in spec.env_vars:
        p = _as_path(os.environ.get(env_name, ""))
        if p is not None:
            return _explicit_interpreter(spec, p, f"env:{env_name}", env_name)

    if spec.home_env:
        home = _as_path(os.environ.get(spec.home_env, ""))
        if home is not None:
            return _explicit_interpreter(
                spec, home / "bin" / spec.native_command(), f"env:{spec.home_env}", spec.home_env
            )

    found = _which_trusted(spec.native_command())
    if found is not None and _interpreter_problem(found) is None:
        return HelperResolution(
            spec.key, found, SOURCE_SYSTEM_PATH, f"{spec.command} interpreter found on the trusted PATH: {found}"
        )

    overrides = ", ".join(spec.env_vars + ((spec.home_env,) if spec.home_env else ()))
    return HelperResolution(
        spec.key,
        None,
        SOURCE_UNAVAILABLE,
        f"{spec.command} interpreter not found via configuration, {overrides}, or the trusted PATH "
        f"(absolute entries only)",
    )


def java_launcher_env(java: Path, base: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Environment that makes a Gradle-style launcher (which runs
    $JAVA_HOME/bin/java, else `java` from PATH) execute exactly `java`."""
    env = dict(os.environ if base is None else base)
    real = Path(os.path.realpath(java))
    home = real.parent.parent
    if real.parent.name == "bin" and not (home / "jre" / "sh" / "java").exists():
        env["JAVA_HOME"] = str(home)
    else:
        env.pop("JAVA_HOME", None)
        env = interpreter_dir_env(java, env)
    return env


def interpreter_dir_env(interpreter: Path, base: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Environment with the interpreter's directory first on PATH."""
    env = dict(os.environ if base is None else base)
    env["PATH"] = os.pathsep.join(x for x in (str(Path(interpreter).parent), env.get("PATH", "")) if x)
    return env


def is_ruby_script(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            first = fh.readline(256)
    except OSError as _exc:
        swallowed("analyzer/helper_resolution:is_ruby_script", _exc)
        return False
    return first.startswith(b"#!") and b"ruby" in first


def ruby_script_command(cli: Path, ruby: Path) -> list:
    """argv prefix that runs `cli` with exactly `ruby` (a `#!/usr/bin/env
    ruby` script would otherwise pick ruby from PATH)."""
    if os.name != "nt" and is_ruby_script(cli):
        return [str(ruby), str(cli)]
    return [str(cli)]


# ---------------------------------------------------------------------------
# Executed-helper records (engine status reports these when present)
# ---------------------------------------------------------------------------

_EXECUTED: Dict[Any, HelperResolution] = {}
_EXECUTED_LOCK = threading.Lock()
# PVIZ-214: interpreter resolutions of a language's cfg pin (JavaAnalyzerCfg /
# KotlinAnalyzerCfg.java_bin, RubyAnalyzerCfg.ruby_bin), keyed by
# (language, interpreter key) and recorded by the buckets even when the pin is
# unusable, so engine status describes the configured interpreter, not the
# unpinned env/PATH one. Java and Kotlin share the java_runtime key but may
# pin different JVMs, hence the per-language scope.
_CONFIGURED: Dict[Any, HelperResolution] = {}


def _executed_scope(key: str, scope: Optional[str]) -> Optional[str]:
    if scope:
        return scope
    spec = HELPER_SPECS.get(key)
    return spec.language if spec is not None else None


def record_executed(resolution: HelperResolution, scope: Optional[str] = None) -> None:
    """Record the resolution a runner executed, per language: `scope` (a
    language) defaults to the helper's own language. An interpreter shared
    by several engines (java_runtime, ruby_runtime) has no default and must
    name the language whose runner executed it."""
    if not resolution.available:
        return
    language = _executed_scope(resolution.key, scope)
    if language is None:
        raise ValueError(f"record_executed({resolution.key!r}) needs the executing language (scope=)")
    with _EXECUTED_LOCK:
        _EXECUTED[(language, resolution.key)] = resolution


def executed_helper(key: str, scope: Optional[str] = None) -> Optional[HelperResolution]:
    """The executed record for `key` in `scope` (default: the helper's own
    language). There is no process-global record (PVIZ-240): an interpreter
    key without a scope has none."""
    language = _executed_scope(key, scope)
    if language is None:
        return None
    with _EXECUTED_LOCK:
        return _EXECUTED.get((language, key))


def record_configured_interpreter(scope: str, resolution: HelperResolution) -> None:
    with _EXECUTED_LOCK:
        _CONFIGURED[(scope, resolution.key)] = resolution


def configured_interpreter(scope: str, key: str) -> Optional[HelperResolution]:
    with _EXECUTED_LOCK:
        return _CONFIGURED.get((scope, key))


def reset_executed_helpers() -> None:
    with _EXECUTED_LOCK:
        _EXECUTED.clear()
        _CONFIGURED.clear()
    # PVIZ-158: build-identity digests are per run as well.
    from analyzer.helper_build_identity import clear_digest_cache

    clear_digest_cache()
