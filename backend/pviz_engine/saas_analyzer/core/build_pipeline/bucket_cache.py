# SPDX-License-Identifier: AGPL-3.0-only
# core/build_pipeline/bucket_cache.py
"""Incremental analysis by language bucket (2026-12-02). Opt-in: set PVIZ_INCREMENTAL_CACHE to a directory.

A language bucket (ts, go, kotlin, java, rust, ruby) is a pure function of the engine, its configuration, the
bucket's own source files and the repository's other non-code files (manifests, lock files, tsconfig, .proto, ..).
When none of those changed since a cached run, the bucket's output directory is restored from the cache instead
of being recomputed; every stage after the buckets (Python, the cross-language join, framework facts, export)
always runs. The result is therefore the result of a full analysis, which tests/engine/test_in01 checks by the
corpus digest after edits.

    key(bucket) = sha256( engine version, bucket, configuration repr,
                          (path, sha256) of the bucket's files,
                          (path, sha256) of every discovered file that is not code of ANY bucket or of Python,
                          key of each bucket it reads (java reads kotlin's output) )

A bucket that reported an error is never stored. What a bucket changes besides its directory is stored with it
and restored on a hit: its return value, its language-coverage and error records, the executed-helper records
(analyzer/helper_resolution.py) and the Go parser's executed-helper path. Absolute paths of the run (the
artifacts directory, the store root, the scan root) are written as tokens and put back on restore. The PHP / C#
buckets (`_run_registered_buckets`) and Python are not cached.

2026-12-03 (review):
- the state of an entry is JSON, not a pickle: reading a cache directory never runs code. The cache directory is
  still trusted for the RESULTS it holds; use one only you write to (an entry's files are checked against the
  list its state records, so a partly written or altered entry is not used).
- the key is a digest of length-prefixed fields (a file name containing a tab or a newline could make two
  different sets of files hash alike), and it also covers the `PVIZ_*` settings of the process (helper paths,
  parser engines, limits) and the project files the bucket analyzers find on their own, outside the discovery
  manifest: every `package.json`, `tsconfig*.json`, `go.mod`, `go.work`, `Cargo.toml`, `pom.xml`, `*.gradle(.kts)`
  under the scan root (also in vendored and gitignored directories), and for Kotlin the Java sources it reads.
- an unknown engine version disables the cache instead of sharing entries under the name "unknown".
- an entry is written to a directory of its own and renamed into place; a concurrent run of the same key can no
  longer delete or mix another's files.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set

ENV = "PVIZ_INCREMENTAL_CACHE"
_TOKENS = ("\u0000PVIZ_ART\u0000", "\u0000PVIZ_STORE\u0000", "\u0000PVIZ_SCAN\u0000")
_TEXT_SUFFIXES = (".json", ".jsonl", ".txt", ".csv", ".log", ".ndjson")


def enabled() -> bool:
    return bool(os.environ.get(ENV))


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    if path.is_symlink():
        return "symlink"        # never read through a link (2026-12-03, review): its target may be outside the tree
    try:
        with path.open("rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
    except OSError as _exc:
        swallowed("core/build_pipeline/bucket_cache:_sha", _exc)
        return "unreadable"
    return h.hexdigest()


def _rel(scan_root: Path, p: Any) -> str:
    q = Path(str(p))
    try:
        return q.relative_to(scan_root).as_posix() if q.is_absolute() else q.as_posix()
    except ValueError:
        return q.as_posix()


def _engine_version() -> Optional[str]:
    try:
        from services.engine_identity import engine_version
        return engine_version()
    except Exception:
        return None


def _field(h: Any, *parts: Any) -> None:
    """Adds length-prefixed fields: no content of one field can read as the boundary of the next."""
    for p in parts:
        b = str(p).encode("utf-8", "surrogateescape")
        h.update(len(b).to_bytes(8, "big"))
        h.update(b)


_PROJECT_FILES = ("package.json", "go.mod", "go.work", "Cargo.toml", "pom.xml")
_PROJECT_SUFFIXES = (".gradle", ".gradle.kts")
_NEVER_WALKED = {".git", "node_modules", "__pycache__"}
_MAX_PROJECT_FILES = 20000


def _project_files(scan_root: Path) -> List[str]:
    """Project files the bucket analyzers look for themselves (workspace packages, module roots), wherever they
    are: discovery leaves vendored and gitignored directories out, the analyzers' own walks do not all do so."""
    out: List[str] = []
    for base, dirs, files in os.walk(scan_root):
        dirs[:] = sorted(d for d in dirs if d not in _NEVER_WALKED)
        for name in sorted(files):
            if name in _PROJECT_FILES or name.endswith(_PROJECT_SUFFIXES) or (
                    name.startswith("tsconfig") and name.endswith(".json")):
                out.append((Path(base) / name).relative_to(scan_root).as_posix())
                if len(out) >= _MAX_PROJECT_FILES:
                    return sorted(out)
    return sorted(out)


