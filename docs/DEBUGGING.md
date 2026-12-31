# Debugging an analysis

How to find out *why* a run produced what it did, without reading the engine. Everything below works on any run; nothing needs a
developer tool.

## 1. The switch

`PVIZ_TRACE` controls what the engine prints to stderr. It is read by `backend/pviz_engine/saas_analyzer/diagnostics/logging.py`.

| value | prints |
|---|---|
| `off` (`0`, `false`) | only `DEGRADED:*` and `ERROR:*` events |
| `summary` (default) | + stage results and one-line outcomes (`STAGE:*_done`, `*_done`, `*_summary`, `LANGUAGE_STATUS:*`, `TRACE:*`) |
| `full` (`1`, `true`, `all`) | every event |

The old per-language switches (`PVIZ_RUST_DIAG`, `PVIZ_KOTLIN_DIAG`, `PVIZ_JAVAPARSER_DEBUG`) still work: they keep the old
`[RUST_DIAG] ...` stdout line. Without them those lines are ordinary trace events (`RUST_DIAG:<name>`).

## 2. The trace file

Set `PVIZ_TRACE_FILE=/path/trace.jsonl` (one file), or `PVIZ_TRACE_DIR=/dir` (one `<job>.trace.jsonl` per analysis). Every event that
passes `configure()` is written as one JSON line, **whatever `PVIZ_TRACE` is**, so a quiet run can still be debugged afterwards:

    {"ts": 1765321876.4, "kind": "JAVA_FOLDER_INDEX:parse_javaparser_batch_done", "category": "JAVA_FOLDER_INDEX",
     "msg": null, "fields": {"files": 7, "ms": 438102}}

Each run also leaves `trace_summary.json` beside `bundle.json`: the mode, the file, and how many events of every kind were seen
(printed or not). The run prints one `[ANALYZER] Trace: ...` line naming the degraded components.

Useful one-liners:

    jq -r 'select(.category=="DEGRADED") | [.kind, .fields.reason, .fields.fallback] | @tsv' trace.jsonl
    jq -r 'select(.fields.ms != null) | [.fields.ms, .kind] | @tsv' trace.jsonl | sort -nr | head     # slowest steps

## 3. Degradations: "the run said complete, but ..."

A fallback that can change a result is recorded with `diagnostics.logging.degraded(component, reason, fallback=...)`. It prints a
`DEGRADED:<component>` event in every mode, and reaches the bundle as `meta.pipeline_degradations` (and `meta.analysis_health`), through
the existing `core/stage_failures.py` -> `ctx.record_degradation` path. If a section of the bundle is empty, read
`meta.pipeline_degradations` first.

## 3b. Swallowed exceptions and packs

* A best-effort handler that absorbs an exception calls `swallowed("<module>:<function>", exc)`. These are `SWALLOWED:*` events: not
  printed unless `PVIZ_TRACE=full`, always in the trace file, and always **counted** - the run prints
  `swallowed=N (top: site xN, ...)` and `trace_summary.json` lists every site. A run that suddenly swallows thousands of errors is
  the first thing to look at.
* A missing optional file or module (`FileNotFoundError`, `ModuleNotFoundError`, ...) is an **expected absence**: recorded as `ABSENT:*`,
  counted apart (`expected_absences=N` on the run line), so `swallowed=N` stays "something went wrong and was absorbed". On a
  PViz-on-PViz run: 91 swallowed, 3,420 expected absences (module look-ups for the repository's own packages).
* The committed signature packs (PHPUnit, Laravel, Ruby, Kotlin, JS) are read through `load_pack()`. A pack that cannot be read is a
  `DEGRADED:pack_load:<name>` and a `meta.pipeline_degradations` record: its rules did not apply to the run.
* Every language bucket and framework stage is timed: `STAGE:bucket_<language>_done ms=...`, `STAGE:framework_stage_done ms=...`.

## 3c. The application side (API, workers, sandbox plumbing)

These run outside the analysis process, so they use the standard `logging` module through `backend/services/trace.py`:

* `swallowed(site, exc)` - a handler absorbed `exc`: DEBUG on logger `pviz.trace` (quiet; printed with `PVIZ_TRACE=full`); counted per site
  (`services.trace.counts()`).
* `warn_swallowed(site, exc)` - the same at WARNING, for what an operator should know: a sandbox container that could not be removed,
  a skipped service-target setting, a password rehash that failed, a missing reconciler heartbeat, an unexpected launcher error.
* Security-relevant events keep using `security_event(...)` (logger `pviz.security`).

## 4. Adding logging to new code

* Events are `CATEGORY:event` tokens (`JAVA:parse_done`). Add new categories to `ALL_CATEGORIES`.
* Time a step: `with stage("java_parse", files=n): ...` (logs `STAGE:java_parse_done ms=...`, or `_failed` and re-raises).
* Never swallow an exception silently. In a handler either re-raise, or call `degraded(...)` when the result can change, or
  `log_event("<CATEGORY>:<what>_skipped", error=...)` when it cannot.
* Do not use `print()` for diagnostics; use `log_event` / `diag_print`.
* The guard test (`tests/engine/test_cg110_handler_guard.py`) fails on a silent handler around a process / file / JSON / network /
  plugin / parser call, and on any growth of the baseline of broad silent handlers (`tests/engine/handler_baseline.json`). Fix the
  handler with `swallowed(...)` / `degraded(...)`; mark an intentional one `# trace: ignore <why>`. When you *remove* silent handlers,
  lower the baseline: `python tests/engine/make_handler_baseline.py backend/pviz_engine/saas_analyzer`.
* `dev/trace/retrofit_handlers.py ROOT [--write] [--flavor engine|services]` applies `swallowed(...)` to existing boundary handlers mechanically.

## 5. Symptom -> where to look

| symptom | look at |
|---|---|
| a section of the bundle is empty | `meta.pipeline_degradations`, then `DEGRADED:*` in the trace |
| a language shows few resolved calls | `meta.language_analysis`, `call_graph.summary.type_solver_by_language`, the language's `LANGUAGE_STATUS:*` line |
| the run is slow | `STAGE:*_done ms=` / `fields.ms` in the trace file |
