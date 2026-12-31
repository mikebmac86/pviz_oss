# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/treesitter_structural/clang_refine.py
"""The clang pass of the C / C++ bucket (2026-12-03): binds the calls of the syntax-mode facts (extract.py) to the
declarations clang's front end names, without building, configuring or executing anything of the repository.

    refine(facts, scan_root, sources, macros)     changes `facts` in place, returns the pass's report

What it does
  1. include directories are inferred from the repository's own layout (`infer_include_dirs`): an `#include "a/b.h"`
     that is not next to the including file votes for every directory D with D/a/b.h on disk;
  2. the toolchain's header directories are found on this machine (`system_include_dirs`); without them the pass
     does not run (every libc call would be unbound) and the facts stay as the syntax analysis left them;
  3. every source file (.c / .cc / .cpp / .cxx) is one translation unit, parsed by child processes
     (clang_worker.py) under a time budget, a per-unit watchdog and an address-space limit. A unit that crashes,
     hangs or runs out of budget is reported and its files keep their syntax-mode rows;
  4. clang's answer for a call site (file, line, callee name) is applied to the syntax row of that site:
       bound to a function the facts declare      -> `target` (the model reports `cpp_semantic_target`)
       bound to a declaration outside the scan root -> `external`
       a call through a value                     -> hint `dynamic`
       unbound, bound to a repository declaration the facts do not hold (an ignored vendored file), or answered
       differently by two units / two calls on one line -> the syntax row is left as it was
     A row that is a use of a repository macro is replaced by the calls its expansion makes, and calls the syntax
     analysis has no row for (a constructor in a declaration, an overloaded operator, an implicit conversion) are
     added when clang binds them to a function the facts declare.

GoogleTest (2026-12-03): a repository that includes <gtest/gtest.h> without holding it (a submodule or a package
the checkout does not carry) is parsed against stand-in declarations (clang_stubs/gtest/gtest.h) that give TEST /
TEST_F / TEST_P and the assertion macros their shape; the report says so (`clang_stub_headers`). They are searched
last, so a real GoogleTest in the repository or on the machine is the one used.

A repository function is identified by where it is (file and line inside the fact's line range, same name), never
by spelling its id, so the ids stay the syntax analysis's own.

Environment: PVIZ_CLANG=0 turns the pass off; PVIZ_CLANG_BUDGET_S (240), PVIZ_CLANG_JOBS (2), PVIZ_CLANG_UNIT_S (30),
PVIZ_CLANG_MEMORY_MB (1536, address space per worker).
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import glob
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

UNIT_LANGUAGE = {".c": "c", ".cc": "c++", ".cpp": "c++", ".cxx": "c++"}
HEADER_EXT = (".h", ".hpp", ".hh", ".hxx", ".inc", ".ipp", ".tpp", ".def")
MAX_INCLUDE_DIRS = 48
MAX_INDEXED_HEADERS = 100_000
_SKIP_DIRS = {".git", ".hg", ".svn", "node_modules"}
_INCLUDE = re.compile(rb'(?m)^[ \t]*#[ \t]*include[ \t]*[<"]([^>"\r\n]{1,300})[>"]')
_WORKER = Path(__file__).with_name("clang_worker.py")
_STUBS = Path(__file__).with_name("clang_stubs")
_STUBBED = ("gtest/gtest.h",)
_GRACE_S = 15       # on top of twice the unit's own limit, before a silent worker is stopped


def _int_env(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.environ.get(name, "").strip() or default)))
    except ValueError as _exc:
        swallowed("analyzer/treesitter_structural/clang_refine:_int_env", _exc)
        return default


def system_include_dirs() -> List[str]:
    """The header directories of the toolchain installed on this machine, in search order (C++ library, compiler
    builtins, libc), found by looking at the usual places: no compiler is run. Empty when libc's or the builtin
    headers are missing."""
    builtin = sorted(d for d in glob.glob("/usr/lib/gcc/*/*/include") if os.path.isfile(os.path.join(d, "stddef.h")))
    if not builtin or not os.path.isfile("/usr/include/stdio.h"):
        return []
    version = Path(builtin[-1]).parent.name
    triplet = Path(builtin[-1]).parent.parent.name
    dirs = [f"/usr/include/c++/{version}", f"/usr/include/{triplet}/c++/{version}", f"/usr/include/c++/{version}/backward",
            builtin[-1], "/usr/local/include", f"/usr/include/{triplet}", "/usr/include"]
    return [d for d in dirs if os.path.isdir(d)]


def _normpath(p: str) -> Optional[str]:
    parts: List[str] = []
    for seg in p.replace("\\", "/").split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if not parts:
                return None
            parts.pop()
            continue
        parts.append(seg)
    return "/".join(parts)


def _header_index(root: Path) -> Dict[str, List[str]]:
    """basename -> the repository-relative paths of the header files on disk (also in directories the analysis
    ignores: a vendored library's headers are what the sources include). Symbolic links are not followed."""
    index: Dict[str, List[str]] = {}
    n = 0
    base = str(root)
    for cur, dirs, files in os.walk(base, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not os.path.islink(os.path.join(cur, d)))
        rel_dir = os.path.relpath(cur, base).replace(os.sep, "/")
        rel_dir = "" if rel_dir == "." else rel_dir
        for f in sorted(files):
            if not f.endswith(HEADER_EXT):
                continue
            index.setdefault(f, []).append(f"{rel_dir}/{f}" if rel_dir else f)
            n += 1
            if n >= MAX_INDEXED_HEADERS:
                return index
    return index


def infer_include_dirs(root: Path, sources: Mapping[str, Path]) -> List[str]:
    """Repository-relative include directories ("" is the root), most used first. An include that resolves next to
    the including file needs none. One with a single possible directory votes for it; one with several takes a
    directory already chosen, else the candidate with the most votes (then the shortest, then by name)."""
    index = _header_index(root)
    known = {p for ps in index.values() for p in ps}
    votes: Dict[str, int] = {}
    open_choices: List[List[str]] = []
    for rel in sorted(sources):
        try:
            if sources[rel].stat().st_size > 2_000_000:
                continue
            data = sources[rel].read_bytes()
        except OSError as _exc:
            swallowed("analyzer/treesitter_structural/clang_refine:infer_include_dirs", _exc)
            continue
        here = rel.rsplit("/", 1)[0] if "/" in rel else ""
        for raw in set(_INCLUDE.findall(data)):
            inc = raw.decode("utf-8", "replace").strip()
            if not inc or inc.startswith("/") or ":" in inc:
                continue
            local = _normpath(f"{here}/{inc}" if here else inc)
            if local is not None and local in known:
                continue
            norm = _normpath(inc)
            if norm is None:
                continue
            cands = sorted({p[:-len(norm)].rstrip("/") for p in index.get(norm.rsplit("/", 1)[-1], ())
                            if p == norm or p.endswith("/" + norm)})
            if len(cands) == 1:
                votes[cands[0]] = votes.get(cands[0], 0) + 1
            elif cands:
                open_choices.append(cands)
    chosen = dict(votes)
    for cands in sorted(open_choices):
        if any(c in chosen for c in cands):
            continue
        best = sorted(cands, key=lambda c: (-votes.get(c, 0), c.count("/"), len(c), c))[0]
        chosen[best] = chosen.get(best, 0) + 1
    return sorted(chosen, key=lambda d: (-chosen[d], d))[:MAX_INCLUDE_DIRS]


def stub_headers_needed(root: Path, sources: Mapping[str, Path], system_dirs: Sequence[str]) -> List[str]:
    """The stand-in headers (see module docstring) some source includes and neither the repository nor the machine
    holds."""
    wanted: Set[str] = set()
    for rel in sorted(sources):
        try:
            if sources[rel].stat().st_size > 2_000_000:
                continue
            found = {m.decode("utf-8", "replace").strip() for m in _INCLUDE.findall(sources[rel].read_bytes())}
        except OSError as _exc:
            swallowed("analyzer/treesitter_structural/clang_refine:stub_headers_needed", _exc)
            continue
        wanted |= found & set(_STUBBED)
    if not wanted:
        return []
    index = _header_index(root)
    out = []
    for h in sorted(wanted):
        in_repo = any(p == h or p.endswith("/" + h) for p in index.get(h.rsplit("/", 1)[-1], ()))
        on_machine = any(os.path.isfile(os.path.join(d, h)) for d in system_dirs)
        if not in_repo and not on_machine and (_STUBS / h).is_file():
            out.append(h)
    return out


def units_of(sources: Iterable[str]) -> List[Dict[str, str]]:
    return [{"file": rel, "language": UNIT_LANGUAGE[os.path.splitext(rel)[1]]} for rel in sorted(sources)
            if os.path.splitext(rel)[1] in UNIT_LANGUAGE]


def _child_env() -> Dict[str, str]:
    # nothing of the service's environment reaches the process that reads repository text
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
    for k in ("LD_LIBRARY_PATH", "PYTHONPATH", "PYTHONHOME", "SYSTEMROOT"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def run_units(root: Path, units: Sequence[Mapping[str, str]], include_dirs: Sequence[str], system_dirs: Sequence[str],
              *, budget_s: float, jobs: int, unit_s: int, memory_mb: int,
              worker: Optional[Sequence[str]] = None) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    """Runs the units in `jobs` child processes. Returns (unit file -> the worker's line, unit file -> why it has
    none: "crashed", "timeout", "budget"). A child that dies or goes silent loses the unit it was on; the units
    after it are given to a new child."""
    command = list(worker) if worker else [sys.executable, "-I", str(_WORKER)]
    deadline = time.time() + budget_s
    done: Dict[str, Dict[str, Any]] = {}
    failed: Dict[str, str] = {}
    lock = threading.Lock()

    def slot(queue: List[Mapping[str, str]], tmp: str, n: int) -> None:
        launches = 0
        while queue:
            if time.time() >= deadline or launches > 8:
                with lock:
                    for u in queue:
                        failed[u["file"]] = "budget" if time.time() >= deadline else "crashed"
                return
            launches += 1
            req = os.path.join(tmp, f"request-{n}-{launches}.json")
            with open(req, "w", encoding="utf-8") as fh:
                json.dump({"root": str(root), "units": list(queue), "include_dirs": list(include_dirs),
                           "system_dirs": list(system_dirs), "unit_seconds": unit_s, "memory_mb": memory_mb}, fh)
            try:
                proc = subprocess.Popen(command + [req], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        stdin=subprocess.DEVNULL, cwd=tmp, env=_child_env())
            except OSError as _exc:
                swallowed("analyzer/treesitter_structural/clang_refine:slot", _exc)
                with lock:
                    for u in queue:
                        failed[u["file"]] = "crashed"
                return
            state = {"why": "crashed"}

            def kill(why: str) -> None:
                state["why"] = why
                try:
                    proc.kill()
                except OSError as _exc:
                    swallowed("analyzer/treesitter_structural/clang_refine:kill", _exc)
                    pass

            def arm() -> threading.Timer:
                left = deadline - time.time()
                silent = unit_s * 2 + _GRACE_S
                t = threading.Timer(max(0.1, min(left, silent)), kill, args=("budget" if left <= silent else "timeout",))
                t.daemon = True
                t.start()
                return t

            timer = arm()
            try:
                for raw in proc.stdout:          # type: ignore[union-attr]
                    timer.cancel()
                    try:
                        line = json.loads(raw)
                        name = line["file"]
                    except Exception as _exc:
                        swallowed("analyzer/treesitter_structural/clang_refine:slot", _exc)
                        timer = arm()
                        continue
                    if queue and queue[0]["file"] == name:
                        queue.pop(0)
                        with lock:
                            if "error" in line:
                                failed[name] = "crashed"
                            else:
                                done[name] = line
                    timer = arm()
            finally:
                timer.cancel()
                try:
                    proc.stdout.close()          # type: ignore[union-attr]
                except Exception:
                    pass
                try:
                    proc.wait(timeout=10)
                except Exception as _exc:
                    swallowed("analyzer/treesitter_structural/clang_refine:slot", _exc)
                    kill(state["why"])
            if queue and (proc.returncode != 0 or state["why"] != "crashed"):
                # the unit the child was on when it died or was stopped
                with lock:
                    failed[queue.pop(0)["file"]] = state["why"]
            elif queue:
                # exited cleanly without answering: not expected; do not loop on it
                with lock:
                    for u in queue:
                        failed[u["file"]] = "crashed"
                return

    jobs = max(1, min(jobs, len(units) or 1))
    with tempfile.TemporaryDirectory(prefix="pviz-clang-") as tmp:
        threads = [threading.Thread(target=slot, args=([dict(u) for u in units[i::jobs]], tmp, i), daemon=True)
                   for i in range(jobs)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    return done, failed


class _Functions:
    """The functions and methods the facts declare, found by place."""

    def __init__(self, files: Mapping[str, Any]) -> None:
        self.by_file: Dict[str, List[Tuple[int, int, str, str]]] = {}
        for rel, f in files.items():
            rows = [(int(m.get("line") or 0), int(m.get("end_line") or m.get("line") or 0), str(m.get("name")), str(m["id"]))
                    for m in (f.get("methods") or ()) if isinstance(m, Mapping) and m.get("id")]
            if rows:
                self.by_file[rel] = sorted(rows)

    def at(self, rel: Optional[str], line: Optional[int], name: Optional[str] = None) -> Optional[str]:
        """The innermost declared function whose lines hold `line` (and, with `name`, that has this name)."""
        if rel is None or line is None:
            return None
        best: Optional[Tuple[int, str]] = None
        for a, b, n, mid in self.by_file.get(rel, ()):
            if a > line:
                break
            if b >= line and (name is None or n == name) and (best is None or b - a < best[0]):
                best = (b - a, mid)
        return best[1] if best else None


def apply(facts: Dict[str, Any], results: Mapping[str, Mapping[str, Any]], macros: Set[str]) -> Dict[str, int]:
    """Applies the workers' answers to the facts' call rows (module docstring, step 4)."""
    files = facts.get("files") or {}
    fn = _Functions(files)
    # a prototype's place -> where units define it
    defs: Dict[Tuple[str, int, str], Set[Tuple[str, int]]] = {}
    for unit in sorted(results):
        for d in results[unit].get("defs") or ():
            defs.setdefault((d[0], int(d[1]), d[4]), set()).add((d[2], int(d[3])))

    def outcome(row: Sequence[Any]) -> Optional[Tuple[str, str]]:
        _f, _line, name, kind, qualified, decl_file, decl_line, def_file, def_line = row[:9]
        if kind == "system":
            return ("external", qualified or name)
        if kind == "indirect":
            return ("dynamic", "")
        if kind != "repo":
            return None
        mid = fn.at(def_file, def_line, name)
        if mid is None and decl_file is not None:
            places = defs.get((decl_file, int(decl_line), name)) or set()
            ids = {fn.at(pf, pl, name) for pf, pl in places}
            ids.discard(None)
            if len(ids) == 1:
                mid = next(iter(ids))
            elif not ids:
                mid = fn.at(decl_file, decl_line, name)
        return ("target", mid) if mid else None

    # (file, line) -> callee name -> the distinct (column, answer); answer None = some unit could not say
    sites: Dict[str, Dict[int, Dict[str, Set[Tuple[int, Optional[Tuple[str, str]]]]]]] = {}
    for unit in sorted(results):
        for row in results[unit].get("calls") or ():
            if len(row) != 10:
                continue
            sites.setdefault(row[0], {}).setdefault(int(row[1]), {}).setdefault(str(row[2]), set()).add(
                (int(row[9] or 0), outcome(row)))

    stats = {"sites_bound": 0, "sites_external": 0, "sites_dynamic": 0, "sites_conflicting": 0, "sites_unanswered": 0,
             "macro_rows_expanded": 0, "calls_added": 0, "files_covered": 0}
    for rel in sorted(files):
        f = files[rel]
        by_line = sites.get(rel)
        calls = f.get("calls") if isinstance(f, Mapping) else None
        if not by_line or calls is None:
            continue
        stats["files_covered"] += 1
        kept: List[Dict[str, Any]] = []
        seen_names: Dict[int, Set[str]] = {}
        added: Set[Tuple[int, str, str, str]] = set()
        expansions: List[Dict[str, Any]] = []
        for row in calls:
            seen_names.setdefault(int(row.get("line") or 0), set()).add(str(row.get("name")))
        for row in calls:
            line, name = int(row.get("line") or 0), str(row.get("name"))
            answers = by_line.get(line, {}).get(name)
            if answers is None:
                others = {c: v for c, v in (by_line.get(line) or {}).items() if c not in seen_names[line]}
                if name in macros and others:
                    # a use of a repository macro: the calls are the ones its expansion makes
                    stats["macro_rows_expanded"] += 1
                    for callee in sorted(others):
                        said = {a for _c, a in others[callee] if a is not None}
                        if len(said) == 1 and next(iter(said))[0] == "target":
                            key = (line, callee, str(row.get("caller")), next(iter(said))[1])
                            if key not in added:
                                added.add(key)
                                expansions.append({"caller": row.get("caller"), "name": callee, "line": line,
                                                   "receiver": None, "receiver_kind": "function",
                                                   "receiver_type": None, "candidates": [], "target": key[3]})
                    continue
                stats["sites_unanswered"] += 1
                kept.append(row)
                continue
            # two calls of one name on a line (`other::Scale(a) + Scale(b)`): the one written at the row's column
            col = int(row.get("col") or 0)
            here = {a for c, a in answers if c == col} if col else set()
            said = {a for a in here if a is not None} if here else {a for _c, a in answers if a is not None}
            if len(said) != 1:
                stats["sites_conflicting" if said else "sites_unanswered"] += 1
                kept.append(row)
                continue
            what, value = next(iter(said))
            row.pop("target", None)
            row.pop("external", None)
            row.pop("hint", None)
            row["candidates"] = []
            if what == "target":
                row["target"] = value
                stats["sites_bound"] += 1
            elif what == "external":
                row["external"] = value
                stats["sites_external"] += 1
            else:
                row["hint"] = "dynamic"
                row["dynamic_kind"] = "value"  # clang: a call through a function pointer of unreported origin
                row["receiver_type"] = None
                if row.get("receiver_kind") not in ("variable", "expression"):
                    row["receiver_kind"] = "variable"
                stats["sites_dynamic"] += 1
            kept.append(row)
        # calls the syntax has no row for, bound to a declared function, inside a declared function
        for line in sorted(by_line):
            for callee in sorted(by_line[line]):
                if callee in seen_names.get(line, ()):
                    continue
                if any(n in macros for n in seen_names.get(line, ())):
                    continue                    # handled as that macro's expansion
                said = {a for _c, a in by_line[line][callee] if a is not None}
                if len(said) != 1 or next(iter(said))[0] != "target":
                    continue
                caller = fn.at(rel, line)
                target = next(iter(said))[1]
                if caller is None:
                    continue
                expansions.append({"caller": caller, "name": callee, "line": line, "receiver": None,
                                   "receiver_kind": "function", "receiver_type": None, "candidates": [],
                                   "target": target})
                stats["calls_added"] += 1
        kept.extend(expansions)
        kept.sort(key=lambda r: (int(r.get("line") or 0), str(r.get("name")), str(r.get("caller"))))
        f["calls"] = kept
    return stats


def availability() -> Optional[str]:
    """None when the pass can run here, else why not."""
    if os.environ.get("PVIZ_CLANG", "").strip() == "0":
        return "off (PVIZ_CLANG=0)"
    try:
        if importlib.util.find_spec("clang.cindex") is None:
            return "libclang is not installed"
    except Exception as _exc:
        swallowed("analyzer/treesitter_structural/clang_refine:availability", _exc)
        return "libclang is not installed"
    if not system_include_dirs():
        return "no C / C++ toolchain headers on this machine"
    return None


def refine(facts: Dict[str, Any], scan_root: Path, sources: Mapping[str, Path], macros: Iterable[str]) -> Dict[str, Any]:
    """Runs the pass and records it in `facts["analysis"]`. Never raises; on any failure the facts are the syntax
    analysis's."""
    analysis = facts.setdefault("analysis", {})
    report: Dict[str, Any] = {}
    t0 = time.time()

    def off(why: str) -> Dict[str, Any]:
        analysis["clang"] = why
        report["clang"] = why
        return report

    if os.environ.get("PVIZ_CLANG", "").strip() == "0":
        return off("off (PVIZ_CLANG=0)")
    missing = availability()
    if missing:
        return off(missing)
    units = units_of(sources)
    if not units:
        return off("no translation units (headers only)")
    system_dirs = system_include_dirs()
    try:
        root = Path(scan_root).resolve()
        include_dirs = infer_include_dirs(root, sources)
        stubs = stub_headers_needed(root, sources, system_dirs)
        if stubs:
            system_dirs = list(system_dirs) + [str(_STUBS)]
        done, failed = run_units(root, units, include_dirs, system_dirs,
                                 budget_s=_int_env("PVIZ_CLANG_BUDGET_S", 240, 5, 3600),
                                 jobs=_int_env("PVIZ_CLANG_JOBS", 2, 1, 16),
                                 unit_s=_int_env("PVIZ_CLANG_UNIT_S", 30, 2, 600),
                                 memory_mb=_int_env("PVIZ_CLANG_MEMORY_MB", 1536, 256, 16384))
        if not done:
            return off(f"no unit could be parsed ({len(failed)} failed)")
        stats = apply(facts, done, set(macros))
    except Exception as e:
        return off(f"failed: {type(e).__name__}: {str(e)[:200]}")
    why: Dict[str, int] = {}
    for w in failed.values():
        why[w] = why.get(w, 0) + 1
    analysis["mode"] = "clang_no_build"
    analysis["clang"] = "libclang, no build: include directories inferred from the repository"
    numbers = {"clang_units": len(units), "clang_units_parsed": len(done),
               "clang_units_crashed": why.get("crashed", 0), "clang_units_timeout": why.get("timeout", 0),
               "clang_units_over_budget": why.get("budget", 0),
               "clang_units_with_errors": sum(1 for d in done.values() if d.get("errors") or d.get("fatal")),
               "clang_errors": sum(int(d.get("errors") or 0) + int(d.get("fatal") or 0) for d in done.values()),
               "clang_include_dirs": len(include_dirs), "clang_seconds": int(round(time.time() - t0)),
               **{f"clang_{k}": v for k, v in stats.items()}}
    if stubs:
        numbers["clang_stub_headers"] = ", ".join(stubs)
    analysis.update(numbers)
    report.update(numbers)
    report["clang"] = analysis["clang"]
    report["include_dirs"] = include_dirs
    report["failed_units"] = dict(sorted(failed.items())[:50])
    return report
