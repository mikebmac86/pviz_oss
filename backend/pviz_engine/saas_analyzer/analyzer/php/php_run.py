# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/php/php_run.py
"""PHP bucket (fork patch 0050, LANGUAGE-EXPANSION-01): the registered bucket language `php`
(analyzer/bucket_languages.py), analyzed by the trusted helper tools/phpextract
(`pviz-php-extract.php`, nikic/php-parser 5.6.2 with name resolution) through the shared structural
builder (analyzer/structural).

The helper runs under the trusted PHP interpreter with no php.ini (`-n`): only the tokenizer and
ctype extensions are loaded, process / network functions are disabled, URL wrappers are off and
memory is bounded. Repository files are parsed, never included or executed; composer.json is read
as data (PSR-4 prefixes). PHP has no static semantic model, so resolution is declaration-based:
this / self / static / parent, static class calls, `new`, typed parameters / properties and
straight-line `$x = new X` receivers through declared classes, interfaces, traits and their bases;
dynamic calls stay unresolved (hint `dynamic`).
"""

from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

LANGUAGE = "php"
BUCKET = "php"
HELPER_KEY = "pviz-php-extract"
PHP_PARSER_VERSION = "v5.6.2"
COMMENT_SYNTAX = (("//", "#"), ("/*", "*/"))
DEFAULT_MEMORY_MB = 640
DISABLED_FUNCTIONS = ("exec", "shell_exec", "system", "passthru", "proc_open", "popen", "pcntl_exec", "putenv", "dl",
                      "mail", "fsockopen", "pfsockopen", "stream_socket_client", "curl_exec", "curl_multi_exec")


def _memory_mb() -> int:
    raw = os.environ.get("PVIZ_PHP_MEMORY_LIMIT_MB", "").strip()
    try:
        return max(64, int(raw)) if raw else DEFAULT_MEMORY_MB
    except ValueError:
        return DEFAULT_MEMORY_MB


def _interpreter():
    from analyzer.helper_resolution import INTERPRETER_SPECS, resolve_interpreter

    return resolve_interpreter(INTERPRETER_SPECS["php_runtime"], None)


def php_command(script: Path) -> Optional[List[str]]:
    res = _interpreter()
    if not res.available or res.path is None:
        return None
    return [str(res.path), "-n", "-d", "extension=tokenizer", "-d", "extension=ctype",
            "-d", f"memory_limit={_memory_mb()}M", "-d", "allow_url_fopen=0", "-d", "allow_url_include=0",
            "-d", "opcache.enable_cli=0", "-d", "display_errors=stderr", "-d", "zend.assertions=-1",
            "-d", "disable_functions=" + ",".join(DISABLED_FUNCTIONS), str(script)]


def _vendor_state(script: Path) -> Optional[str]:
    """None when the pinned parser is installed next to the helper, else the problem."""
    vendor = script.parent.parent / "vendor"
    if not (vendor / "autoload.php").is_file():
        return "vendor/autoload.php missing"
    try:
        installed = json.loads((vendor / "composer" / "installed.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as _exc:
        swallowed("analyzer/php/php_run:_vendor_state", _exc)
        return "vendor/composer/installed.json unreadable"
    pkgs = installed.get("packages") if isinstance(installed, dict) else installed
    versions = {p.get("name"): p.get("version") for p in pkgs or [] if isinstance(p, dict)}
    if versions.get("nikic/php-parser") != PHP_PARSER_VERSION:
        return f"nikic/php-parser {versions.get('nikic/php-parser')!r} installed, {PHP_PARSER_VERSION} required"
    return None


def _partial_extraction(model: Any) -> Optional[Dict[str, Any]]:
    return None  # PHP has no semantic step: every parsed file is complete at this engine's fidelity


def analyze_files_php(*, scan_root: Path, artifact_dir: Path, files: List[Path], cfg: Any = None) -> Dict[str, Any]:
    from analyzer.structural.bucket import run_structural_bucket

    from .frameworks import laravel_adapter, symfony_adapter
    from .http_clients import php_http_clients

    def prefix(helper: Path) -> Optional[List[str]]:
        if _vendor_state(helper) is not None:
            return None
        return php_command(helper)

    return run_structural_bucket(
        language=LANGUAGE,
        bucket=BUCKET,
        helper_key=HELPER_KEY,
        scan_root=scan_root,
        artifact_dir=artifact_dir,
        files=files,
        command_prefix=prefix,
        comment_syntax=COMMENT_SYNTAX,
        options={},
        timeout_env="PVIZ_PHP_HELPER_TIMEOUT_S",
        framework_adapters=(laravel_adapter, symfony_adapter, php_http_clients),
        partial_extraction=_partial_extraction,
    )


def probe():
    """Engine status of PHP: full when the helper resolves analyzer-relative, the pinned parser is
    installed next to it and the trusted PHP interpreter resolves."""
    from analyzer.helper_resolution import HELPER_SPECS, resolve_helper
    from core.language_engine_status import (
        AVAILABILITY_AVAILABLE, AVAILABILITY_UNAVAILABLE, FIDELITY_FULL, FIDELITY_UNAVAILABLE, EngineStatus,
    )

    res = resolve_helper(HELPER_SPECS[HELPER_KEY], None)
    interp = _interpreter()
    problem = None
    if not res.available or res.path is None:
        problem = f"pviz-php-extract unavailable: {res.reason}"
    elif (vs := _vendor_state(Path(res.path))) is not None:
        problem = f"pviz-php-extract parser not installed: {vs}"
    elif not interp.available or interp.path is None:
        problem = f"php interpreter unavailable: {interp.reason}"
    interpreter = {"key": "php_runtime", "path": str(interp.path) if interp.path else None, "source": interp.source}
    if problem is None:
        return EngineStatus(configured_engine="php-parser", engine_used="php-parser", engine_kind="external",
                            availability=AVAILABILITY_AVAILABLE, fidelity=FIDELITY_FULL, degraded=False,
                            reason=f"pviz-php-extract (nikic/php-parser {PHP_PARSER_VERSION}) resolved: {res.path}",
                            interpreter=interpreter)
    return EngineStatus(configured_engine="php-parser", engine_used="none", engine_kind="external",
                        availability=AVAILABILITY_UNAVAILABLE, fidelity=FIDELITY_UNAVAILABLE, degraded=True,
                        reason=problem, affected_capabilities=("php_nodes", "php_edges", "php_call_graph"),
                        interpreter=interpreter)
