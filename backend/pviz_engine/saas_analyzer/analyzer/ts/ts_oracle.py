# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ts/ts_oracle.py
"""Accuracy overhaul (2026-12-11, owner decision): the TypeScript type-checker oracle.

Our own pinned TypeScript compiler (tools/ts_oracle/oracle.js, run by the Node.js the image ships under
/opt/pviz-ref/ts-oracle) type-checks the repository's TS/JS sources -- nothing of the repository is run -- and says, per
call expression, which declaration the call binds to. The engine asks it only about the calls its own rules left
UNRESOLVED or AMBIGUOUS, and never changes a decided row:

  * the declaration is a function / method of the repository the engine also knows (`<file>#<path>`) -> an edge,
    RESOLVED_INTERNAL `ts_js_type_checker_call` (confidence 0.75: the checker's answer, not the engine's own proof);
  * it is TypeScript's own lib (`lib.*.d.ts`) or a package's declaration -> EXTERNAL `ts_js_type_checker_external_call`;
  * anything else (no answer, a repository declaration the engine has no symbol for, an interface member) -> unchanged.

Off unless PVIZ_TS_ORACLE=1 (the lab and the deploy's worker set it; owner decision 2026-12-11).
PVIZ_TS_ORACLE_MEM (MB, default 1536) and PVIZ_TS_ORACLE_TIMEOUT (s, default 600) bound the Node process. The Node heap is
also capped by what is left of the CONTAINER's memory limit (the engine's own memory is already in it): with less than
_MIN_HEAP_MB left the oracle is skipped, so a large repository costs the oracle's answers, never the analysis (a container
out-of-memory kill would take the whole result). A failure, timeout or skip leaves every row as the engine decided it and is
reported in the artifact's meta.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from analyzer_store.call_graph_types import CallStatus

ORACLE_HOME = Path(os.environ.get("PVIZ_TS_ORACLE_HOME", "/opt/pviz-ref/ts-oracle"))
ORACLE_JS = Path(__file__).resolve().parents[3] / "tools" / "ts_oracle" / "oracle.js"  # pviz_engine/tools/ts_oracle
_TS_EXTS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
# declarations of an interface / type literal member are no implementation: the engine's own dispatch rules decide those
_REPO_CALLABLE_KINDS = {"FunctionDeclaration", "MethodDeclaration", "FunctionExpression", "ArrowFunction",
                        "Constructor", "GetAccessor", "SetAccessor"}


def enabled() -> bool:
    return os.environ.get("PVIZ_TS_ORACLE") == "1" and (ORACLE_HOME / "node" / "bin" / "node").is_file() and ORACLE_JS.is_file()


_MIN_HEAP_MB = 384      # below this a TypeScript program of any size is not worth starting
_RESERVE_MB = 320       # Node's memory outside the V8 heap (buffers, code, the TypeScript library), plus the engine's growth


def _container_limit_mb() -> Optional[int]:
    """The memory limit this process runs under: the launcher's value, else the cgroup's (v2, then v1); None if unlimited/unknown."""
    given = os.environ.get("PVIZ_ANALYZER_MEM_LIMIT_MB", "").strip()
    if given.isdigit():
        return int(given)
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            raw = Path(path).read_text().strip()
        except OSError:  # trace: ignore a cgroup file this runtime does not have: the next source is tried, none = unlimited
            continue
        if raw.isdigit() and int(raw) < 1 << 50:
            return int(raw) // (1 << 20)
    return None


def _own_rss_mb() -> int:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError):  # trace: ignore no /proc: unknown engine memory counts as 0, the reserve still applies
        pass
    return 0


def heap_budget_mb(configured: int) -> Tuple[int, Dict[str, Any]]:
    """(Node heap in MB, memory facts): `configured`, lowered to what the container has left; 0 when too little is left."""
    limit = _container_limit_mb()
    facts: Dict[str, Any] = {"container_limit_mb": limit, "engine_rss_mb": _own_rss_mb()}
    if limit is None:
        return configured, facts
    left = limit - facts["engine_rss_mb"] - _RESERVE_MB
    budget = min(configured, left)
    return (budget if budget >= _MIN_HEAP_MB else 0), facts


def run_oracle(repo_root: Path, files: Iterable[str]) -> Tuple[Optional[List[List[Any]]], Dict[str, Any]]:
    """(call rows or None, meta) for the repository's TS/JS `files` (repository-relative)."""
    rels = sorted({f for f in files if str(f).endswith(_TS_EXTS) and not str(f).endswith(".d.ts")})
    meta: Dict[str, Any] = {"enabled": True, "files": len(rels)}
    if not rels:
        meta["status"] = "no_files"
        return [], meta
    mem, memory_facts = heap_budget_mb(int(os.environ.get("PVIZ_TS_ORACLE_MEM", "1536")))
    meta.update(memory_facts)
    if mem <= 0:
        meta["status"] = "skipped_low_memory"
        return None, meta
    meta["heap_mb"] = mem
    tmo = int(os.environ.get("PVIZ_TS_ORACLE_TIMEOUT", "600"))
    with tempfile.TemporaryDirectory(prefix="pviz-ts-oracle-") as tmp:
        inp, outp = Path(tmp) / "in.json", Path(tmp) / "out.json"
        inp.write_text(json.dumps({"root": str(repo_root), "files": rels}), encoding="utf-8")
        t0 = time.time()
        try:
            proc = subprocess.run(
                [str(ORACLE_HOME / "node" / "bin" / "node"), f"--max-old-space-size={mem}", str(ORACLE_JS), str(inp), str(outp)],
                capture_output=True, timeout=tmo,
                env={"PATH": "/usr/bin:/bin", "PVIZ_TS_LIB": str(ORACLE_HOME / "typescript" / "lib" / "typescript.js")},
            )
        except subprocess.TimeoutExpired:  # trace: ignore reported in the artifact meta (status timeout); rows stay as decided
            meta.update(status="timeout", seconds=tmo)
            return None, meta
        meta["seconds"] = round(time.time() - t0, 1)
        if proc.returncode != 0 or not outp.is_file():
            meta.update(status="failed", returncode=proc.returncode, stderr=proc.stderr.decode("utf-8", "replace")[-400:])
            return None, meta
        data = json.loads(outp.read_text(encoding="utf-8"))
    meta.update(status="ok", typescript=data.get("typescript"), answers=len(data.get("calls") or []))
    return list(data.get("calls") or []), meta


