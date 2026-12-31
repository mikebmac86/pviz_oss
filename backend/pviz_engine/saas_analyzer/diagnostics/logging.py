# SPDX-License-Identifier: AGPL-3.0-only
#diagnostics/logging.py
from __future__ import annotations
from contextlib import contextmanager
from typing import Any, Dict, Iterable, Iterator, Optional, Sequence, Set
import json
import os
import sys
import threading
import time

# --------------------------------------------------------------------
# Known categories / kinds registry (aggregated from all modules)
# --------------------------------------------------------------------

ALL_CATEGORIES: Set[str] = {
    # Core visual + layout
    "PAINT",
    "SCENE",
    "LAYOUT",

    # Build / analyzer pipeline
    "BUILD",
    "BUILD_UTIL",
    "FACT",
    "ART",
    "SRC",
    "PRUNE",
    "FINALIZE",
    "SEED",
    "NODEINFO",
    "INFO_POPUP",
    "HEADLESS",

    # Zones mode (scene + package zones)
    "ZONES",
    "ZONES_CTX",
    "ZONES_PICK",
    "ZONES_PLAN",
    "ZONES_OUTLINE",
    "ZONES_PKG",
    "PKGZ",

    # Workspace / store / background
    "WS",
    "STORE",
    "NODEINFO",
    "BG",
    "PRECOMP",
    "AN_BRIDGE",

    # App / UI flow
    "APP",
    "VSOPEN",
    "ENTRY",
    "MENU",
    "PROMPT",
    "BOOT",
    "MODE",

    # Trace component (PVIZ_TRACE): stage timing, degradations, the trace sink itself
    "STAGE",
    "SWALLOWED",
    "ABSENT",
    "DEGRADED",
    "ERROR",
    "TRACE",
    "LANGUAGE_STATUS",

    # Misc / legacy categories still in code
    "EDGE",
    "NODE",
    "FACTORY",   # legacy factory logs
    "INIT",
    "DUP",       # e.g. "DUP:UI"
    "DEAD",      # e.g. "DEAD:UI"
}

