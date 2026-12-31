# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

log = logging.getLogger(__name__)

from analyzer.helper_resolution import JAVA_INTERPRETER, HelperResolution, record_executed, resolve_interpreter

from .models import JavaImport, JavaParsedFile
from .regex_engine import _count_loc_code  # reuse LOC counter for now


class JavaParserUnavailable(RuntimeError):
    pass


class JavaParserTimeout(JavaParserUnavailable):
    """PVIZ-RELAUNCH-013 (engine patch 0012): the CLI hit its timeout. `partial` is what it
    wrote before it was stopped (complete JSONL rows can be kept)."""

    def __init__(self, message: str, partial: str = "") -> None:
        super().__init__(message)
        self.partial = partial


# ---------------------------------------------------------------------------
# Environment helpers
# ---------------------------------------------------------------------------

def _env(name: str, default: str = "") -> str:
    v = os.environ.get(name)
    return v.strip() if isinstance(v, str) and v.strip() else default


def _env_int(name: str, default: int) -> int:
    v = os.environ.get(name)
    if not isinstance(v, str) or not v.strip():
        return default
    try:
        return int(v.strip())
    except Exception:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    if not isinstance(v, str) or not v.strip():
        return default
    return v.strip().lower() in {"1", "true", "yes", "y", "on"}


def _java_resolution(java_bin: Optional[str] = None) -> HelperResolution:
    """PVIZ-157: trusted JVM (PVIZ-177: the configured `JavaAnalyzerCfg.java_bin`
    when set, then PVIZ_JAVA_BIN, JAVA_HOME, then the PATH's absolute
    entries); a set-but-unusable override never falls through."""
    res = resolve_interpreter(JAVA_INTERPRETER, java_bin)
    if not res.available or res.path is None:
        raise JavaParserUnavailable(f"javaparser CLI requires a JVM: {res.reason}")
    return res


def _java_bin(java_bin: Optional[str] = None) -> str:
    return str(_java_resolution(java_bin).path)


def _timeout_s() -> int:
    return _env_int("PVIZ_JAVAPARSER_TIMEOUT_S", 30)


def _batch_timeout_s() -> int:
    # Larger default because this parses many files in one JVM.
    return _env_int("PVIZ_JAVAPARSER_BATCH_TIMEOUT_S", 900)


# PVIZ-RELAUNCH-013 (engine patch 0012). P8: a 1,898-file Guava batch under the
# container-sized heap needs about 850-950 s; the fixed 900 s batch timeout cut it, and the
# per-file fallback then started one JVM per file and could not finish before the deadline.
# Now a batch is bounded by PVIZ_JAVAPARSER_BATCH_TIMEOUT_S (900 s) and by the time left before
# the analysis deadline the application passes (PVIZ_ANALYSIS_DEADLINE_EPOCH) minus
# DEADLINE_MARGIN_S for the stages after the parse. A batch that times out keeps the rows it
# finished (the CLI streams one JSONL row per file); the rest is retried in halves, each in a
# fresh JVM, while time is left, and is otherwise reported as files the parser could not
# analyze - never the unbounded per-file fallback (P9 measured Guava: one batch given the whole
# remaining budget did not finish in 1,370 s either). PVIZ_JAVAPARSER_BATCH_FILES > 0 splits the batch into chunks of
# that many files, one JVM each (off by default: P9 measured Guava at 400 files per chunk
# complete but at 1,833 s instead of about 900 s, because each JVM re-resolves the types).
DEADLINE_ENV = "PVIZ_ANALYSIS_DEADLINE_EPOCH"
# The error text of a file the parser could not reach within its time budget. The dispatcher
# (java_parse/engine.py) does not send such a file to the regex fallback: that would spend the
# time that is no longer there and present a weaker parse as a JavaParser one.
TIME_BUDGET_MARKER = "javaparser_time_budget:"
DEADLINE_MARGIN_S = 240
MIN_BATCH_TIMEOUT_S = 30


def _batch_files() -> int:
    return max(0, _env_int("PVIZ_JAVAPARSER_BATCH_FILES", 0))


def _time_left() -> Optional[float]:
    raw = os.environ.get(DEADLINE_ENV, "").strip()
    if not raw:
        return None
    try:
        return float(raw) - time.time() - DEADLINE_MARGIN_S
    except ValueError:
        return None


def _debug_enabled() -> bool:
    return _env_bool("PVIZ_JAVAPARSER_DEBUG", False)


def _batch_enabled() -> bool:
    # Default true. If the deployed jar does not support --file-list yet,
    # the wrapper falls back to per-file mode.
    return _env_bool("PVIZ_JAVAPARSER_BATCH", True)


def _invoke_mode() -> str:
    """
    Supported:
      - auto: try java -jar first; retry classpath mode on manifest/main-class failure
      - jar: only java -jar
      - classpath: only java -cp <jar> <main-class>
    """
    v = _env("PVIZ_JAVAPARSER_INVOKE_MODE", "auto").lower()
    return v if v in {"auto", "jar", "classpath"} else "auto"


def _main_class() -> str:
    return _env("PVIZ_JAVAPARSER_MAIN_CLASS", "com.pviz.javaparsercli.Main")


def _lang() -> str:
    return _env("PVIZ_JAVAPARSER_LANG", "BLEEDING_EDGE")


def _classpath_for_symbol_solving() -> Optional[str]:
    """
    Forwarded to the Java CLI as --classpath.

    This is not the classpath used to run the CLI itself.
    """
    v = _env("PVIZ_JAVAPARSER_CLASSPATH", "")
    return v or None


def _root_for_symbol_solving() -> Optional[Path]:
    """
    Optional repo root forwarded to the Java CLI as --root.

    This env-based root takes precedence over the repo_root argument passed to
    parse_java_files(...), which keeps SaaS runtime overrides explicit.
    """
    v = _env("PVIZ_JAVAPARSER_ROOT", "")
    if not v:
        return None

    p = Path(v).expanduser()
    try:
        p = p.resolve()
    except Exception:
        pass

    if not p.exists() or not p.is_dir():
        raise JavaParserUnavailable(f"PVIZ_JAVAPARSER_ROOT points to missing/non-directory path: {p}")

    return p


