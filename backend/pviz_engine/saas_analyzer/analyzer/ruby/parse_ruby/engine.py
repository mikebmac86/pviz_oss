# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import dataclasses
import json
import os
import subprocess
import time
import tempfile
from pathlib import Path
from typing import Any, Iterable, List, Optional, Sequence

from adapters.canonical import repo_rel, to_posix

from analyzer.helper_resolution import (
    RUBY_HELPER,
    RUBY_INTERPRETER,
    HelperResolution,
    interpreter_dir_env,
    record_executed,
    resolve_helper,
    resolve_interpreter,
    ruby_script_command,
)

from .models import RubyAnalysis, RubyAnalysisRequest, ruby_analysis_from_json


class RubyParserUnavailable(RuntimeError):
    """The pviz-ruby-extract CLI could not be located or started."""


class RubyParserRunFailed(RuntimeError):
    """Base of the failures one file can cause (fork patch 0148): the extractor timed out or exited
    non-zero on a request. Raised only as _RubyRunFailed, which is also a RubyParserError."""

    kind = "crash"


class RubyParserError(RuntimeError):
    """The CLI started but failed, timed out, or produced invalid output."""


class _RubyRunFailed(RubyParserError, RubyParserRunFailed):
    def __init__(self, message: str, kind: str) -> None:
        super().__init__(message)
        self.kind = kind


def resolve_rubyparser_cli(explicit: Optional[Path] = None) -> HelperResolution:
    """
    Trusted resolution (PVIZ-105/106): config, then PVIZ_RUBYPARSER_BIN
    (parser-specific name), then PVIZ_RUBY_EXTRACT (existing deployment
    convention), then the analyzer-relative deployed CLI under the single
    analyzer backend root, then PATH only with PVIZ_HELPER_ALLOW_PATH=1. A
    set-but-unusable explicit value is unavailable and never falls through.
    """
    return resolve_helper(RUBY_HELPER, explicit)


def find_rubyparser_cli(explicit: Optional[Path] = None) -> Path:
    res = resolve_rubyparser_cli(explicit)
    if not res.available or res.path is None:
        raise RubyParserUnavailable(res.reason)
    return res.path


def _timeout_from_cfg(cfg: object, default: int = 120) -> int:
    try:
        return int(getattr(cfg, "rubyparser_timeout_s", default) or default)
    except Exception:
        return default


# PVIZ-RELAUNCH-013 (engine patch 0008): the timeout scales with the number of
# files and stays inside the analysis deadline. Environment values (operator
# settings, no rebuild) take precedence over the config defaults.
DEADLINE_ENV = "PVIZ_ANALYSIS_DEADLINE_EPOCH"
DEADLINE_MARGIN_S = 60
MIN_TIMEOUT_S = 30


def _setting(cfg: object, attr: str, env: str, default: int) -> int:
    raw = os.environ.get(env, "").strip()
    try:
        if raw:
            return max(0, int(raw))
        return max(0, int(getattr(cfg, attr, default) or default))
    except (TypeError, ValueError):
        return default


def _timeout_for_files(cfg: object, n_files: int, now: Optional[float] = None) -> int:
    """Base + per-file budget, capped by the configured maximum and by the time left
    before the analysis deadline (minus a margin for the rest of the pipeline)."""
    base = _setting(cfg, "rubyparser_timeout_s", "PVIZ_RUBYPARSER_TIMEOUT_S", 120) or 120
    per_file_ms = _setting(cfg, "rubyparser_per_file_timeout_ms", "PVIZ_RUBYPARSER_PER_FILE_TIMEOUT_MS", 100)
    cap = _setting(cfg, "rubyparser_timeout_max_s", "PVIZ_RUBYPARSER_TIMEOUT_MAX_S", 900) or 900
    budget = min(cap, base + (per_file_ms * max(0, int(n_files)) + 999) // 1000)
    raw_deadline = os.environ.get(DEADLINE_ENV, "").strip()
    if raw_deadline:
        try:
            left = float(raw_deadline) - (time.time() if now is None else now) - DEADLINE_MARGIN_S
            budget = min(budget, max(MIN_TIMEOUT_S, int(left)))
        except ValueError:
            pass
    return max(MIN_TIMEOUT_S, int(budget))


def _max_bytes_from_cfg(cfg: object, default: int = 200_000_000) -> int:
    for attr in ("max_bytes_per_file", "max_file_bytes"):
        try:
            value = getattr(cfg, attr, None)
            if isinstance(value, int) and value > 0:
                return value
        except Exception:
            continue
    return default


def _rel_files(repo_root: Path, files: Sequence[Path]) -> List[str]:
    root = Path(repo_root).resolve()
    out: List[str] = []

    for path in files:
        try:
            absolute_path = Path(path).resolve()
            absolute_path.relative_to(root)
        except Exception:
            continue

        rel = to_posix(repo_rel(absolute_path, root))
        if rel:
            out.append(rel)

    return sorted(set(out))


def build_ruby_analysis_request(
    *,
    repo_root: Path,
    files: Sequence[Path],
    cfg: object,
) -> RubyAnalysisRequest:
    return RubyAnalysisRequest(
        repo_root=Path(repo_root).resolve(),
        files=_rel_files(Path(repo_root).resolve(), files),
        rails_mode=str(getattr(cfg, "rails_mode", "auto") or "auto"),
        include_constant_refs=bool(getattr(cfg, "include_constant_refs", True)),
        include_method_calls=bool(getattr(cfg, "include_method_calls", True)),
        include_rails_dsl=bool(getattr(cfg, "include_rails_dsl", True)),
        include_bundler_index=bool(getattr(cfg, "include_bundler_index", True)),
        include_dynamic_require_facts=bool(
            getattr(cfg, "include_dynamic_require_facts", True)
        ),
        max_bytes_per_file=_max_bytes_from_cfg(cfg),
    )


def _write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True), encoding="utf-8")