ALL_KINDS: Set[str] = {
    # ---- ARTIFACT IO ----
    "ART:WRITE",

    # ---- APP / ENTRY / PROMPT / MODE ----
    "APP:init_clean",
    "ENTRY:run_gui_roots",
    "MODE:trigger",
    "MODE:after",
    "PROMPT:startup_before_dialog",
    "PROMPT:startup_show_dialog",
    "PROMPT:startup_choice_add_folder",
    "PROMPT:disable_add_folder_method",
    "PROMPT:workspace_saved",
    "PROMPT:add_folder_ok",

    # ---- WS / BOOT / PRECOMP ----
    "BOOT:prompt_result",
    "BOOT:workspace_active_after_prompt",
    "WS:after_selected_begin",
    "WS:after_selected_end",
    "PRECOMP:call_start_precompute",
    "PRECOMP:resolve",
    "PRECOMP:launch",
    "PRECOMP:start_precompute_ok",
    "PRECOMP:progress",
    "PRECOMP:done",

    # ---- BUILD CORE ----
    "BUILD:entry_roots",
    "BUILD:entry_mode",
    "BUILD:inputs",
    "BUILD:art_ctx",
    "BUILD:cleanup",
    "BUILD:home",
    "BUILD:start",
    "BUILD:classic_begin",
    "BUILD:class_end",
    "BUILD:result",
    "BUILD:metrics",
    "BUILD:artifacts_begin",
    "BUILD:artifacts_done",
    "BUILD:flow",

    # ---- FACT: NODE + EDGE FACTORY ----
    "FACT:make_node:enter",
    "FACT:make_node:success",
    "FACT:EDGE:skip_pkg_router",
    "FACT:EDGE:ctor_ok",

    # ---- LAYOUT ----
    "LAYOUT:enter",
    "LAYOUT:applier_begin",
    "LAYOUT:applier_graph_source",
    "LAYOUT:applier_graph_full",
    "LAYOUT:applier_phase",
    "LAYOUT:applier_seed_resolve",
    "LAYOUT:applier_no_seed",
    "LAYOUT:exit",
    "LAYOUT:post",
    "LAYOUT:done",
    "LAYOUT:render_input",
    "LAYOUT:applier_prior_plan_present",
    "LAYOUT:applier_layout_graph",
    "LAYOUT:applier_planner_call",
    "LAYOUT:plan_scope",
    "LAYOUT:planner_enter",
    "LAYOUT:plan_begin",
    "LAYOUT:plan_prior_preload",
    "LAYOUT:plan_seed_locked",
    "LAYOUT:plan_wave_ids",
    "LAYOUT:plan_wave",
    "LAYOUT:plan_core_lane_assign",
    "LAYOUT:plan_core_cols",
    "LAYOUT:plan_leaf_piles",
    "LAYOUT:plan_done",
    "LAYOUT:planner_exit",
    "LAYOUT:applier_planner_returned",
    "LAYOUT:applier_plan_stats",
    "LAYOUT:applier_plan_sample",
    "LAYOUT:applier_id_map_stats",
    "LAYOUT:applier_apply_pixels_begin",
    "LAYOUT:applier_apply_pixels_end",
    "LAYOUT:applier_node_movement",
    "LAYOUT:applier_end",

    # ---- ZONES (classic + pkg) ----
    "ZONES:ENTRY_not_detected",
    "ZONES:classic_build_begin",
    "ZONES:classic_build_end",
    "ZONES:enter_emit_plan_artifacts",
    "ZONES:enter_build_nodes_only_plan",
    "ZONES:planner_call_from_build_plan",
    "ZONES:exit_build_nodes_only_plan",
    "ZONES:exit_emit_plan_artifacts",
    "ZONES:load_zones_meta",
    "ZONES:load_zones_ok",
    "ZONES:NODE:sel_change",
    "ZONES:NODE:pos_change",
    "ZONES:NODE:paint",
    "ZONES:NODE:ident",
    "ZONES:NODE:info_hit",
    "ZONES:NODE:h:init_rect",
    "ZONES:NODE:h:band_rederive",
    "ZONES:NODE:h:init_band",
    "ZONES:NODE:init",
    "ZONES:NODE:init_scene",
    "ZONES:NODE:layout_children",
    "ZONES:NODE:scene_change",

    # ---- PKGZ ----
    "PKGZ:build_entry",
    "PKGZ:build_entry_full_edges_path",
    "PKGZ:artifact_read_begin",
    "PKGZ:artifact_read_ok",
    "PKGZ:build_pkgzones_begin",
    "PKGZ:build_pkgzones_end",
    "PKGZ:artifact_write_ok",
    "PKGZ:dbg_build_ctx_from_store",
    "PKGZ:pkgzones_register_mode",

    # ---- ZONES_PKG ----
    "ZONES_PKG:build_begin",
    "ZONES_PKG:build_infer_nodes_from_edges",
    "ZONES_PKG:build_pkgs_raw",
    "ZONES_PKG:build_pkgs_filtered",
    "ZONES_PKG:build_pkgs_sorted",
    "ZONES_PKG:build_grid_assigned",
    "ZONES_PKG:build_zone",
    "ZONES_PKG:build_children_summary",
    "ZONES_PKG:build_done",

    # ---- PRUNE ----
    "PRUNE:begin",
    "PRUNE:end",

    # ---- SEED ----
    "SEED:enter",
    "SEED:variants",
    "SEED:exact_key_match",

    # ---- SCENE ----
    "SCENE:build_nodes:begin",
    "SCENE:build_nodes:end",
    "SCENE:probe",

    # ---- FINALIZE ----
    "FINALIZE:begin",
    "FINALIZE:end",

    # ---- ART (summary / reachable_write etc.) ----
    "ART:summary",
    "ART:write",
    "ART:reachable_write",

    "VSOPEN:raw_path", 
    "VSOPEN:missing", 
    "VSOPEN:which_code", 
    "VSOPEN:no_code_cli",
    "VSOPEN:cmd",
    "VSOPEN:launched",
    "VSOPEN:launch_error",

}