def apply_oracle(calls: Sequence[Any], *, repo_root: Path, files: Iterable[str],
                 decls_by_file: Mapping[str, Sequence[Mapping[str, Any]]]) -> Dict[str, Any]:
    """Re-decide the open rows of `calls` (ResolvedCall objects, changed in place) with the oracle's answers."""
    if not enabled():
        return {"enabled": False}
    answers, meta = run_oracle(Path(repo_root), files)
    if not answers:
        return meta
    known = {f"{fid}#{d.get('path')}" for fid, ds in decls_by_file.items() for d in ds or () if isinstance(d, Mapping) and d.get("path")}
    by_site: Dict[Tuple[str, int, str], List[List[Any]]] = {}
    for a in answers:
        by_site.setdefault((str(a[0]), int(a[1]), str(a[3])), []).append(a)
    resolved = external = 0
    for c in calls:
        if c.status not in (CallStatus.UNRESOLVED.value, CallStatus.AMBIGUOUS.value) or not isinstance(c.line, int):
            continue
        name = str(c.callee_name or "").rsplit(".", 1)[-1]
        hits = by_site.get((str(c.caller_file), c.line, name)) or []
        if len(hits) != 1:
            continue  # none, or two same-named calls on the line: not told apart
        _f, _l, _c, _n, kind, origin, dfile, qual, _dl = hits[0]
        if origin in ("lib", "package"):
            c.status, c.confidence, c.reason = CallStatus.EXTERNAL.value, 0.75, "ts_js_type_checker_external_call"
            c.possible_callee_symbols = None
            external += 1
        elif origin == "repo" and kind in _REPO_CALLABLE_KINDS and f"{dfile}#{qual}" in known:
            c.status, c.confidence, c.reason = CallStatus.RESOLVED_INTERNAL.value, 0.75, "ts_js_type_checker_call"
            c.callee_file, c.callee_symbol = dfile, f"{dfile}#{qual}"
            c.possible_callee_symbols = None
            resolved += 1
    meta.update(resolved=resolved, external=external)
    return meta