def _load_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


# "ruby_analysis@v1" is the current production value. The alternate name is
# accepted for a future compatible CLI rename.
_KNOWN_SCHEMAS = {"ruby_analysis@v1", "ruby_extract_result@v1"}


def _validate_analysis(
    analysis: RubyAnalysis,
    *,
    requested_files: Iterable[str],
) -> None:
    if analysis.schema_version not in _KNOWN_SCHEMAS:
        raise RubyParserError(
            f"unexpected Ruby analysis schema_version: {analysis.schema_version!r}"
        )

    requested = {str(value).strip() for value in requested_files if str(value).strip()}

    for rel in analysis.files.keys():
        normalized = str(rel).replace("\\", "/").strip()
        if not normalized:
            raise RubyParserError("Ruby analysis contained empty file path")
        if (
            normalized.startswith("/")
            or normalized.startswith("../")
            or "/../" in normalized
        ):
            raise RubyParserError(
                f"Ruby analysis contained unsafe file path: {rel!r}"
            )

    # Missing files can be legitimate skips (for example unreadable source), so
    # retain the signal without converting a partial parser result into a failure.
    missing = requested - set(analysis.files.keys())
    if missing:
        analysis.problems.append(f"missing_requested_files:{len(missing)}")


def _attach_handoff_meta(
    analysis: RubyAnalysis,
    *,
    cli: Path,
    timeout_s: int,
    request: RubyAnalysisRequest,
) -> None:
    """
    Preserve invocation facts with the analysis so later artifacts can identify
    the effective extractor and request options without re-reading work files.
    """
    try:
        analysis.meta.setdefault("parser", "pviz-ruby-extract")
        analysis.meta["cli_path"] = str(cli)
        analysis.meta["timeout_s"] = int(timeout_s)
        analysis.meta["files_requested"] = len(request.files)
        analysis.meta["request_options"] = {
            "rails_mode": request.rails_mode,
            "include_constant_refs": request.include_constant_refs,
            "include_method_calls": request.include_method_calls,
            "include_rails_dsl": request.include_rails_dsl,
            "include_bundler_index": request.include_bundler_index,
            "include_dynamic_require_facts": request.include_dynamic_require_facts,
            "max_bytes_per_file": request.max_bytes_per_file,
        }
    except Exception:
        # Metadata enrichment is diagnostic only; parser output remains valid if
        # a nonstandard immutable mapping is ever supplied by a future model.
        pass


