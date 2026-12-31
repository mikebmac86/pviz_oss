# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional, Sequence

from analyzer.helper_resolution import (
    JAVA_INTERPRETER,
    KOTLIN_HELPER,
    HelperResolution,
    java_launcher_env,
    record_executed,
    resolve_helper,
    resolve_interpreter,
)

from .models import KotlinParsedFile, kotlin_parsed_file_from_json


class KotlinParserUnavailable(RuntimeError):
    pass


def resolve_kotlinparser_cli(explicit: Optional[Path] = None) -> HelperResolution:
    """Trusted resolution (PVIZ-105/106): config, PVIZ_KOTLINPARSER_BIN, the
    analyzer-relative deployed launcher, then PATH only with
    PVIZ_HELPER_ALLOW_PATH=1. A set-but-unusable explicit value is
    unavailable and never falls through."""
    return resolve_helper(KOTLIN_HELPER, explicit)


def find_kotlinparser_cli(explicit: Optional[Path] = None) -> Path:
    res = resolve_kotlinparser_cli(explicit)
    if not res.available or res.path is None:
        raise KotlinParserUnavailable(res.reason)
    return res.path


def _timeout_from_cfg(cfg: object, default: int = 120) -> int:
    try:
        return int(getattr(cfg, "kotlinparser_timeout_s", default) or default)
    except Exception:
        return default


def _run_cli(args: List[str], *, cfg: object, timeout_s: int, what: str) -> str:
    res = resolve_kotlinparser_cli(getattr(cfg, "kotlinparser_cli_path", None) if cfg else None)
    if not res.available or res.path is None:
        raise KotlinParserUnavailable(res.reason)
    cli = res.path
    # PVIZ-157: pin the launcher's JVM to the trusted-resolved java.
    java = resolve_interpreter(JAVA_INTERPRETER, getattr(cfg, "java_bin", None) if cfg else None)
    if not java.available or java.path is None:
        raise KotlinParserUnavailable(f"kotlinparser_cli requires a JVM: {java.reason}")

    try:
        p = subprocess.run(
            [str(cli), *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_s,
            env=java_launcher_env(java.path),
        )
    except subprocess.TimeoutExpired as e:
        raise KotlinParserUnavailable(f"kotlinparser_cli timed out after {timeout_s}s for {what}") from e
    except FileNotFoundError as e:
        raise KotlinParserUnavailable(f"kotlinparser_cli not executable: {cli}") from e

    out = p.stdout or ""
    err = p.stderr or ""
    if not out.strip():
        raise KotlinParserUnavailable(f"kotlinparser_cli produced no stdout rc={p.returncode} stderr={err[:500]}")
    record_executed(res)
    record_executed(java, scope="kotlin")
    return out


def run_kotlinparser_cli(path: Path, *, cfg: object = None) -> str:
    return _run_cli([str(path)], cfg=cfg, timeout_s=_timeout_from_cfg(cfg), what=str(path))


def _batch_timeout_from_cfg(cfg: object, n_files: int) -> int:
    """One JVM start plus a bounded per-file budget (PVIZ-031)."""
    try:
        per_file = int(getattr(cfg, "kotlinparser_batch_per_file_timeout_s", 5) or 5)
    except Exception:
        per_file = 5
    return _timeout_from_cfg(cfg) + per_file * max(0, int(n_files))


def _decode_jsonl(raw: str, origin: Path) -> List[KotlinParsedFile]:
    out: List[KotlinParsedFile] = []

    # records are separated by \n only: str.splitlines() also splits on U+0085 / U+2028 / U+2029 / \x1c-\x1e, which a
    # JSON string may carry unescaped (a decoded "\u0085" string literal), and would cut a record in two
    for lineno, line in enumerate(raw.split("\n"), 1):
        s = line.strip()
        if not s:
            continue
        try:
            data = json.loads(s)
            if isinstance(data, dict):
                out.append(kotlin_parsed_file_from_json(data))
        except Exception as e:
            swallowed("analyzer/kotlin/parse_kotlin/engine:_decode_jsonl", e)
            out.append(KotlinParsedFile(ok=False, parse_status="error", file_path=Path(str(origin)), error=f"jsonl_decode_error:line={lineno}:{type(e).__name__}:{str(e)[:200]}"))
    return out


def parse_kotlin_path(path: Path, *, cfg: object = None) -> List[KotlinParsedFile]:
    """Parse one file, or (directory mode) every .kt/.kts under a directory."""
    return _decode_jsonl(run_kotlinparser_cli(Path(path), cfg=cfg), Path(path))


def parse_kotlin_file_list(paths: Sequence[Path], *, cfg: object = None) -> List[KotlinParsedFile]:
    """
    PVIZ-031: parse exactly `paths` in one JVM via `kotlinparser_cli
    --files-from <list>`. The CLI emits one record per listed path, in list
    order, with file_path equal to the listed string, so each record is the
    record a per-file invocation would produce for an ok parse. Callers must
    re-parse non-ok or missing records per file. The list file lives in a
    private temp directory, never in the scanned repository.
    """
    items = [str(p) for p in paths]
    if not items:
        return []
    if any(("\n" in s) or ("\r" in s) for s in items):
        raise KotlinParserUnavailable("kotlinparser_cli file list cannot encode a path containing a newline")
    with tempfile.TemporaryDirectory(prefix="pviz-kotlin-batch-") as td:
        list_path = Path(td) / "files.txt"
        list_path.write_text("".join(s + "\n" for s in items), encoding="utf-8")
        raw = _run_cli(
            ["--files-from", str(list_path)],
            cfg=cfg,
            timeout_s=_batch_timeout_from_cfg(cfg, len(items)),
            what=f"{len(items)} listed files",
        )
    return _decode_jsonl(raw, list_path)


def parse_kotlin_file(path: Path, *, cfg: object = None) -> KotlinParsedFile:
    parsed = parse_kotlin_path(Path(path), cfg=cfg)
    if parsed:
        return parsed[0]
    return KotlinParsedFile(ok=False, parse_status="error", file_path=Path(path), error="kotlinparser_cli returned no parse records")
