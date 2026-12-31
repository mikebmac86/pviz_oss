# SPDX-License-Identifier: AGPL-3.0-only
"""KOTLIN-SEMANTIC-01: compiler-assisted evidence for the Kotlin call graph.

The Kotlin analyzer stays ONE analyzer. Its PSI extraction and Python resolution rules (the K0 rules of
kotlin_call_graph.py) still produce every call row; this module adds the K1 frontend of the pinned Kotlin compiler as
the primary evidence for each row and keeps the PSI rules as the fallback wherever the compiler could not decide.

1. `run_semantic_helper` runs `kotlinparser_cli --semantic` (SemanticResolver.kt: trusted pinned tooling, trusted
   library roots only, no repository build, no network) as a separate process BEFORE the Python-side Kotlin fact
   tables are built, so the helper JVM's peak never coincides with them. It writes a JSON line per call expression
   to a private temp file. Heap and time are bounded (`PVIZ_KOTLIN_SEMANTIC_XMX`, default 900m; timeout scales with
   the file count, capped). Any failure leaves the analysis on the PSI rules alone and is reported.
2. `load_semantic` keeps a compact record per call site, keyed by (file, line, callee name).
3. `refine_rows` decides each row whose site maps to exactly one consistent compiler record:

   compiler verdict                          row outcome
   ----------------------------------------  -------------------------------------------------------------------
   call of a function-typed VALUE            UNRESOLVED `kotlin_semantic_function_value_call` (never an edge)
   resolved to a repository Kotlin callable  RESOLVED_INTERNAL `kotlin_semantic_call` (the PViz symbol of that
                                             declaration), unless a guard applies:
     - `actual` target                       the unique `expect` counterpart (the static target of every source set)
     - virtual dispatch (interface / an      AMBIGUOUS `kotlin_semantic_virtual_dispatch`, possible callees = the
       internal subtype overrides) on a      declaration + every internal override; `this`-receiver calls keep the
       receiver other than `this`            established self-class convention (static target)
     - several declarations of the target    the one in the caller's module if unique, else AMBIGUOUS
       FQ in different modules               `kotlin_semantic_duplicate_declaration`
     - a missing library could win           AMBIGUOUS `kotlin_semantic_possible_unresolved_dependency`, possible
       (unresolved explicit import of the    callees = the compiler's target
       name; target from a star / default
       import level next to an unresolved
       star import; an error-typed implicit
       receiver in scope of a non-member)
     - overloads the PViz index cannot       AMBIGUOUS `kotlin_semantic_overload_unmapped` with the candidates
       map to one symbol
   resolved to a repository Java method      RESOLVED_INTERNAL `kotlin_semantic_java_call` when the Java method has
                                             no overload (Java symbol identity), else AMBIGUOUS with the candidate
   resolved to a library declaration         EXTERNAL `kotlin_semantic_library_call`
   unresolved / ambiguous / constructor /    the K0 row unchanged
   member extension / no record

Rows the K0 rules already resolved to the same target, and rows whose (non-edge) status the compiler evidence does not
change, keep their K0 row and reason (no churn). A K0 edge the compiler evidence lists among the possible callees of a
dispatch / overload / duplicate-declaration verdict stays. Compiler records are matched to rows by (file, line, callee
name); a line with several calls of the same name whose verdicts differ keeps the K0 rows.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from analyzer_store.call_graph_types import CallStatus, ResolvedCall, make_symbol_id

# Accuracy overhaul (DYNAMIC): Kotlin reasons that name a call of a function VALUE chosen at run time -> dynamic_kind
# (read by kotlin_call_graph too).
KOTLIN_DYNAMIC_REASONS = {
    "kotlin_local_callable_value_call": "parameter",        # PSI rule CR01-C: a function-typed parameter of the caller
    "kotlin_semantic_function_parameter_call": "parameter",  # compiler: a value parameter of function type
    "kotlin_semantic_function_field_call": "field",          # compiler: a function-typed property
}

SEMANTIC_ENV = "PVIZ_KOTLIN_SEMANTIC"
XMX_ENV = "PVIZ_KOTLIN_SEMANTIC_XMX"
_DEFAULT_XMX = "900m"
_MAX_TIMEOUT_S = 900
_SKIP_DIRS = frozenset({"build", ".git", ".gradle", "node_modules", ".idea", "out"})
_MAX_JAVA_FILES = 20000
# source-set directory names (Gradle `src/<set>` and the ktor-style `<module>/<set>/src` layouts)
_SOURCE_SET_DIRS = frozenset({
    "common", "jvm", "js", "posix", "nix", "darwin", "native", "nonJvm", "jvmAndPosix", "jsAndWasmShared", "web",
    "wasmJs", "android", "desktop", "jvmAndNix", "mingw", "linux", "windows", "ios", "macos", "apple", "concurrent",
})


def semantic_enabled() -> bool:
    return str(os.environ.get(SEMANTIC_ENV, "on")).strip().lower() not in ("0", "off", "false", "no")


# ----------------------------------------------------------------------------------------------------- helper run

def _java_files(repo_root: Path) -> List[Path]:
    out: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(repo_root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            if fn.endswith(".java"):
                out.append(Path(dirpath) / fn)
                if len(out) >= _MAX_JAVA_FILES:
                    return out
    return out


def run_semantic_helper(repo_root: Path, kt_files: Sequence[Path], cfg: Any = None,
                        work_dir: Optional[Path] = None) -> Tuple[Optional[Path], Dict[str, Any]]:
    """Run the helper's semantic mode; (records path or None, status). Never raises."""
    status: Dict[str, Any] = {"enabled": True, "ok": False}
    t0 = time.perf_counter()
    try:
        from analyzer.kotlin.parse_kotlin.engine import resolve_kotlinparser_cli
        from analyzer.helper_resolution import JAVA_INTERPRETER, java_launcher_env, resolve_interpreter
    except Exception as e:  # pragma: no cover - import guard
        status["reason"] = f"helper resolution unavailable: {type(e).__name__}"
        return None, status
    kt = [str(Path(p)) for p in kt_files if str(p).endswith(".kt")]
    if not kt:
        status["reason"] = "no .kt files"
        return None, status
    res = resolve_kotlinparser_cli(getattr(cfg, "kotlinparser_cli_path", None) if cfg else None)
    java = resolve_interpreter(JAVA_INTERPRETER, getattr(cfg, "java_bin", None) if cfg else None)
    if not res.available or res.path is None or not java.available or java.path is None:
        status["reason"] = "kotlinparser_cli or java unavailable"
        return None, status
    if any(("\n" in s) or ("\r" in s) for s in kt):
        status["reason"] = "a path contains a newline"
        return None, status
    td = Path(tempfile.mkdtemp(prefix="pviz-kotlin-semantic-", dir=str(work_dir) if work_dir else None))
    kt_list, java_list, out = td / "kt.txt", td / "java.txt", td / "semantic.jsonl"
    kt_list.write_text("".join(s + "\n" for s in kt), encoding="utf-8")
    javas = [str(p) for p in _java_files(Path(repo_root)) if "\n" not in str(p) and "\r" not in str(p)]
    java_list.write_text("".join(s + "\n" for s in javas), encoding="utf-8")
    timeout_s = min(_MAX_TIMEOUT_S, 120 + int(0.3 * len(kt)))
    env = java_launcher_env(java.path)
    env["JAVA_OPTS"] = f"-Xmx{os.environ.get(XMX_ENV, _DEFAULT_XMX)}"
    status.update({"kt_files": len(kt), "java_files": len(javas), "timeout_s": timeout_s, "xmx": env["JAVA_OPTS"]})
    try:
        p = subprocess.run(
            [str(res.path), "--semantic", "--root", str(Path(repo_root).resolve()), "--files-from", str(kt_list),
             "--java-from", str(java_list), "--out", str(out)],
            capture_output=True, text=True, check=False, timeout=timeout_s, env=env,
        )
        status["rc"] = p.returncode
        if p.returncode != 0:
            # only the exception class: helper stderr is never copied into published diagnostics
            m = re.search(r"\b((?:java|kotlin|org\.jetbrains)[\w.$]*\.(\w+(?:Error|Exception)))\b", p.stderr or "")
            status["reason"] = f"helper rc={p.returncode}" + (f" ({m.group(2)})" if m else "")
    except subprocess.TimeoutExpired as _exc:
        swallowed("analyzer/kotlin/kotlin_semantic:run_semantic_helper", _exc)
        status["reason"] = f"helper timed out after {timeout_s}s"
    except Exception as e:
        swallowed("analyzer/kotlin/kotlin_semantic:run_semantic_helper", e)
        status["reason"] = f"{type(e).__name__}: {str(e)[:200]}"
    status["ms"] = int((time.perf_counter() - t0) * 1000)
    summary = _read_summary(out)
    if summary is not None:
        status["summary"] = summary
        status["ok"] = bool(summary.get("ok"))
    if not status["ok"]:
        status.setdefault("reason", "helper produced no summary")
        # a failed / timed-out helper leaves its file lists and partial records: never keep them (the caller only
        # removes the directory of a successful run)
        shutil.rmtree(td, ignore_errors=True)
        return None, status
    return out, status