def run_rubyparser_cli(
    *,
    repo_root: Path,
    files: Sequence[Path],
    cfg: object = None,
    work_dir: Optional[Path] = None,
) -> RubyAnalysis:
    cfg = cfg or object()
    repo_root = Path(repo_root).resolve()

    resolution = resolve_rubyparser_cli(getattr(cfg, "rubyparser_cli_path", None))
    if not resolution.available or resolution.path is None:
        raise RubyParserUnavailable(resolution.reason)
    cli = resolution.path
    request = build_ruby_analysis_request(
        repo_root=repo_root,
        files=files,
        cfg=cfg,
    )
    timeout_s = _timeout_for_files(cfg, len(request.files))

    if not request.files:
        return RubyAnalysis(
            schema_version="ruby_analysis@v1",
            meta={
                "parser": "pviz-ruby-extract",
                "files_in": 0,
                "files_parsed": 0,
                "empty_request": True,
                "cli_path": str(cli),
                "timeout_s": timeout_s,
            },
            files={},
            indexes={},
            problems=[],
            raw={},
        )

    # PVIZ-157: the extractor runs under the trusted-resolved ruby, never a
    # `#!/usr/bin/env ruby` PATH lookup.
    ruby = resolve_interpreter(RUBY_INTERPRETER, getattr(cfg, "ruby_bin", None))
    if not ruby.available or ruby.path is None:
        raise RubyParserUnavailable(ruby.reason)

    tmp_owner: Optional[tempfile.TemporaryDirectory[str]] = None
    if work_dir is None:
        tmp_owner = tempfile.TemporaryDirectory(prefix="pviz_ruby_")
        work = Path(tmp_owner.name)
    else:
        work = Path(work_dir)
        work.mkdir(parents=True, exist_ok=True)

    request_path = work / "ruby_analysis_request.json"
    result_path = work / "ruby_analysis_result.json"

    cmd = [
        *ruby_script_command(cli, ruby.path),
        "--repo-root",
        str(repo_root),
        "--files-json",
        str(request_path),
        "--out",
        str(result_path),
    ]

    def invoke(rels: List[str]) -> RubyAnalysis:
        """One extractor run over `rels` (the whole request, or a subset while a failure is isolated)."""
        whole = len(rels) == len(request.files)
        req = request if whole else dataclasses.replace(request, files=list(rels))
        limit_s = timeout_s if whole else _timeout_for_files(cfg, len(rels))
        try:
            result_path.unlink()
        except OSError as _exc:
            swallowed("analyzer/ruby/parse_ruby/engine:invoke", _exc)
            pass
        _write_json(request_path, req.to_json_obj())

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=False,
                timeout=limit_s,
                env=interpreter_dir_env(ruby.path),
            )
        except subprocess.TimeoutExpired as exc:
            raise _RubyRunFailed(
                f"pviz-ruby-extract timed out after {limit_s}s for {repo_root}", "timeout"
            ) from exc
        except FileNotFoundError as exc:
            raise RubyParserUnavailable(
                f"pviz-ruby-extract not executable: {cli}"
            ) from exc
        except OSError as exc:
            raise RubyParserUnavailable(
                f"pviz-ruby-extract could not start: {cli}: {exc}"
            ) from exc

        stderr = proc.stderr or ""
        stdout = proc.stdout or ""

        if proc.returncode != 0:
            raise _RubyRunFailed(
                f"pviz-ruby-extract failed rc={proc.returncode} "
                f"stderr={stderr[:800]} stdout={stdout[:400]}", "crash"
            )

        if not result_path.exists():
            raise RubyParserError(
                f"pviz-ruby-extract did not write result JSON: {result_path}; "
                f"stderr={stderr[:800]} stdout={stdout[:400]}"
            )

        try:
            data = _load_json(result_path)
        except Exception as exc:
            raise RubyParserError(
                f"Failed to read ruby_analysis result JSON: "
                f"{type(exc).__name__}: {exc}"
            ) from exc

        if not isinstance(data, dict):
            raise RubyParserError("Ruby parser result JSON was not an object")

        try:
            analysis = ruby_analysis_from_json(data)
            _validate_analysis(analysis, requested_files=req.files)
        except RubyParserError:
            raise
        except Exception as exc:
            raise RubyParserError(
                f"Failed to parse ruby_analysis result: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        return analysis

    try:
        # Fork patch 0148: a file that crashes or hangs the extractor is found, set aside and reported;
        # the other files are analysed in one run without it (analyzer/helper_isolation.py). Before,
        # Ruby failed as a whole.
        isolated: dict = {}
        try:
            analysis = invoke(list(request.files))
        except _RubyRunFailed as first:
            from analyzer.helper_isolation import exclude_offenders

            analysis, isolated, isolation = exclude_offenders(
                list(request.files), invoke, first, (_RubyRunFailed,), label="pviz-ruby-extract")
            # counted like any requested file the extractor did not return (missing_requested_files)
            analysis.problems.append(f"missing_requested_files:{len(isolated)}")
            for rel, why in sorted(isolated.items()):
                analysis.problems.append(f"{why} ({rel})"[:300])
            try:
                analysis.meta["helper_failure_isolation"] = {"files": dict(sorted(isolated.items())[:50]),
                                                             **isolation}
            except Exception:
                pass

        record_executed(resolution)
        record_executed(ruby, scope="ruby")
        _attach_handoff_meta(
            analysis,
            cli=cli,
            timeout_s=timeout_s,
            request=request,
        )
        return analysis

    finally:
        if tmp_owner is not None:
            tmp_owner.cleanup()


def parse_ruby_analysis(
    *,
    repo_root: Path,
    files: Sequence[Path],
    cfg: object = None,
    work_dir: Optional[Path] = None,
) -> RubyAnalysis:
    return run_rubyparser_cli(
        repo_root=repo_root,
        files=files,
        cfg=cfg,
        work_dir=work_dir,
    )