def _plain(value: Any) -> Any:
    """The value as JSON types; a tuple is marked so it comes back as one."""
    if isinstance(value, tuple):
        return {"__tuple__": [_plain(v) for v in value]}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        if not all(isinstance(k, str) for k in value):
            raise TypeError("a mapping with keys that are not strings")
        return {k: _plain(v) for k, v in value.items()}
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    raise TypeError(f"a value of type {type(value).__name__}")


def _unplain(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) == {"__tuple__"}:
            return tuple(_unplain(v) for v in value["__tuple__"])
        return {k: _unplain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_unplain(v) for v in value]
    return value


def _helper_to_plain(res: Any) -> Dict[str, Any]:
    return {"key": res.key, "path": None if res.path is None else str(res.path), "source": res.source,
            "reason": res.reason, "rejected": None if res.rejected is None else str(res.rejected),
            "skipped_stale": [str(p) for p in res.skipped_stale], "stale_reason": res.stale_reason}


def _helper_from_plain(d: Mapping[str, Any]) -> Any:
    from analyzer.helper_resolution import HelperResolution
    return HelperResolution(
        key=str(d["key"]), path=Path(d["path"]) if d.get("path") else None, source=str(d["source"]),
        reason=str(d["reason"]), rejected=Path(d["rejected"]) if d.get("rejected") else None,
        skipped_stale=tuple(Path(p) for p in d.get("skipped_stale") or ()), stale_reason=str(d.get("stale_reason") or ""))