def _read_summary(path: Path) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 65536))
            tail = f.read().decode("utf-8", "replace").strip().split("\n")
        last = json.loads(tail[-1]) if tail else None
        return last.get("summary") if isinstance(last, dict) else None
    except Exception as _exc:
        swallowed("analyzer/kotlin/kotlin_semantic:_read_summary", _exc)
        return None


# ----------------------------------------------------------------------------------------------------- records

class SemanticIndex:
    """Compact compiler records by (file, line, callee name); `summary` is the helper's summary record."""

    __slots__ = ("by_site", "summary")

    def __init__(self) -> None:
        self.by_site: Dict[Tuple[str, int, str], List[Dict[str, Any]]] = {}
        self.summary: Dict[str, Any] = {}


_KEEP = ("s", "t", "o", "k", "vk", "src", "pc", "pt", "rt", "ab", "rx", "rxn", "ovn", "uo", "v", "x", "e", "a", "exf", "exl", "th", "jov", "lvl", "rerr", "ui", "us", "q")


def load_semantic(path: Optional[Path]) -> Optional[SemanticIndex]:
    if path is None:
        return None
    idx = SemanticIndex()
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except Exception as _exc:
                    swallowed("analyzer/kotlin/kotlin_semantic:load_semantic", _exc)
                    continue
                if "summary" in rec:
                    idx.summary = rec["summary"]
                    continue
                key = (str(rec.get("f")), int(rec.get("l") or 0), str(rec.get("n")))
                idx.by_site.setdefault(key, []).append({k: rec[k] for k in _KEEP if k in rec})
    except Exception as _exc:
        swallowed("analyzer/kotlin/kotlin_semantic:load_semantic", _exc)
        return None
    return idx


