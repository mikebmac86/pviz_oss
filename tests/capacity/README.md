# Capacity ladder

Measures the single engine on real repositories under limits representative of the production host
(2 vCPU, 3.8 GiB RAM; worker `mem_limit` 1792m, slice worker 1024m). Every run is an isolated,
explicitly named container (`pviz-cap-*`) with `--network none` and a read-only source mount.

| File | Role |
|---|---|
| `prescan.py` | The API's own pre-scan (services.repo_scan) on a tree: eligible files/SLOC, languages |
| `analyze_capped.py` | One run of the worker's CPU path (analyze, validate, inject, recompress); cgroup v2 `memory.peak` and `cpu.stat` for the whole container (helpers included), sizes, health, fidelity |
| `slice_capped.py` | One slice through services.slice_runner in its own capped container |
| `run_tier.sh IMAGE SRC NAME OUT [RUNS]` | N analysis runs (`--cpus 2 --memory 3g --memory-swap 3g --pids-limit 1024`), a 3 s memory/disk sampler, a wall-clock watchdog (`CAP_WALL_S`, default 2700) and a scratch-disk watchdog (`CAP_DISK_GB`, default 8); then the slice set at `--memory 1g`; scratch removed between runs |
| `summarize.py OUT_ROOT` | Tabulates every tier into `CAPACITY.json` / `CAPACITY.md` |

## Memory profiling

`analyze_capped.py` follows the worker's order: the analysis scope is measured before the analysis,
and validation uses that scope (`CAP_PRESCAN_BASIS=1` adds the earlier pre-scan comparison).

| File | Role |
|---|---|
| `profile_run.sh IMAGE SRC NAME OUT` | One profiled run in container `pviz-p7-<NAME>`: the same isolation as `run_tier.sh`, plus `memsampler.py` inside the container, `docker logs -t` (stage markers), a CPU view (`PROF_CPU_VIEW`, default 2: the container sees 2 online CPUs, so the engine's process pools match the 2 vCPU droplet), optional JVM GC logs (`PROF_GC_LOG=1`). Settings: `CAP_MEM`, `CAP_CPUS`, `CAP_WALL_S`, `CAP_DISK_GB`, `CAP_JAVA_OPTS`, `PROF_ENV`, `PROF_KEEP_BUNDLE` |
| `memsampler.py OUT STOP [INTERVAL]` | In-container sampler: cgroup `memory.current/peak/stat/events`, `cpu.stat`, and per-process RSS / HWM / anon / PSS with role labels (parent, py-worker, goextract, javaparser, kotlinparser, rubyextract, rustparser) |
| `timeline.py RUN_DIR NAME` | Cuts the samples at the engine's log markers: `stages.json`, `stages.md`, `timeline.svg` |
| `experiment_hooks.py` | **Opt-in experiments only** (`PROF_HOOKS=1`; imported by `analyze_capped.py` and nothing else): `PROF_CFG_ATTRS`, `PROF_GC_BETWEEN_STAGES`, `PROF_STREAM_JSON`, `PROF_ENGINE_SUBPROCESS`, `PROF_CPROFILE_EXPORT`, `PROF_TRACEMALLOC`. Each patches one call or one configuration object for one run; no engine file is changed |
| `compare_bundles.py RUN_A RUN_B` | Normalized comparison of two runs' kept outputs (all four files) and graph invariants |
| `slice_all.sh IMAGE BUNDLE_DIR OUT` | All 25 public slice ids on one bundle, one 1 GiB container each (`SLICE_KEEP_OUTPUT=1` keeps outputs) |
| `compare_slices.py A B` | Normalized comparison of two `slice_all.sh` outputs |

Sources are shallow clones (depth 1) whose commit is recorded; they are not part of the repository
and are deleted after the measurement.

## The supervised analyzer child

- `analyze_capped.py` runs the analyzer the way the worker now does, in a supervised child process
  (`services.analyzer_process.run_analyzer_isolated`). `CAP_ANALYZER=inline` calls
  `run_pviz_analyzer` in the harness process instead (component comparison; images without
  `services.analyzer_process` always run inline).
- `profile_run.sh` forwards `CAP_ANALYZER` and `PVIZ_GOEXTRACT_BATCH_SIZE`.
- `memsampler.py` labels the isolated analyzer `engine-child` (its pool processes `py-worker`); the
  harness process is `parent` (the supervisor). `timeline.py` draws it.
- `compare_bundles.py`: `COMPARE_IGNORE_ENGINE_IDENTITY=1` drops the injected `pviz_engine` identity,
  which differs between engine revisions by design.
- `slice_capped.py` uses the production slice budgets on images that have them (records
  `error_code`); `slice_all.sh` takes `SLICE_SKIP` (ids) and `SLICE_MOUNT` (one extra bind mount).