def _effective_root(repo_root: Optional[Path]) -> Optional[Path]:
    env_root = _root_for_symbol_solving()
    if env_root is not None:
        return env_root

    if repo_root is None:
        return None

    p = Path(repo_root).expanduser()
    try:
        p = p.resolve()
    except Exception:
        pass

    if not p.exists() or not p.is_dir():
        raise JavaParserUnavailable(f"repo_root points to missing/non-directory path: {p}")

    return p


def _backend_root() -> Path:
    # javaparser_engine.py -> java_parse/ -> java/ -> analyzer/ -> saas_analyzer/ -> backend/
    return Path(__file__).resolve().parents[4]


def _bundled_jar() -> Path:
    return _backend_root() / "tools" / "javaparser_cli" / "build" / "libs" / "pviz-javaparser-cli-all.jar"


def _stale_jar_identity(jar: Path):
    """PVIZ-247: the jar's BuildIdentity when it is proven stale, else None."""
    from analyzer.helper_build_identity import artifact_identity

    ident = artifact_identity("javaparser_cli", jar, _backend_root())
    return ident if ident.stale else None


def _repo_relative_jar_candidate() -> Optional[Path]:
    # Implicit discovery never selects a jar whose recorded build identity is
    # stale (PVIZ-247, like the PVIZ-158 native helpers).
    candidate = _bundled_jar()
    if not (candidate.exists() and candidate.is_file()):
        return None
    return None if _stale_jar_identity(candidate) is not None else candidate


def _jar_path() -> Path:
    """
    SaaS/runtime contract (PVIZ-030):

      1. PVIZ_JAVAPARSER_JAR, if set, takes precedence (explicit override).
      2. Otherwise, autodiscover the bundled fat jar at a repo-relative path
         (backend/tools/javaparser_cli/build/libs/pviz-javaparser-cli-all.jar),
         independent of process CWD.
    """
    jar = _env("PVIZ_JAVAPARSER_JAR", "")
    if jar:
        p = Path(jar).expanduser()
        try:
            p = p.resolve()
        except Exception:
            pass

        if not p.exists() or not p.is_file():
            raise JavaParserUnavailable(f"PVIZ_JAVAPARSER_JAR points to missing file: {p}")

        return p

    discovered = _repo_relative_jar_candidate()
    if discovered is not None:
        return discovered

    bundled = _bundled_jar()
    stale = _stale_jar_identity(bundled) if bundled.is_file() else None
    if stale is not None:
        raise JavaParserUnavailable(
            f"{stale.reason}; it is never selected implicitly -- rebuild it from the current source "
            "(see tools/HELPER_PACKAGING.md) or set PVIZ_JAVAPARSER_JAR"
        )

    raise JavaParserUnavailable(
        "PVIZ_JAVAPARSER_JAR is not set and no bundled JavaParser CLI jar was found at "
        "the expected repo-relative path "
        "(backend/tools/javaparser_cli/build/libs/pviz-javaparser-cli-all.jar)"
    )


# ---------------------------------------------------------------------------
# CLI invocation
# ---------------------------------------------------------------------------

def _common_cli_args(*, repo_root: Optional[Path]) -> List[str]:
    args: List[str] = []

    root = _effective_root(repo_root)
    if root is not None:
        args.extend(["--root", str(root)])

    cp = _classpath_for_symbol_solving()
    if cp:
        args.extend(["--classpath", cp])

    lang = _lang()
    if lang:
        args.extend(["--lang", lang])

    return args


def _cli_args_file(file_path: Path, *, repo_root: Optional[Path] = None) -> List[str]:
    return ["--file", str(file_path), *_common_cli_args(repo_root=repo_root)]


def _cli_args_file_list(
    file_list_path: Path,
    *,
    repo_root: Optional[Path] = None,
) -> List[str]:
    """
    New jar contract.

    Expected Java CLI behavior:
      --file-list <txt file containing one path per line>
      --format jsonl

    stdout may be either:
      - JSONL: one object per parsed file
      - JSON: {"files":[...]} or {"results":[...]} or [...]
    """
    return [
        "--file-list",
        str(file_list_path),
        "--format",
        "jsonl",
        *_common_cli_args(repo_root=repo_root),
    ]


def _cmd_jar(java: str, jar: Path, cli_args: List[str]) -> List[str]:
    return [java, "-jar", str(jar), *cli_args]


def _cmd_classpath(java: str, jar: Path, cli_args: List[str]) -> List[str]:
    return [java, "-cp", str(jar), _main_class(), *cli_args]


def _run_cmd(cmd: List[str], timeout_s: int) -> Tuple[int, str, str]:
    try:
        p = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_s,
        )
    except FileNotFoundError as e:
        java = cmd[0] if cmd else "java"
        raise JavaParserUnavailable(f"java binary not found: {java}") from e
    except subprocess.TimeoutExpired as e:
        partial = e.stdout or e.output or ""
        if isinstance(partial, bytes):
            partial = partial.decode("utf-8", errors="replace")
        raise JavaParserTimeout(f"javaparser cli timed out after {timeout_s}s: {cmd!r}", partial) from e

    return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()


def _looks_like_jar_invocation_problem(stdout: str, stderr: str) -> bool:
    text = f"{stdout}\n{stderr}".lower()
    return any(
        needle in text
        for needle in (
            "no main manifest attribute",
            "could not find or load main class",
            "classnotfoundexception",
            "main method not found",
        )
    )


def _looks_like_batch_unsupported(stdout: str, stderr: str) -> bool:
    text = f"{stdout}\n{stderr}".lower()
    return any(
        needle in text
        for needle in (
            "unknown option",
            "unrecognized option",
            "file-list",
            "--file-list",
            "usage:",
            "missing required option: file",
            "missing required option --file",
        )
    )