# ----------------------------------------------------------------------------------------------------- mapping

_TYPE_HEAD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _simple_type(text: str) -> str:
    t = str(text or "").replace("?", "").strip()
    for prefix in ("vararg:", "vararg "):
        if t.startswith(prefix):
            t = t[len(prefix):]
    t = t.rstrip("*").strip()
    t = t.split("<", 1)[0].strip()
    t = t.rsplit(".", 1)[-1]
    m = _TYPE_HEAD.match(t)
    return m.group(0) if m else t


# intermediate source sets and the platform source sets they are shared with (static layout knowledge)
_SHARED_WITH = {
    "nonJvm": {"js", "posix", "nix", "darwin", "native", "wasmJs", "web", "jsAndWasmShared", "linux", "mingw", "windows",
               "apple", "ios", "macos", "desktop"},
    "jvmAndPosix": {"jvm", "posix", "nix", "darwin", "linux", "mingw", "windows", "apple", "ios", "macos", "native", "android"},
    "jvmAndNix": {"jvm", "nix", "posix", "darwin", "linux", "apple", "ios", "macos", "android"},
    "posix": {"nix", "darwin", "linux", "apple", "ios", "macos", "native"},
    "nix": {"darwin", "linux", "apple", "ios", "macos"},
    "darwin": {"apple", "ios", "macos"},
    "apple": {"ios", "macos"},
    "native": {"posix", "nix", "darwin", "linux", "mingw", "windows", "apple", "ios", "macos"},
    "jsAndWasmShared": {"js", "wasmJs", "web"},
    "web": {"js", "wasmJs"},
    "concurrent": {"jvm", "posix", "nix", "darwin", "native", "android", "linux", "apple"},
}
_COMMON_SETS = {"common"}