class Cache:
    """One run's view of the cache (None-safe: every method is a no-op when the cache is disabled)."""

    def __init__(self, *, scan_root: Path, store_root: Path, artifacts_dir: Path, manifest_rels: Iterable[str],
                 bucket_files: Mapping[str, Sequence[Any]], python_files: Sequence[Any] = (),
                 cfg_like: Any = None) -> None:
        self.root = Path(os.environ[ENV]) if enabled() else None
        self.scan_root, self.store_root, self.artifacts_dir = Path(scan_root), Path(store_root), Path(artifacts_dir)
        self.hits: List[str] = []
        self.misses: List[str] = []
        self.keys: Dict[str, str] = {}
        version = _engine_version() if self.root is not None else None
        if version is None:
            self.root = None        # disabled, or the engine version is not known: nothing is shared
            return
        own: Dict[str, Set[str]] = {b: {_rel(self.scan_root, p) for p in fs or ()} for b, fs in bucket_files.items()}
        code: Set[str] = set().union(*own.values()) if own else set()
        code |= {_rel(self.scan_root, p) for p in python_files or ()}
        shared = sorted((set(manifest_rels) | set(_project_files(self.scan_root))) - code)
        self._hash: Dict[str, str] = {}
        base = hashlib.sha256()
        _field(base, "engine", version)
        _field(base, "config", repr(sorted((k, repr(v)) for k, v in vars(cfg_like).items())
                                    if hasattr(cfg_like, "__dict__") else repr(cfg_like)))
        # every PVIZ_* setting of the process except the cache's own location: helper paths, parser engines, limits
        for name in sorted(n for n in os.environ if n.startswith("PVIZ_") and n not in (ENV, "PVIZ_WORK_DIR")):
            _field(base, "env", name, os.environ[name])
        for rel in shared:
            _field(base, "shared", rel, self._h(rel))
        self._shared = base.hexdigest()
        self._own = own
        # the Kotlin analyzer also reads the repository's Java sources (analyzer/kotlin/kotlin_semantic.py)
        self._also: Dict[str, List[str]] = {"kotlin": sorted(
            (Path(b) / n).relative_to(self.scan_root).as_posix()
            for b, ds, ns in os.walk(self.scan_root) if not (set(Path(b).parts) & _NEVER_WALKED)
            for n in ns if n.endswith(".java"))[:_MAX_PROJECT_FILES]} if own.get("kotlin") else {}

    def _h(self, rel: str) -> str:
        if rel not in self._hash:
            self._hash[rel] = _sha(self.scan_root / rel)
        return self._hash[rel]

    def key(self, bucket: str, reads: Sequence[str] = ()) -> str:
        h = hashlib.sha256()
        _field(h, "bucket", bucket, self._shared)
        for rel in sorted(self._own.get(bucket, ())):
            _field(h, "own", rel, self._h(rel))
        for rel in self._also.get(bucket, ()):
            _field(h, "also", rel, self._h(rel))
        for other in reads:
            _field(h, "reads", other, self.key(other))
        return h.hexdigest()

    # -- path tokens ---------------------------------------------------------------------------------------
    def _pairs(self) -> List[tuple]:
        return [(str(self.artifacts_dir), _TOKENS[0]), (str(self.store_root), _TOKENS[1]), (str(self.scan_root), _TOKENS[2])]

    def _copy(self, src: Path, dst: Path, *, tokenize: bool) -> None:
        if dst.exists():
            shutil.rmtree(dst)
        dst.mkdir(parents=True, exist_ok=True)
        pairs = self._pairs()
        for p in sorted(src.rglob("*")):
            rel = p.relative_to(src)
            t = dst / rel
            if p.is_dir():
                t.mkdir(parents=True, exist_ok=True)
                continue
            t.parent.mkdir(parents=True, exist_ok=True)
            if p.suffix.lower() in _TEXT_SUFFIXES:
                text = p.read_text(encoding="utf-8", errors="surrogateescape")
                for real, tok in (pairs if tokenize else [(b, a) for a, b in pairs]):
                    text = text.replace(real, tok)
                t.write_text(text, encoding="utf-8", errors="surrogateescape")
            else:
                shutil.copy2(p, t)

    # -- run ----------------------------------------------------------------------------------------------
    def run(self, bucket: str, out_dir: Path, fn: Callable[[], Any], *, language_key: str,
            language_coverage: Dict[str, Any], bucket_errors: Dict[str, Any], reads: Sequence[str] = ()) -> Any:
        """Run (or reuse) one language bucket; its duration is the trace event STAGE:bucket_<name>_done (diagnostics/logging.py)."""
        from diagnostics.logging import stage

        with stage(f"bucket_{bucket}", language=language_key):
            return self._run(bucket, out_dir, fn, language_key=language_key, language_coverage=language_coverage,
                             bucket_errors=bucket_errors, reads=reads)

    def _run(self, bucket: str, out_dir: Path, fn: Callable[[], Any], *, language_key: str,
             language_coverage: Dict[str, Any], bucket_errors: Dict[str, Any], reads: Sequence[str] = ()) -> Any:
        if self.root is None or not self._own.get(bucket):
            return fn()
        from analyzer import helper_resolution as hr

        k = self.key(bucket, reads)
        self.keys[bucket] = k
        entry = self.root / bucket / k
        state_path = entry / "state.json"
        if state_path.is_file():
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
                # everything is read and checked before anything of this run is changed
                listed = {str(r): str(d) for r, d in (state.get("files") or {}).items()}
                present = {p.relative_to(entry / "out").as_posix(): _sha(p)
                           for p in sorted((entry / "out").rglob("*")) if p.is_file()}
                if listed != present:
                    raise ValueError("the entry's files are not the ones its state lists")
                result = _unplain(state["result"])
                coverage = _unplain(state.get("coverage"))
                executed = {(str(e["language"]), str(e["key"])): _helper_from_plain(e["resolution"])
                            for e in state.get("executed") or ()}
                self._copy(entry / "out", Path(out_dir), tokenize=False)
                if coverage is not None:
                    language_coverage[language_key] = coverage
                with hr._EXECUTED_LOCK:
                    hr._EXECUTED.update(executed)
                if state.get("go_helper") is not None:
                    _go_parser_set(str(state["go_helper"]))
                self.hits.append(bucket)
                return result
            except Exception as e:
                # an unreadable or incomplete entry: run the bucket (same result, so a trace event and not a degradation)
                from diagnostics.logging import log_event
                log_event("BUCKETS:cache_entry_unusable", bucket=bucket, error=f"{type(e).__name__}: {str(e)[:160]}")
        with hr._EXECUTED_LOCK:
            before = dict(hr._EXECUTED)
        go_before = _go_parser_get()
        result = fn()
        self.misses.append(bucket)
        if language_key in bucket_errors:
            return result
        with hr._EXECUTED_LOCK:
            added = {k2: v for k2, v in hr._EXECUTED.items() if before.get(k2) is not v}
        go_after = _go_parser_get()
        tmp = entry.with_name(f"{entry.name}.{uuid.uuid4().hex}.tmp")      # this process's own
        try:
            self._copy(Path(out_dir), tmp / "out", tokenize=True)
            state = {
                "result": _plain(result), "coverage": _plain(language_coverage.get(language_key)),
                "executed": [{"language": lang, "key": key, "resolution": _helper_to_plain(res)}
                             for (lang, key), res in sorted(added.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1])))],
                "go_helper": go_after if go_after != go_before else None,
                "files": {p.relative_to(tmp / "out").as_posix(): _sha(p)
                          for p in sorted((tmp / "out").rglob("*")) if p.is_file()},
            }
            (tmp / "state.json").write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
            if not entry.exists():
                tmp.rename(entry)       # another run stored the same key first: its entry stands
        except Exception as _exc:
            swallowed("core/build_pipeline/bucket_cache:_run", _exc)
            pass   # the cache is an optimization; a failed store never fails the run
        finally:
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)
        return result

    def summary(self) -> Dict[str, Any]:
        return {"enabled": self.root is not None, "reused": sorted(self.hits), "computed": sorted(self.misses)}


def _go_parser_get() -> Optional[str]:
    import sys as _sys
    m = _sys.modules.get("analyzer.go.go_parse_dispatch")
    p = getattr(m, "_singleton", None) if m is not None else None
    return getattr(p, "last_executed_helper", None) if p is not None else None


def _go_parser_set(value: str) -> None:
    try:
        from analyzer.go import go_parse_dispatch as m
        p = getattr(m, "_singleton", None)
        if p is None and hasattr(m, "get_parser"):
            p = m.get_parser()
        if p is not None:
            p.last_executed_helper = value
    except Exception:
        pass