def _decode_json_output(cmd: List[str], rc: int, out: str, err: str) -> Dict[str, Any]:
    if not out and rc != 0:
        raise JavaParserUnavailable(
            f"javaparser cli failed cmd={cmd!r} rc={rc}: stderr={err[:2000]}"
        )

    if not out:
        raise JavaParserUnavailable(
            f"javaparser cli produced no output cmd={cmd!r} rc={rc}: stderr={err[:2000]}"
        )

    try:
        data = json.loads(out)
    except Exception as e:
        raise JavaParserUnavailable(
            f"javaparser cli returned non-json output cmd={cmd!r} rc={rc}: "
            f"stdout={out[:2000]} stderr={err[:2000]}"
        ) from e

    if not isinstance(data, dict):
        raise JavaParserUnavailable(
            f"javaparser cli returned non-object JSON cmd={cmd!r} rc={rc}: stdout={out[:1000]}"
        )

    return data


def _run_cli_args(
    cli_args: List[str], *, timeout_s: int, java_bin: Optional[str] = None,
) -> Tuple[List[str], int, str, str]:
    jar = _jar_path()
    java_res = _java_resolution(java_bin)
    java = str(java_res.path)
    mode = _invoke_mode()
    record_executed(java_res, scope="java")

    if mode == "jar":
        cmd = _cmd_jar(java, jar, cli_args)
        rc, out, err = _run_cmd(cmd, timeout_s)
        return cmd, rc, out, err

    if mode == "classpath":
        cmd = _cmd_classpath(java, jar, cli_args)
        rc, out, err = _run_cmd(cmd, timeout_s)
        return cmd, rc, out, err

    jar_cmd = _cmd_jar(java, jar, cli_args)
    rc, out, err = _run_cmd(jar_cmd, timeout_s)

    if out:
        # Return output to caller. JSON decode happens at the caller layer.
        return jar_cmd, rc, out, err

    if rc != 0 and (_looks_like_jar_invocation_problem(out, err) or not out):
        cp_cmd = _cmd_classpath(java, jar, cli_args)
        rc2, out2, err2 = _run_cmd(cp_cmd, timeout_s)
        return cp_cmd, rc2, out2, err2

    return jar_cmd, rc, out, err


# ---------------------------------------------------------------------------
# PVIZ-151 (PASS-51): type-solver report
# ---------------------------------------------------------------------------

# The CLI writes one java_type_solver@v1 object per invocation to the path
# given with --solver-report: which source roots the solver was built from
# (convention `*/src/<set>/java` roots, package-vs-path derived roots), the
# derived-root scan counters, and how many solver bindings it rejected
# (PVIZ-152). parse_java_files resets it; per-file fallback invocations
# accumulate their counters into one record.
_SOLVER_REPORT: Optional[Dict[str, Any]] = None
_SOLVER_COUNTERS = ("files_parsed", "import_contradictions_rejected")


# What the CLI absorbed (Diag.java), summed over every invocation of a parse: a batch replaces the stored report, but the counts of the
# batches before it must not be lost. Key (site, exception class) -> {count, is_error, sample, file}.
_SWALLOWED: Dict[Any, Dict[str, Any]] = {}
_SWALLOWED_OVERFLOW = 0
_UNSOLVED_ROOTS: Dict[str, int] = {}


def _accumulate_swallowed(section: Any) -> None:
    global _SWALLOWED_OVERFLOW
    if not isinstance(section, dict):
        return
    _SWALLOWED_OVERFLOW += int(section.get("overflow") or 0)
    for r in section.get("unsolved_roots") or ():
        if isinstance(r, dict) and r.get("root"):
            _UNSOLVED_ROOTS[str(r["root"])] = _UNSOLVED_ROOTS.get(str(r["root"]), 0) + int(r.get("count") or 0)
    for row in section.get("by_site") or ():
        if not isinstance(row, dict):
            continue
        key = (str(row.get("site")), str(row.get("exception")))
        cur = _SWALLOWED.get(key)
        if cur is None:
            _SWALLOWED[key] = {"site": key[0], "exception": key[1], "count": int(row.get("count") or 0),
                               "is_error": bool(row.get("is_error")), "sample": str(row.get("sample") or ""), "file": str(row.get("file") or "")}
        else:
            cur["count"] += int(row.get("count") or 0)


def _swallowed_section() -> Dict[str, Any]:
    rows = sorted(_SWALLOWED.values(), key=lambda r: (-r["count"], r["site"], r["exception"]))
    return {"total": sum(r["count"] for r in rows), "errors": sum(r["count"] for r in rows if r["is_error"]),
            "overflow": _SWALLOWED_OVERFLOW, "by_site": rows,
            "unsolved_roots": [{"root": k, "count": v} for k, v in sorted(_UNSOLVED_ROOTS.items(), key=lambda kv: (-kv[1], kv[0]))]}


def reset_type_solver_report() -> None:
    global _SOLVER_REPORT, _SWALLOWED_OVERFLOW
    _SOLVER_REPORT = None
    _SWALLOWED.clear()
    _UNSOLVED_ROOTS.clear()
    _SWALLOWED_OVERFLOW = 0


def last_type_solver_report() -> Optional[Dict[str, Any]]:
    """The java_type_solver@v1 report of the latest parse (None when no
    CLI invocation produced one, e.g. regex engine or an old jar)."""
    return json.loads(json.dumps(_SOLVER_REPORT)) if _SOLVER_REPORT is not None else None