def source_set(path: str) -> Optional[Tuple[str, str]]:
    """(module root, source-set family) from the static layout, or None when the layout is not recognised.
    `<module>/<set>/src/...` (ktor style) or `<module>/src/<set>Main|<set>Test|main|test/...` (Gradle style)."""
    parts = path.split("/")
    if "src" not in parts:
        return None
    i = parts.index("src")
    if i > 0 and parts[i - 1] in _SOURCE_SET_DIRS:
        return "/".join(parts[:i - 1]), parts[i - 1]
    if i + 1 < len(parts):
        name = parts[i + 1]
        for suffix in ("Main", "Test"):
            if name.endswith(suffix) and len(name) > len(suffix):
                fam = name[: -len(suffix)]
                return "/".join(parts[:i]), ("common" if fam == "common" else fam)
        if name in ("main", "test", "androidTest", "testFixtures"):
            return "/".join(parts[:i]), "single"
    return None


def visible_from(caller: str, target: str) -> bool:
    """False only when the static layout proves the target's source set cannot be seen by the caller's platform
    source set (single-module analysis sees every source set; real compilation does not)."""
    a, b = source_set(caller), source_set(target)
    if a is None or b is None or a[0] != b[0]:
        return True  # unknown layout or another module: dependencies are not modelled here
    ca, cb = a[1], b[1]
    if ca == cb or cb in _COMMON_SETS or cb == "single" or ca == "single":
        return True
    if ca in _COMMON_SETS:
        return False  # common code cannot see a platform declaration
    return ca in _SHARED_WITH.get(cb, set())


def module_root(path: str) -> str:
    """Module identity of a repository path from its static layout (never by executing the build)."""
    parts = path.split("/")
    if "src" in parts:
        i = parts.index("src")
        if i > 0 and parts[i - 1] in _SOURCE_SET_DIRS:
            i -= 1
        return "/".join(parts[:i])
    return "/".join(parts[:-1])


def _callables_for(idx: Any, rec: Dict[str, Any], src: str) -> List[Any]:
    name = str(rec.get("t") or "").rsplit(".", 1)[-1]
    owner = str(rec.get("o") or "")
    if rec.get("x"):
        if owner and (owner in idx.class_methods or (getattr(idx.scope, "fq_kind", {}) or {}).get(owner)):
            # Fork patch 0134: a member extension (`ByteString.Companion.String.encodeUtf8`), indexed under its
            # owner. It used to be dropped here ("not in the PViz callable index").
            cands = (getattr(idx, "member_extensions", None) or {}).get((owner, name), [])
        else:
            cands = idx.extensions_by_pkg_name.get((owner, name), [])
    else:
        cands = list(idx.class_methods.get(owner, {}).get(name, ())) or list(idx.package_free_funcs.get(owner, {}).get(name, ()))
    return [c for c in cands if c.file_id == src]


def _pick(cands: List[Any], rec: Dict[str, Any]) -> Tuple[Optional[Any], List[Any]]:
    """(unique callable or None, remaining candidates) by parameter count, then by parameter type heads."""
    if len(cands) <= 1:
        return (cands[0] if cands else None), cands
    if rec.get("rt"):  # extensions overloaded by receiver type
        by_recv = [c for c in cands if _simple_type(c.receiver_type or "") == _simple_type(rec["rt"])]
        if by_recv:
            cands = by_recv
            if len(cands) == 1:
                return cands[0], cands
    pc = rec.get("pc")
    narrowed = [c for c in cands if pc is None or int(c.parameter_count or 0) == int(pc)] or cands
    if len(narrowed) == 1:
        return narrowed[0], narrowed
    want = [_simple_type(t) for t in rec.get("pt") or []]
    typed = [c for c in narrowed if [_simple_type(t) for t in (c.value_parameter_types or ())] == want]
    if len(typed) == 1:
        return typed[0], typed
    return None, narrowed