# --------------------------------------------------------------------
# Global config state
# --------------------------------------------------------------------

# None  -> allow all kinds/categories
# set() -> allow all kinds/categories (just no whitelist)
_ALLOWED: Optional[Set[str]] = None
_SILENCED: Set[str] = set()  # nothing is silenced until configure() says so

_MAX_PER_KIND: Dict[str, int] = {}
_COUNTS: Dict[str, int] = {}

# --------------------------------------------------------------------
# Trace switch (PVIZ_TRACE) and the JSONL sink (PVIZ_TRACE_FILE)
#
#   off      stderr shows only DEGRADED / ERROR events
#   summary  (default) + stage results and one-line outcomes (see _is_summary)
#   full     every event, as before the switch existed
#
# The JSONL sink, when set, records EVERY event that passes configure() whatever the mode, so a
# quiet run can still be debugged afterwards. See docs/DEBUGGING.md.
# --------------------------------------------------------------------

MODES = ("off", "summary", "full")
DEFAULT_MODE = "summary"
_ALIASES = {"0": "off", "false": "off", "no": "off", "none": "off", "": DEFAULT_MODE,
            "1": "full", "true": "full", "yes": "full", "on": "full", "all": "full", "debug": "full"}
ALWAYS_SHOWN_CATEGORIES = {"DEGRADED", "ERROR"}
SUMMARY_CATEGORIES = {"STAGE", "LANGUAGE_STATUS", "TRACE"}
SUMMARY_SUFFIXES = ("_done", "_summary", "_built", "_written", "_complete", "_failed")
# One-line outcomes whose names do not end in a summary suffix. Add a kind here when a person (or a test) reads it as the result of a step.
SUMMARY_KINDS = {"BUCKETS:incremental_cache", "BUILDPIPE:return_result"}

_MODE: Optional[str] = None            # resolved lazily from the environment
_SINK_LOCK = threading.Lock()
_SINK: Any = None                      # open text file, or None
_SINK_PATH: Optional[str] = None
_SINK_FAILED = False
_KIND_COUNTS: Dict[str, int] = {}


def _parse_mode(raw: Optional[str]) -> str:
    v = (raw or "").strip().lower()
    v = _ALIASES.get(v, v)
    return v if v in MODES else DEFAULT_MODE


def trace_mode() -> str:
    """The active mode: set_trace_mode(), else PVIZ_TRACE, else the default."""
    global _MODE
    if _MODE is None:
        _MODE = _parse_mode(os.environ.get("PVIZ_TRACE"))
    return _MODE


def set_trace_mode(mode: Optional[str]) -> str:
    """Set the mode (None re-reads the environment). Returns the mode now in force."""
    global _MODE
    _MODE = None if mode is None else _parse_mode(mode)
    return trace_mode()