def _record_solver_report(report: Dict[str, Any], *, invocation: str) -> None:
    global _SOLVER_REPORT
    _accumulate_swallowed(report.get("swallowed"))
    if _SOLVER_REPORT is None or invocation == "batch":
        _SOLVER_REPORT = dict(report)
        _SOLVER_REPORT["invocation"] = invocation
        _SOLVER_REPORT["invocations"] = 1
        _SOLVER_REPORT["swallowed"] = _swallowed_section()
        return
    merged = dict(report)
    for key in _SOLVER_COUNTERS:
        merged[key] = int(_SOLVER_REPORT.get(key) or 0) + int(report.get(key) or 0)
    merged["invocation"] = invocation
    merged["invocations"] = int(_SOLVER_REPORT.get("invocations") or 0) + 1
    merged["swallowed"] = _swallowed_section()
    _SOLVER_REPORT = merged


def _run_cli_args_reporting(
    cli_args: List[str], *, timeout_s: int, invocation: str, java_bin: Optional[str] = None,
) -> Tuple[List[str], int, str, str]:
    """_run_cli_args plus --solver-report; records the report when the
    CLI wrote a well-formed one (older jars ignore the flag)."""
    fd, name = tempfile.mkstemp(suffix=".java-solver.json")
    os.close(fd)
    report_path = Path(name)
    try:
        result = _run_cli_args(
            [*cli_args, "--solver-report", str(report_path)], timeout_s=timeout_s, java_bin=java_bin,
        )
        try:
            data = json.loads(report_path.read_text(encoding="utf-8") or "null")
        except Exception as _exc:
            swallowed("analyzer/java/java_parse/javaparser_engine:_run_cli_args_reporting", _exc)
            data = None
        if isinstance(data, dict) and data.get("schema_version") == "java_type_solver@v1":
            _record_solver_report(data, invocation=invocation)
        return result
    finally:
        try:
            report_path.unlink(missing_ok=True)
        except Exception as _exc:
            swallowed("analyzer/java/java_parse/javaparser_engine:_run_cli_args_reporting", _exc)
            pass


def _run_javaparser_cli(
    file_path: Path, *, repo_root: Optional[Path] = None, java_bin: Optional[str] = None,
) -> Dict[str, Any]:
    cli_args = _cli_args_file(file_path, repo_root=repo_root)
    cmd, rc, out, err = _run_cli_args_reporting(
        cli_args, timeout_s=_timeout_s(), invocation="per_file", java_bin=java_bin,
    )

    try:
        return _decode_json_output(cmd, rc, out, err)
    except JavaParserUnavailable as e:
        raise JavaParserUnavailable(
            f"javaparser single-file cli failed. cmd={cmd!r} rc={rc} stderr={err[:1000]} error={e}"
        ) from e


def _decode_batch_output(cmd: List[str], rc: int, out: str, err: str) -> List[Dict[str, Any]]:
    if not out and rc != 0:
        raise JavaParserUnavailable(
            f"javaparser batch cli failed cmd={cmd!r} rc={rc}: stderr={err[:2000]}"
        )

    if not out:
        raise JavaParserUnavailable(
            f"javaparser batch cli produced no output cmd={cmd!r} rc={rc}: stderr={err[:2000]}"
        )

    # Prefer JSONL. This lets the jar stream one file result per line.
    rows: List[Dict[str, Any]] = []
    jsonl_ok = True

    # Rows are separated by \n only: str.splitlines() also splits on U+2028 / U+2029 / U+0085, which a source file's
    # string or comment can carry unescaped, and would cut a row in two. A cut row made this decoder reject the whole
    # batch and the engine fall back to one JVM per file (20-50x slower).
    for line in out.split("\n"):
        s = line.strip()
        if not s:
            continue
        try:
            item = json.loads(s)
        except Exception as _exc:
            swallowed("analyzer/java/java_parse/javaparser_engine:_decode_batch_output", _exc)
            jsonl_ok = False
            rows = []
            break

        if isinstance(item, dict):
            rows.append(item)
        else:
            jsonl_ok = False
            rows = []
            break

    if jsonl_ok and rows:
        return rows

    # Also accept aggregate JSON for early/simple jar implementation.
    try:
        data = json.loads(out)
    except Exception as e:
        raise JavaParserUnavailable(
            f"javaparser batch cli returned non-json output cmd={cmd!r} rc={rc}: "
            f"stdout={out[:2000]} stderr={err[:2000]}"
        ) from e

    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]

    if isinstance(data, dict):
        for key in ("files", "results", "parsed", "items"):
            v = data.get(key)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]

        # Accept one object as a degenerate one-file result.
        if data.get("file") or data.get("path"):
            return [data]

    raise JavaParserUnavailable(
        f"javaparser batch cli returned unsupported JSON shape cmd={cmd!r}: stdout={out[:2000]}"
    )


def _write_file_list(paths: Sequence[Path]) -> Tuple[Optional[Path], List[Path]]:
    """Write the helper's one-path-per-line file list; return (list file or None, paths left out).

    A file name may contain a line break (git allows it). Written into the list it would read as several paths, and
    the extra lines would be paths of the attacker's choosing for the JVM to open (2026-12 security review), so such a
    file is left out. The Kotlin helper's list is guarded the same way."""
    keep = [p for p in paths if "\n" not in str(p) and "\r" not in str(p)]
    skipped = [p for p in paths if p not in keep]
    if not keep:
        return None, skipped
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".java-files.txt", delete=False) as f:
        for p in keep:
            f.write(str(Path(p).resolve()))
            f.write("\n")
        return Path(f.name), skipped