def _symbol(c: Any) -> str:
    return make_symbol_id(c.file_id, name=c.symbol_name)


def _overriders(idx: Any, owner: str, name: str) -> List[str]:
    out = []
    for sub in sorted(idx.subtypes.get(owner, ())):
        for c in idx.class_methods.get(sub, {}).get(name, ()):
            out.append(_symbol(c))
    return out


def _is_virtual(idx: Any, owner: str, name: str) -> bool:
    scope = idx.scope
    if scope is not None and (scope.fq_kind or {}).get(owner) == "interface":
        return True
    return any(name in idx.class_methods.get(sub, {}) for sub in idx.subtypes.get(owner, ()))


_INTERNAL_SIMPLE: Dict[int, frozenset] = {}


def _internal_simple_names(idx: Any) -> frozenset:
    """Simple names of the repository's own types (computed once per index by refine_rows)."""
    got = _INTERNAL_SIMPLE.get(id(idx))
    if got is None:
        kinds = getattr(idx.scope, "fq_kind", {}) or {}
        got = frozenset(fq.rsplit(".", 1)[-1] for fq in kinds)
        _INTERNAL_SIMPLE.clear()
        _INTERNAL_SIMPLE[id(idx)] = got
    return got


def _shadow_risk(idx: Any, rec: Dict[str, Any]) -> bool:
    """A library that is not on the trusted classpath could supply a better candidate for this call."""
    if rec.get("ui") or rec.get("uo"):
        return True  # an unresolved explicit import of this name (or of the target / receiver type) outranks it
    lvl = rec.get("lvl")
    if rec.get("rerr") and lvl not in ("member", "local"):
        return True  # an error-typed implicit receiver in scope may have a member of this name
    if rec.get("us") and lvl in ("star_import", "default_import"):
        # a candidate from an unresolved star import at the same level would have to be applicable AND more
        # specific (the code compiles): implausible when the receiver or a parameter is a repository type
        internal = _internal_simple_names(idx)
        if rec.get("rt"):
            return _simple_type(rec["rt"]) not in internal
        return not any(_simple_type(t) in internal for t in rec.get("pt") or ())
    return False