def diag_flag(*env_names: str) -> bool:
    """True when the trace is `full` or any of the named legacy switches (PVIZ_RUST_DIAG, ...) is truthy."""
    if trace_mode() == "full":
        return True
    for name in env_names:
        if (os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on"):
            return True
    return False


def _is_summary(kind: str, cat: str) -> bool:
    if kind.endswith("_begin"):
        return False  # a stage's start is detail; its result is the summary
    return kind in SUMMARY_KINDS or cat in SUMMARY_CATEGORIES or kind.endswith(SUMMARY_SUFFIXES)


def _shown(kind: str, cat: str) -> bool:
    if cat in ALWAYS_SHOWN_CATEGORIES:
        return True
    mode = trace_mode()
    if mode == "full":
        return True
    return mode == "summary" and _is_summary(kind, cat)


def open_trace(path: Optional[str]) -> Optional[str]:
    """Open (append) the JSONL sink at `path`; None closes it. Failure is reported once on stderr, never raised."""
    global _SINK, _SINK_PATH, _SINK_FAILED
    with _SINK_LOCK:
        if _SINK is not None:
            try:
                _SINK.close()
            except OSError:
                pass
        _SINK, _SINK_PATH, _SINK_FAILED = None, None, False
        if not path:
            return None
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            _SINK = open(path, "a", encoding="utf-8")
            _SINK_PATH = path
        except OSError as e:
            _SINK_FAILED = True
            print(f"[TRACE:sink_unavailable] cannot open {path!r}: {type(e).__name__}: {e}", file=sys.stderr)
    return _SINK_PATH


def _sink_write(kind: str, cat: str, parts: Any, fields: Dict[str, Any]) -> None:
    global _SINK, _SINK_FAILED
    if _SINK is None and not _SINK_FAILED and _SINK_PATH is None:
        env_path = os.environ.get("PVIZ_TRACE_FILE")
        if env_path:
            open_trace(env_path)
    if _SINK is None:
        return
    rec = {"ts": round(time.time(), 3), "kind": kind, "category": cat,
           "msg": " ".join(str(p) for p in parts if p is not None) or None,
           "fields": {k: v for k, v in fields.items()}}
    try:
        line = json.dumps(rec, default=repr, ensure_ascii=False)
        with _SINK_LOCK:
            _SINK.write(line + "\n")
            _SINK.flush()
    except (OSError, ValueError) as e:
        with _SINK_LOCK:
            _SINK, _SINK_FAILED = None, True
        print(f"[TRACE:sink_unavailable] write failed, trace file disabled: {type(e).__name__}: {e}", file=sys.stderr)


def configure(
    *,
    allowed: Optional[Iterable[str]] = None,
    silenced: Iterable[str] = (),
    max_per_kind: Dict[str, int] | None = None,
) -> None:
    """
    Global config:

      allowed:
        - None     -> allow all kinds/categories
        - iterable -> ONLY these categories/kinds are printed
                     (e.g. {"PAINT", "ZONES:zone_pass_begin"})

      silenced:
        - iterable of categories/kinds to completely suppress
          (e.g. {"PAINT", "BUILD:entry"})

      max_per_kind:
        - dict token -> max number of lines (after which we auto-suppress)
        - token may be a full kind ("PAINT:font_before_fit") or a category
          ("PAINT"). Full-kind caps take precedence over category caps.

    Important precedence:
      - Explicit individual **silence** wins over everything.
      - Explicit **allow** (kind or category) can override a **category silence**.
      - Category silences apply to all kinds in that category unless an
        individual allow (kind or category) says otherwise.

    The PVIZ_TRACE mode (above) is applied after these filters, to what is printed.
    """
    global _ALLOWED, _SILENCED, _MAX_PER_KIND, _COUNTS
    _ALLOWED = set(allowed) if allowed is not None else None
    _SILENCED = set(silenced or ())
    _MAX_PER_KIND = dict(max_per_kind or {})
    _COUNTS = {}  # reset counts whenever config changes


def _category_of(kind: str) -> str:
    """Return the category part of a kind, e.g. 'PAINT' for 'PAINT:foo'."""
    cat, _, _ = kind.partition(":")
    return cat or kind


def snapshot() -> Dict[str, Any]:
    """Counts of every event this process saw (printed or not), by kind, plus the mode and sink - for run summaries and tests."""
    return {"mode": trace_mode(), "sink": _SINK_PATH, "kinds": dict(_KIND_COUNTS)}


def reset_counts() -> None:
    _KIND_COUNTS.clear()


def log_event(kind: str, *parts: Any, **fields: Any) -> None:
    """
    Core logger. 'kind' should be a stable token like:

      "ZONES:zone_pass_begin"
      "ZONES:seed_protect"
      "PAINT:font_before_fit"
      "BUILD:entry"

    Filtering, throttling, and silencing are done on this 'kind' and its
    category (prefix before the first ':'); then the PVIZ_TRACE mode decides
    what reaches stderr, and the JSONL sink (if any) gets the event either way.

    Precedence rules:

      1. If kind is explicitly silenced -> always suppressed.
      2. Else if category is silenced:
           - Suppress unless the kind or category is explicitly allowed.
      3. Whitelist (allowed) is checked on both kind and category.
      4. Per-kind/per-category caps apply after all of the above.
    """
    cat = _category_of(kind)
    _KIND_COUNTS[kind] = _KIND_COUNTS.get(kind, 0) + 1

    # ----------------- Explicit silencing -----------------
    # Individual silence always wins.
    if kind in _SILENCED:
        return

    # Explicit allow (kind or category) when a whitelist exists.
    explicitly_allowed = (
        _ALLOWED is not None
        and (kind in _ALLOWED or cat in _ALLOWED)
    )

    # Category silence applies only if this kind/category is *not* explicitly allowed.
    if cat in _SILENCED and not explicitly_allowed:
        return

    # ----------------- Whitelist filtering -----------------
    if _ALLOWED is not None:
        # If a whitelist is active, we allow when either the individual
        # kind or its category appears in the whitelist.
        if not explicitly_allowed:
            return

    # ----------------- Per-kind / per-category caps -----------------
    max_n = _MAX_PER_KIND.get(kind)
    if max_n is None:
        max_n = _MAX_PER_KIND.get(cat)

    if max_n is not None:
        key = kind
        cnt = _COUNTS.get(key, 0)
        if cnt >= max_n:
            if cnt == max_n:
                _COUNTS[key] = cnt + 1
                print(
                    f"[{kind}] further logs suppressed after {max_n} entries.",
                    file=sys.stderr,
                )
            else:
                _COUNTS[key] = cnt + 1
            return
        _COUNTS[key] = cnt + 1

    _sink_write(kind, cat, parts, fields)

    if not _shown(kind, cat):
        return

    # ----------------- Pretty print -----------------
    ts = time.strftime("%H:%M:%S")
    msg = " ".join(str(p) for p in parts if p is not None)
    kv  = " ".join(f"{k}={v!r}" for k, v in fields.items())

    line = f"[{ts}] {kind}"
    if msg:
        line += " " + msg
    if kv:
        line += " " + kv

    print(line, file=sys.stderr)


# --------------------------------------------------------------------
# degraded(): a fallback that changes results, visible in the bundle
# --------------------------------------------------------------------

def degraded(component: str, reason: str, *, fallback: str, stage: str = "", language: str = "",
             affected_outputs: Sequence[str] = (), severity: str = "low", exc: Optional[BaseException] = None,
             **fields: Any) -> None:
    """Record that `component` fell back to `fallback` because of `reason`.

    One call does three things: a DEGRADED:<component> event (always shown on stderr, and in the JSONL sink), and an entry in
    core.stage_failures, which the build pipeline turns into a meta.pipeline_degradations record (so meta.analysis_health sees it).
    Never raises: recording a degradation must not become one. Use this in every handler that swallows an exception or
    skips work in a way that can change a result."""
    try:
        log_event(f"DEGRADED:{component}", reason=reason, fallback=fallback, stage=stage or None,
                  language=language or None, error=(f"{type(exc).__name__}: {str(exc)[:200]}" if exc is not None else None),
                  **fields)
    except Exception as e:  # pragma: no cover - the logger itself must not break the caller
        print(f"[TRACE:log_failed] {type(e).__name__}: {e}", file=sys.stderr)
    try:
        from core.stage_failures import record
        record(stage=stage or component, component=component, language=language,
               exc=exc if exc is not None else RuntimeError(reason),
               affected_outputs=list(affected_outputs), fallback=fallback, severity=severity)
    except ImportError:
        pass  # outside the engine process (a helper script): the event above is all there is


# --------------------------------------------------------------------
# stage(): timing for a pipeline step
# --------------------------------------------------------------------

@contextmanager
def stage(name: str, **fields: Any) -> Iterator[None]:
    """`with stage("java_parse", files=7):` logs STAGE:<name>_begin (full only), then STAGE:<name>_done ms=... (summary),
    or STAGE:<name>_failed (summary) when the block raises. The exception is always re-raised."""
    t0 = time.perf_counter()
    log_event(f"STAGE:{name}_begin", **fields)
    try:
        yield
    except BaseException as e:
        log_event(f"STAGE:{name}_failed", ms=int((time.perf_counter() - t0) * 1000), error=f"{type(e).__name__}: {str(e)[:200]}", **fields)
        raise
    log_event(f"STAGE:{name}_done", ms=int((time.perf_counter() - t0) * 1000), **fields)


# --------------------------------------------------------------------
# diag_print(): the per-language *_DIAG printers, routed through the trace
# --------------------------------------------------------------------

def diag_print(prefix: str, name: str, *, enabled: bool = False, **fields: Any) -> None:
    """A language diagnostic line (`[JAVA_DIAG] build_enter ...`).

    These printers used to write to stdout unconditionally (their gates were left open "until the parser wiring is stable"). Now:
    when the caller's explicit legacy switch is on (`enabled`: cfg flag or PVIZ_<LANG>_DIAG) the old stdout line is kept; otherwise the
    line is the event `<PREFIX>:<name>`, shown by PVIZ_TRACE=full (or as a summary line when its name ends in _done) and always written
    to the JSONL sink."""
    if enabled:
        parts = " ".join(f"{k}={fields[k]!r}" for k in sorted(fields))
        print(f"[{prefix}] {name} {parts}".rstrip(), flush=True)
        return
    log_event(f"{prefix}:{name}", **fields)


# --------------------------------------------------------------------
# load_pack(): committed JSON packs (signature packs, constant tables), read once, failures reported
# --------------------------------------------------------------------

_PACK_CACHE: Dict[str, Any] = {}


def load_pack(path: Any, name: str, *, language: str = "") -> Optional[Dict[str, Any]]:
    """The parsed JSON object of the pack at `path`, or None when it cannot be read.

    Read once per process. A pack that fails to load turns its rules off, which changes results, so every use of it reports a
    DEGRADED:pack_load:<name> (the collector merges repeats; the bundle then says which pack was missing). `PACK:loaded` is a full-mode event."""
    key = str(path)
    if key in _PACK_CACHE:
        data = _PACK_CACHE[key]
    else:
        try:
            with open(key, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError(f"expected a JSON object, got {type(data).__name__}")
            log_event("PACK:loaded", name=name, path=key, keys=sorted(data)[:12])
        except (OSError, ValueError) as e:
            data = None
            _PACK_CACHE[key] = None
            degraded(f"pack_load:{name}", f"{type(e).__name__}: {e}", fallback="the rules of this pack do not apply",
                     stage="pack_load", language=language, affected_outputs=["call_graph"], severity="medium", exc=e, path=key)
            return None
        _PACK_CACHE[key] = data
        return data
    if data is None:
        degraded(f"pack_load:{name}", "pack unavailable (failed earlier in this process)", fallback="the rules of this pack do not apply",
                 stage="pack_load", language=language, affected_outputs=["call_graph"], severity="medium", path=key)
    return data


def clear_pack_cache() -> None:
    _PACK_CACHE.clear()


# --------------------------------------------------------------------
# swallowed(): an exception a best-effort handler deliberately absorbs
# --------------------------------------------------------------------

EXPECTED_ABSENCES = (FileNotFoundError, ModuleNotFoundError, NotADirectoryError, IsADirectoryError)


def swallowed(site: str, exc: Optional[BaseException] = None, **fields: Any) -> None:
    """Record that the handler at `site` ("<module path>:<function>") absorbed `exc` and carried on.

    A `SWALLOWED:<site>` event: written to the JSONL sink, printed by PVIZ_TRACE=full, and counted in trace_summary.json whatever the mode
    (so a run that suddenly swallows thousands of errors stands out). Use `degraded()` instead when the fallback can change a result.
    An EXPECTED ABSENCE (a missing optional file or module: FileNotFoundError, ModuleNotFoundError, NotADirectoryError, IsADirectoryError)
    is recorded as `ABSENT:<site>` instead, so the run summary's swallowed count keeps meaning "something went wrong and was absorbed".
    Never raises."""
    try:
        kind = "ABSENT" if isinstance(exc, EXPECTED_ABSENCES) else "SWALLOWED"
        log_event(f"{kind}:{site}", error=(f"{type(exc).__name__}: {str(exc)[:200]}" if exc is not None else None), **fields)
    except Exception:  # pragma: no cover - the logger itself must not break the caller
        pass