def _run_javaparser_cli_batch(
    paths: Sequence[Path],
    *,
    repo_root: Optional[Path],
    java_bin: Optional[str] = None,
    timeout_s: Optional[int] = None,
    invocation: str = "batch",
) -> List[Dict[str, Any]]:
    if not paths:
        return []

    list_path, skipped = _write_file_list(paths)
    if skipped:
        log.warning("javaparser: %d path(s) with a line break in the name were left out of the file list", len(skipped))
    if list_path is None:
        return []

    try:
        cli_args = _cli_args_file_list(list_path, repo_root=repo_root)
        cmd, rc, out, err = _run_cli_args_reporting(
            cli_args, timeout_s=timeout_s or _batch_timeout_s(), invocation=invocation, java_bin=java_bin,
        )

        if rc != 0 and _looks_like_batch_unsupported(out, err):
            raise JavaParserUnavailable(
                f"javaparser batch mode appears unsupported by jar. cmd={cmd!r} stderr={err[:1000]}"
            )

        return _decode_batch_output(cmd, rc, out, err)

    finally:
        try:
            list_path.unlink(missing_ok=True)
        except Exception as _exc:
            swallowed("analyzer/java/java_parse/javaparser_engine:_run_javaparser_cli_batch", _exc)
            pass


def _complete_rows(partial: str) -> List[Dict[str, Any]]:
    """The complete JSONL rows of a batch that was stopped (the last line may be cut)."""
    rows: List[Dict[str, Any]] = []
    lines = (partial or "").split("\n")
    for line in lines[:-1] if not (partial or "").endswith("\n") else lines:
        s = line.strip()
        if not s:
            continue
        try:
            item = json.loads(s)
        except Exception as _exc:
            swallowed("analyzer/java/java_parse/javaparser_engine:_complete_rows", _exc)
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def _run_batches_bounded(
    files: Sequence[Path],
    *,
    repo_root: Optional[Path],
    java_bin: Optional[str],
) -> Tuple[List[Dict[str, Any]], Dict[str, str], Dict[str, int]]:
    """(rows, failed {abs path: reason}, stats). See PVIZ_JAVAPARSER_BATCH_FILES above."""
    size = _batch_files() or max(1, len(files))
    queue = deque(list(files[i:i + size]) for i in range(0, len(files), size))
    rows_all: List[Dict[str, Any]] = []
    failed: Dict[str, str] = {}
    stats = {"chunks": 0, "chunk_timeouts": 0, "rows_salvaged": 0, "files_timed_out": 0, "files_deadline": 0}
    first = True
    while queue:
        chunk = queue.popleft()
        left = _time_left()
        if left is not None and left < MIN_BATCH_TIMEOUT_S:
            for p in chunk:
                failed[_abs(p)] = f"{TIME_BUDGET_MARKER} not run, the analysis deadline was reached"
            stats["files_deadline"] += len(chunk)
            continue
        timeout = _batch_timeout_s() if left is None else max(MIN_BATCH_TIMEOUT_S, min(_batch_timeout_s(), int(left)))
        stats["chunks"] += 1
        t_chunk = time.time()
        try:
            rows_all.extend(_run_javaparser_cli_batch(
                chunk, repo_root=repo_root, java_bin=java_bin, timeout_s=timeout,
                invocation="batch" if first else "batch_chunk"))
            first = False
            _note("javaparser_batch_done", files=len(chunk), seconds=round(time.time() - t_chunk, 1), timeout_s=timeout)
        except JavaParserTimeout as e:
            first = False
            stats["chunk_timeouts"] += 1
            done = _complete_rows(e.partial)
            stats["rows_salvaged"] += len(done)
            _note("javaparser_batch_timeout", files=len(chunk), timeout_s=timeout, rows_salvaged=len(done),
                  time_left_s=None if left is None else int(left))
            rows_all.extend(done)
            seen = {_abs(_path_from_batch_item(r, repo_root=repo_root)) for r in done}
            rest = [p for p in chunk if _abs(p) not in seen]
            if len(rest) == 1:
                failed[_abs(rest[0])] = f"{TIME_BUDGET_MARKER} timed out after {timeout}s on this file"
                stats["files_timed_out"] += 1
            elif rest:
                half = (len(rest) + 1) // 2
                queue.appendleft(rest[half:])
                queue.appendleft(rest[:half])
    return rows_all, failed, stats


def _note(event: str, **fields: Any) -> None:
    """One progress line on stderr (the analyzer child's log), never an error."""
    try:
        print(f"[JAVAPARSER] {event} " + " ".join(f"{k}={v}" for k, v in fields.items()), file=sys.stderr, flush=True)
    except Exception:
        pass


def _abs(p: Path) -> str:
    try:
        return str(Path(p).resolve())
    except Exception:
        return str(p)


# ---------------------------------------------------------------------------
# Mapping helpers
# ---------------------------------------------------------------------------

def _to_str_list(v: Any) -> List[str]:
    if not isinstance(v, list):
        return []
    out: List[str] = []
    for x in v:
        if x is None:
            continue
        s = str(x).strip()
        if s:
            out.append(s)
    return out


def _dedupe_sorted(v: List[str]) -> List[str]:
    return sorted(set(s for s in v if s))


def _compute_classes_fq(package: Optional[str], classes: List[str]) -> Optional[List[str]]:
    if not package or not classes:
        return None

    pkg = package.strip()
    if not pkg:
        return None

    return _dedupe_sorted([f"{pkg}.{c}" for c in classes if c])