def decide(idx: Any, rec: Dict[str, Any], caller_file: str) -> Optional[Tuple[str, float, str, Optional[str], Optional[str], List[str]]]:
    """(status, confidence, reason, callee_file, callee_symbol, possible) or None (keep the K0 row)."""
    s = rec.get("s")
    if s == "fv":
        # accuracy overhaul (owner decision 2026-12-10): the compiler names where the called function VALUE comes from
        # (`vk`). A value parameter or a property (not initialised with a lambda / function reference) holds whatever
        # the caller or the object was given: DYNAMIC. A local may hold a lambda literal (known code): unchanged.
        if rec.get("vk") == "parameter":
            return CallStatus.DYNAMIC.value, 0.8, "kotlin_semantic_function_parameter_call", None, None, []
        if rec.get("vk") == "field":
            return CallStatus.DYNAMIC.value, 0.8, "kotlin_semantic_function_field_call", None, None, []
        return CallStatus.UNRESOLVED.value, 0.15, "kotlin_semantic_function_value_call", None, None, []
    if s != "r" or rec.get("k") == "ctor":
        return None
    src = rec.get("src")
    if not src:
        return CallStatus.EXTERNAL.value, 0.85, "kotlin_semantic_library_call", None, None, []
    target_fq = str(rec.get("t") or "")
    name = target_fq.rsplit(".", 1)[-1]
    owner = str(rec.get("o") or "")
    if src.endswith(".java"):
        sym = f"{src}#{target_fq}"
        if rec.get("v") and not rec.get("th"):
            # Java overriders are not in the Kotlin index: an open / abstract Java member is a dispatch set
            return CallStatus.AMBIGUOUS.value, 0.35, "kotlin_semantic_java_virtual_dispatch", None, None, [sym]
        if int(rec.get("jov") or 0) == 1:
            return CallStatus.RESOLVED_INTERNAL.value, 0.85, "kotlin_semantic_java_call", src, sym, []
        return CallStatus.AMBIGUOUS.value, 0.4, "kotlin_semantic_java_overload_unmapped", None, None, [sym]
    if not src.endswith(".kt"):
        return None
    # a declaration in a source set the caller's platform cannot see: a single-module analysis artifact
    if not visible_from(caller_file, src) and not (rec.get("a") and rec.get("exf")):
        return None
    # an extension chosen on an expect / actual receiver class: member applicability is not reliable there. Fork
    # patch 0135: unless the helper proved that no declaration of that class (expect or any actual, inherited
    # members included) has a member of the callee's name (`rxn`): the extension is then the target everywhere.
    if rec.get("x") and rec.get("rx") and not rec.get("rxn"):
        return None
    # expect / actual: the static target is the `expect` declaration
    if rec.get("a") and rec.get("exf"):
        src = str(rec["exf"])
    cands = _callables_for(idx, rec, src)
    if not cands:
        return None
    hit, rest = _pick(cands, rec)
    if hit is None:
        return CallStatus.AMBIGUOUS.value, 0.4, "kotlin_semantic_overload_unmapped", None, None, sorted({_symbol(c) for c in rest})
    sym = _symbol(hit)
    # the same FQ declared in several files (modules): keep the caller's module, else ambiguous
    if not rec.get("x"):
        same = list(idx.class_methods.get(owner, {}).get(name, ())) or list(idx.package_free_funcs.get(owner, {}).get(name, ()))
        files = sorted({c.file_id for c in same})
        exp_files = {str(rec.get("exf"))} if rec.get("exf") else set()
        if len(files) > 1 and not rec.get("e") and not exp_files:
            mine = [f for f in files if module_root(f) == module_root(caller_file)]
            if mine != [hit.file_id]:
                return (CallStatus.AMBIGUOUS.value, 0.35, "kotlin_semantic_duplicate_declaration", None, None,
                        sorted({_symbol(c) for c in same}))
    if _shadow_risk(idx, rec):
        return CallStatus.AMBIGUOUS.value, 0.35, "kotlin_semantic_possible_unresolved_dependency", None, None, [sym]
    if rec.get("v") and not rec.get("th") and not rec.get("x"):
        overriders = _overriders(idx, owner, name)
        # an abstract member, or one an internal subtype overrides, has several possible runtime targets; a
        # concrete member nothing internal overrides has exactly one repository target
        # `ovn`: overrides the PViz subtype index cannot see (anonymous / companion objects, enum entries)
        if overriders or rec.get("ab") or int(rec.get("ovn") or 0) > 0:
            # Fork patch 0124 (owner decision 2026-11-11): the DECLARED member is the edge, marked as virtual
            # dispatch at lower confidence; the overriders that may run instead are the possible callees.
            return (CallStatus.RESOLVED_INTERNAL.value, 0.7, _DECLARED_VIRTUAL, hit.file_id, sym,
                    sorted(set(overriders) - {sym}))
    return CallStatus.RESOLVED_INTERNAL.value, 0.9, "kotlin_semantic_call", hit.file_id, sym, []


_DECLARED_VIRTUAL = "kotlin_semantic_declared_member_virtual_dispatch"  # fork patch 0124

# AMBIGUOUS verdicts that still allow a K0 edge when it is among the possible callees (K0 may hold stronger runtime-
# type evidence, e.g. a proven factory); a possible missing-library shadow is NOT among them (it doubts the K0 edge too)
_K0_EDGE_COMPATIBLE = frozenset({
    "kotlin_semantic_virtual_dispatch", "kotlin_semantic_overload_unmapped", "kotlin_semantic_duplicate_declaration",
})