def _parse_imports(
    data: Dict[str, Any],
) -> Tuple[
    Optional[List[JavaImport]],
    Optional[List[str]],
    Optional[List[str]],
    Optional[List[str]],
]:
    """
    Support multiple JSON shapes:
      - "imports": ["a.b.C", "static x.y.Z.*", "a.b.*"]
      - "imports": [{"target":"a.b.C","is_static":false,"is_wildcard":false}, ...]
      - "imports": [{"name":"a.b.C","static":false,"wildcard":false}, ...]
    """
    raw_imports = data.get("imports")
    imports_raw: List[str] = []
    parsed: List[JavaImport] = []

    if isinstance(raw_imports, list):
        for item in raw_imports:
            if isinstance(item, str):
                s = item.strip()
                if not s:
                    continue

                imports_raw.append(s)

                is_static = False
                s2 = s
                if s2.startswith("static "):
                    is_static = True
                    s2 = s2[len("static ") :].strip()

                is_wildcard = s2.endswith(".*")
                target = s2[:-2] if is_wildcard else s2

                if target:
                    parsed.append(
                        JavaImport(
                            target=target,
                            is_wildcard=is_wildcard,
                            is_static=is_static,
                        )
                    )

            elif isinstance(item, dict):
                target = item.get("target") or item.get("name") or item.get("import")
                target_s = target.strip() if isinstance(target, str) else ""

                is_static = item.get("is_static")
                if not isinstance(is_static, bool):
                    is_static = item.get("static")
                is_static_b = bool(is_static)

                is_wildcard = item.get("is_wildcard")
                if not isinstance(is_wildcard, bool):
                    is_wildcard = item.get("wildcard")
                is_wild_b = bool(is_wildcard)

                if target_s:
                    imports_raw.append(target_s)

                    if target_s.endswith(".*"):
                        is_wild_b = True
                        target_s = target_s[:-2]

                    parsed.append(
                        JavaImport(
                            target=target_s,
                            is_wildcard=is_wild_b,
                            is_static=is_static_b,
                        )
                    )

    if not parsed and not imports_raw:
        return None, None, None, None

    imports_wildcard = _dedupe_sorted([i.target for i in parsed if i.is_wildcard])
    imports_static = _dedupe_sorted([i.target for i in parsed if i.is_static])
    imports = sorted(parsed, key=lambda x: (x.target, x.is_static, x.is_wildcard))

    return imports, _dedupe_sorted(imports_raw), imports_static or None, imports_wildcard or None


def _parse_annotations(
    data: Dict[str, Any],
) -> Tuple[Optional[Dict[str, int]], Optional[Dict[str, List[str]]]]:
    ann = data.get("annotations")
    annotations: Optional[Dict[str, int]] = None

    if isinstance(ann, dict):
        tmp: Dict[str, int] = {}
        for k, v in ann.items():
            if not isinstance(k, str) or not k.strip():
                continue
            try:
                n = int(v)
            except Exception:
                n = 0
            if n > 0:
                tmp[k.strip()] = n
        annotations = tmp or None

    elif isinstance(ann, list):
        tmp: Dict[str, int] = {}
        for x in ann:
            if x is None:
                continue
            s = str(x).strip()
            if not s:
                continue
            tmp[s] = tmp.get(s, 0) + 1
        annotations = tmp or None

    decl = data.get("decl_annotations")
    decl_annotations: Optional[Dict[str, List[str]]] = None

    if isinstance(decl, dict):
        tmp2: Dict[str, List[str]] = {}
        for k, v in decl.items():
            if not isinstance(k, str) or not k.strip():
                continue
            vals = _to_str_list(v)
            if vals:
                tmp2[k.strip()] = _dedupe_sorted(vals)
        decl_annotations = tmp2 or None

    return annotations, decl_annotations

def _parse_member_detail(
    data: Dict[str, Any],
) -> Tuple[List[str], List[str], List[str], List[str], List[str], List[str]]:
    """
    Preserve CLI member categories while keeping legacy compatibility aggregates.

    The current Java CLI emits constructors inside "methods" as:
      ClassName::<init>

    Return order:
      functions_compat,
      methods,
      constructors,
      fields,
      enum_constants,
      record_components
    """
    methods_raw = _dedupe_sorted(_to_str_list(data.get("methods")))

    constructors: List[str] = []
    methods: List[str] = []

    for name in methods_raw:
        if name.endswith("::<init>"):
            ctor_name = name[: -len("::<init>")].strip()
            if ctor_name:
                constructors.append(ctor_name)
        else:
            methods.append(name)

    fields = _dedupe_sorted(_to_str_list(data.get("fields")))
    enum_constants = _dedupe_sorted(_to_str_list(data.get("enum_constants")))
    record_components = _dedupe_sorted(_to_str_list(data.get("record_components")))

    return (
        methods_raw,
        _dedupe_sorted(methods),
        _dedupe_sorted(constructors),
        fields,
        enum_constants,
        record_components,
    )


def _parse_dict_list(data: Dict[str, Any], key: str) -> Optional[List[Dict[str, Any]]]:
    """
    Tolerant parse of a JSON array-of-objects field (call-graph evidence).

    Unlike _to_str_list, entries here are structured records, not bare
    strings, so no stringification/dedup is applied -- each entry is a
    distinct call site / declaration, not a unique fact.
    """
    raw = data.get(key)
    if not isinstance(raw, list):
        return None

    out: List[Dict[str, Any]] = []
    for item in raw:
        if isinstance(item, dict):
            out.append(item)

    return out or None


def _parse_bool(data: Dict[str, Any], key: str, default: bool = False) -> bool:
    value = data.get(key, default)

    if isinstance(value, bool):
        return value

    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}

    return bool(value)

def _error_snippet(prefix: str, msg: str) -> str:
    limit = 1200 if _debug_enabled() else 200
    return f"{prefix}: {msg}"[:limit]


def _read_loc_code(path: Path) -> Optional[int]:
    try:
        try:
            raw = Path(path).read_text("utf-8")
        except UnicodeDecodeError as _exc:
            swallowed("analyzer/java/java_parse/javaparser_engine:_read_loc_code", _exc)
            raw = Path(path).read_text("latin-1", errors="replace")
        return _count_loc_code(raw)
    except Exception as _exc:
        swallowed("analyzer/java/java_parse/javaparser_engine:_read_loc_code", _exc)
        return None


def _path_from_batch_item(
    data: Dict[str, Any],
    *,
    repo_root: Optional[Path],
    fallback: Optional[Path] = None,
) -> Path:
    raw = data.get("path") or data.get("file") or data.get("filename")

    if isinstance(raw, str) and raw.strip():
        s = raw.strip()
        p = Path(s)

        if p.is_absolute():
            return p

        root = repo_root
        if root is not None:
            return Path(root) / p

        return p

    if fallback is not None:
        return Path(fallback)

    return Path("")


def _parsed_file_from_data(
    path: Path,
    data: Dict[str, Any],
    *,
    loc_code: Optional[int] = None,
) -> JavaParsedFile:
    """
    Convert one JavaParser CLI JSON result into the normalized Python model.

    Preserve all available syntax and resolution evidence. Edge policy remains
    downstream: this function carries facts but does not infer graph edges.
    """
    status = "ok"
    err: Optional[str] = None

    ok = bool(data.get("ok", True))
    if not ok:
        status = "error"
        err = str(data.get("error") or "javaparser cli reported ok=false")[
            : 1200 if _debug_enabled() else 200
        ]

    cli_parse_status = data.get("parse_status")
    if status == "ok" and isinstance(cli_parse_status, str):
        parsed_status = cli_parse_status.strip().lower()
        if parsed_status in {"ok", "warn", "error", "partial"}:
            status = parsed_status

    if err is None and status == "error":
        err = str(data.get("error") or "javaparser cli reported parse_status=error")[
            : 1200 if _debug_enabled() else 200
        ]

    pkg = data.get("package") if isinstance(data.get("package"), str) else None

    classes = _to_str_list(data.get("declared_types")) or _to_str_list(data.get("types"))

    (
        functions,
        methods,
        constructors,
        fields,
        enum_constants,
        record_components,
    ) = _parse_member_detail(data)

    # Legacy compatibility aggregate expected by existing downstream code.
    globals_: List[str] = []
    globals_.extend(fields)
    globals_.extend(enum_constants)
    globals_.extend(record_components)

    exports = _to_str_list(data.get("exports"))
    if not exports:
        exports = list(classes)

    imports, imports_raw, imports_static, imports_wildcard = _parse_imports(data)
    annotations, decl_annotations = _parse_annotations(data)

    classes = _dedupe_sorted(classes)
    functions = _dedupe_sorted(functions)
    globals_ = _dedupe_sorted(globals_)
    exports = _dedupe_sorted(exports)

    classes_fq_from_cli = _to_str_list(data.get("declared_types_fq"))
    if classes_fq_from_cli:
        classes_fq = _dedupe_sorted(classes_fq_from_cli)
    else:
        classes_fq = _compute_classes_fq(pkg, classes)

    annotations_fq = _dedupe_sorted(_to_str_list(data.get("annotations_fq")))

    refs_raw = _dedupe_sorted(_to_str_list(data.get("refs_raw")))
    refs_fq = _dedupe_sorted(_to_str_list(data.get("refs_fq")))

    constructs_raw = _dedupe_sorted(_to_str_list(data.get("constructs_raw")))
    constructs_fq = _dedupe_sorted(_to_str_list(data.get("constructs_fq")))

    extends = _dedupe_sorted(_to_str_list(data.get("extends")))
    extends_fq = _dedupe_sorted(_to_str_list(data.get("extends_fq")))

    implements = _dedupe_sorted(_to_str_list(data.get("implements")))
    implements_fq = _dedupe_sorted(_to_str_list(data.get("implements_fq")))

    module_requires = _dedupe_sorted(_to_str_list(data.get("module_requires")))
    module_exports = _dedupe_sorted(_to_str_list(data.get("module_exports")))
    module_opens = _dedupe_sorted(_to_str_list(data.get("module_opens")))
    module_uses = _dedupe_sorted(_to_str_list(data.get("module_uses")))
    module_provides = _dedupe_sorted(_to_str_list(data.get("module_provides")))

    problems = _dedupe_sorted(_to_str_list(data.get("problems")))

    primary_type = data.get("primary_type")
    if not isinstance(primary_type, str) or not primary_type.strip():
        primary_type = None
    else:
        primary_type = primary_type.strip()

    primary_type_fq = data.get("primary_type_fq")
    if not isinstance(primary_type_fq, str) or not primary_type_fq.strip():
        primary_type_fq = None
    else:
        primary_type_fq = primary_type_fq.strip()

    method_calls = _parse_dict_list(data, "method_calls")
    method_decls = _parse_dict_list(data, "method_decls")
    class_supertypes = _parse_dict_list(data, "class_supertypes")
    producer_hints = _parse_dict_list(data, "producer_hints")
    receiver_binds = _parse_dict_list(data, "receiver_binds")
    local_types = _parse_dict_list(data, "local_types")
    local_method_decls = _parse_dict_list(data, "local_method_decls")
    constructor_decls = _parse_dict_list(data, "constructor_decls")
    lombok_types = _parse_dict_list(data, "lombok_types")
    string_consts = _parse_dict_list(data, "string_consts")
    jdk_type_methods = _parse_dict_list(data, "jdk_type_methods")
    annotation_facts = _parse_dict_list(data, "annotation_facts")
    local_class_supertypes = _parse_dict_list(data, "local_class_supertypes")
    type_interfaces = _parse_dict_list(data, "type_interfaces")
    solver_rejected_bindings = _parse_dict_list(data, "solver_rejected_bindings")
    local_declared_types_fq = _dedupe_sorted(_to_str_list(data.get("local_declared_types_fq")))

    return JavaParsedFile(
        path=Path(path),
        parse_status=status,
        error_snippet=err,
        package=pkg,
        classes=classes,
        functions=functions,
        globals=globals_,
        all_exports=exports,
        loc_code=loc_code,

        # Structured import declarations.
        imports=imports,
        imports_raw=imports_raw,
        imports_static=imports_static,
        imports_wildcard=imports_wildcard,

        # Declarations and members.
        classes_fq=classes_fq,
        local_declared_types_fq=local_declared_types_fq or None,
        methods=methods or None,
        constructors=constructors or None,
        fields=fields or None,
        enum_constants=enum_constants or None,
        record_components=record_components or None,

        # Resolution-derived reference evidence.
        refs_raw=refs_raw or None,
        refs_fq=refs_fq or None,
        constructs_raw=constructs_raw or None,
        constructs_fq=constructs_fq or None,
        extends=extends or None,
        extends_fq=extends_fq or None,
        implements=implements or None,
        implements_fq=implements_fq or None,

        # Annotation evidence.
        annotations=annotations,
        annotations_fq=annotations_fq or None,
        decl_annotations=decl_annotations,

        # Java module-system facts.
        is_module_info=_parse_bool(data, "is_module_info"),
        module_requires=module_requires or None,
        module_exports=module_exports or None,
        module_opens=module_opens or None,
        module_uses=module_uses or None,
        module_provides=module_provides or None,

        # Parse diagnostics and primary declaration metadata.
        primary_type=primary_type,
        primary_type_fq=primary_type_fq,
        problems=problems or None,

        # Function-level call-graph evidence.
        method_calls=method_calls,
        method_decls=method_decls,
        class_supertypes=class_supertypes,
        producer_hints=producer_hints,
        receiver_binds=receiver_binds,
        local_types=local_types,
        local_method_decls=local_method_decls,
        constructor_decls=constructor_decls,
        lombok_types=lombok_types,
        string_consts=string_consts,
        jdk_type_methods=jdk_type_methods,
        annotation_facts=annotation_facts,
        local_class_supertypes=local_class_supertypes,
        type_interfaces=type_interfaces,
        solver_rejected_bindings=solver_rejected_bindings,
    )