def refine_rows(rows: List[ResolvedCall], idx: Any, sem: Optional[SemanticIndex]) -> Tuple[List[ResolvedCall], Dict[str, int]]:
    """Apply the compiler evidence to the K0 rows (see the module docstring); returns (rows, counters)."""
    stats: Dict[str, int] = {}
    if sem is None or not sem.by_site:
        return rows, stats
    _INTERNAL_SIMPLE.clear()
    out: List[ResolvedCall] = []
    for r in rows:
        name = r.callee_name or str(r.callee_symbol or "").split("#", 1)[-1].rsplit(".", 1)[-1].split("(")[0].split("::")[-1]
        recs = sem.by_site.get((r.caller_file, int(r.line or 0), str(name)))
        if not recs:
            stats["no_record"] = stats.get("no_record", 0) + 1
            out.append(r); continue
        decisions = {json.dumps(decide(idx, x, r.caller_file)) for x in recs}
        if len(decisions) != 1:
            stats["site_not_unique"] = stats.get("site_not_unique", 0) + 1
            out.append(r); continue
        d = decide(idx, recs[0], r.caller_file)
        if d is None:
            stats["k0_kept"] = stats.get("k0_kept", 0) + 1
            out.append(r); continue
        status, conf, reason, cfile, csym, possible = d
        if r.status == CallStatus.DYNAMIC.value and reason == "kotlin_semantic_function_value_call":
            # accuracy overhaul: the PSI rule PROVED a function-typed parameter; the compiler's "a function value, origin
            # not reported" says no more -- the DYNAMIC row stays
            stats["k0_dynamic_kept"] = stats.get("k0_dynamic_kept", 0) + 1
            out.append(r); continue
        # a K0 edge whose target the compiler evidence still allows (an AMBIGUOUS verdict listing it: dispatch
        # with K0's stronger runtime-type evidence, an overload the index could not map, ...) stays
        if (r.status == CallStatus.RESOLVED_INTERNAL.value and status == CallStatus.AMBIGUOUS.value
                and reason in _K0_EDGE_COMPATIBLE and (r.callee_symbol in possible or reason == "kotlin_semantic_overload_unmapped")):
            stats["k0_edge_kept"] = stats.get("k0_edge_kept", 0) + 1
            out.append(r); continue
        # Fork patch 0124: a K0 edge to one of the overriders of the declared member rests on stronger
        # run-time type evidence (a proven factory, a constructor) than the declared type: it stays.
        if (r.status == CallStatus.RESOLVED_INTERNAL.value and reason == _DECLARED_VIRTUAL
                and r.callee_symbol in possible):
            stats["k0_edge_kept"] = stats.get("k0_edge_kept", 0) + 1
            out.append(r); continue
        # an AMBIGUOUS K0 row without candidates gains the compiler's possible callees
        if status == r.status == CallStatus.AMBIGUOUS.value and possible and not r.possible_callee_symbols:
            stats["k0_ambiguous_enriched"] = stats.get("k0_ambiguous_enriched", 0) + 1
            out.append(ResolvedCall(
                language=r.language, caller_file=r.caller_file, caller_symbol=r.caller_symbol, status=r.status,
                confidence=r.confidence, reason=r.reason, callee_file=None, callee_symbol=None, line=r.line,
                call_expr=r.call_expr, receiver=r.receiver, callee_name=r.callee_name, possible_callee_symbols=possible,
            ))
            continue
        # same non-edge status (EXTERNAL / UNRESOLVED / AMBIGUOUS): the K0 row and its reason stay (no churn)
        if status == r.status and status != CallStatus.RESOLVED_INTERNAL.value:
            stats["k0_same_status"] = stats.get("k0_same_status", 0) + 1
            out.append(r); continue
        if status == r.status and csym == r.callee_symbol and status == CallStatus.RESOLVED_INTERNAL.value:
            stats["k0_same"] = stats.get("k0_same", 0) + 1
            out.append(r); continue
        stats[reason] = stats.get(reason, 0) + 1
        out.append(ResolvedCall(
            language=r.language, caller_file=r.caller_file, caller_symbol=r.caller_symbol, status=status,
            confidence=conf, reason=reason, callee_file=cfile, callee_symbol=csym, line=r.line,
            call_expr=r.call_expr, receiver=r.receiver, callee_name=r.callee_name,
            possible_callee_symbols=possible or None,
            dynamic_kind=KOTLIN_DYNAMIC_REASONS.get(reason) if status == CallStatus.DYNAMIC.value else None,
        ))
    _INTERNAL_SIMPLE.clear()
    return out, stats