def _error_parsed_file(path: Path, message: str) -> JavaParsedFile:
    return JavaParsedFile(
        path=Path(path),
        parse_status="error",
        error_snippet=_error_snippet("JavaParserUnavailable", message),
        package=None,
        classes=[],
        functions=[],
        globals=[],
        all_exports=[],
        loc_code=_read_loc_code(path),
    )

# ---------------------------------------------------------------------------
# Public parser
# ---------------------------------------------------------------------------

def parse_java_file(
    path: Path, *, repo_root: Optional[Path] = None, java_bin: Optional[str] = None,
) -> JavaParsedFile:
    """
    JavaParser-backed single-file parse.

    Never raises. Returns parse_status="error" on failures, allowing engine.py
    to decide whether to fall back to regex in auto mode. `java_bin` is the
    configured JVM pin (`JavaAnalyzerCfg.java_bin`, PVIZ-177); None means
    unpinned.
    """
    try:
        file_path = Path(path)
        loc_code = _read_loc_code(file_path)
        data = _run_javaparser_cli(file_path, repo_root=repo_root, java_bin=java_bin)
        return _parsed_file_from_data(file_path, data, loc_code=loc_code)

    except JavaParserUnavailable as e:
        return _error_parsed_file(Path(path), str(e))

    except Exception as e:
        return _error_parsed_file(Path(path), f"{type(e).__name__}: {e}")


_LAST_BATCH_STATS: Optional[Dict[str, int]] = None


def last_batch_stats() -> Optional[Dict[str, int]]:
    """Chunk statistics of the latest parse_java_files batch (None when not batched)."""
    return dict(_LAST_BATCH_STATS) if _LAST_BATCH_STATS is not None else None


def parse_java_files(
    paths: Sequence[Path],
    *,
    repo_root: Optional[Path] = None,
    java_bin: Optional[str] = None,
) -> Dict[str, JavaParsedFile]:
    """
    JavaParser-backed batch parse.

    Preferred behavior:
      - invoke jar once with --file-list
      - parse JSONL or aggregate JSON
      - return parsed results for all files

    Fallback behavior:
      - if batch mode is disabled or unsupported, call per-file mode
      - this preserves compatibility with the current jar until batch support is added
    """
    global _LAST_BATCH_STATS
    files = [Path(p) for p in paths]
    out: Dict[str, JavaParsedFile] = {}
    reset_type_solver_report()
    _LAST_BATCH_STATS = None

    if not files:
        return out

    if not _batch_enabled() or len(files) == 1:
        for p in files:
            out[str(p)] = parse_java_file(p, repo_root=repo_root, java_bin=java_bin)
        return out

    try:
        effective_root = _effective_root(repo_root)
        rows, failed, stats = _run_batches_bounded(files, repo_root=effective_root, java_bin=java_bin)
        _LAST_BATCH_STATS = dict(stats, files_failed=len(failed))

        # Map original files by absolute string so we can preserve missing/error results.
        original_by_abs: Dict[str, Path] = {}
        for p in files:
            try:
                original_by_abs[str(p.resolve())] = p
            except Exception:
                original_by_abs[str(p)] = p

        seen_abs: set[str] = set()

        for row in rows:
            result_path = _path_from_batch_item(row, repo_root=effective_root)
            if not str(result_path):
                continue

            try:
                abs_key = str(result_path.resolve())
            except Exception:
                abs_key = str(result_path)

            seen_abs.add(abs_key)

            loc_code = _read_loc_code(result_path)
            pf = _parsed_file_from_data(result_path, row, loc_code=loc_code)
            out[str(result_path)] = pf

        # Fill missing files as errors so the caller has one result per input.
        for abs_key, original in original_by_abs.items():
            if abs_key not in seen_abs:
                out[str(original)] = _error_parsed_file(
                    original,
                    failed.get(abs_key) or "javaparser batch did not return a result for this file",
                )

        return out

    except JavaParserUnavailable as _exc:
        swallowed("analyzer/java/java_parse/javaparser_engine:parse_java_files", _exc)
        # Current deployed jar may not support --file-list yet.
        # Fall back to per-file JavaParser mode instead of breaking the build.
        for p in files:
            out[str(p)] = parse_java_file(p, repo_root=repo_root, java_bin=java_bin)
        return out

    except Exception as e:
        swallowed("analyzer/java/java_parse/javaparser_engine:parse_java_files", e)
        # Unexpected batch wrapper issue. Return per-file errors rather than raising.
        msg = f"{type(e).__name__}: {e}"
        for p in files:
            out[str(p)] = _error_parsed_file(p, msg)
        return out