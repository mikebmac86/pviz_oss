# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in experiment hooks for profiled capacity runs (P7 memory assessment, PVIZ-RELAUNCH-010).

Loaded by analyze_capped.py only when PROF_HOOKS=1. Nothing in the application imports this module,
and no engine source file is modified: each hook changes, for one run in one container, either the
configuration object the application passes to the engine or one call at the engine's entry point.

  PROF_CFG_ATTRS='{"goextract_batch_size": 200}'
      Extra attributes on the AnalyzerCfg the application passes to build_llm_bundle_headless (the
      bucket stage reads per-language settings from it with getattr, e.g. goextract_batch_size).
  PROF_GC_BETWEEN_STAGES=1
      gc.collect() + malloc_trim(0) after each export call (does the parent return memory?).
  PROF_STREAM_JSON=1
      The Ruby artifact writer (analyzer/ruby/ruby_run.py _write_json) builds the whole pretty-printed
      JSON text in memory with json.dumps before writing it. This hook writes the same object with
      json.dump straight to the file (byte-identical output: same encoder, same indent / sort_keys).
  PROF_ENGINE_SUBPROCESS=1
      Application-level (not engine): services.analyzer.run_pviz_analyzer runs in a forked child
      process that returns only the AnalyzerResult (file paths), so the engine's heap is returned to
      the OS before the worker's validation / inject / recompress steps re-read the bundle.
  PROF_CPROFILE_EXPORT=1
      cProfile of the first (standard) export call; the top functions by cumulative and internal
      time are written to /out/cprofile_export.txt (diagnostic runs only: profiling slows it down).
  PROF_TRACEMALLOC=N
      tracemalloc with N frames; the top allocation sites are written to /out/tracemalloc_*.txt
      after the bundle build and at the end (costly: diagnostic runs only).
"""
import ctypes
import gc
import json
import os
import sys
import time
from pathlib import Path


def _log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] PROF_HOOK:{msg}", flush=True)


def _trim():
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except OSError:
        pass


def _snapshot(name):
    import tracemalloc
    if not tracemalloc.is_tracing():
        return
    snap = tracemalloc.take_snapshot()
    cur, peak = tracemalloc.get_traced_memory()
    lines = [f"traced current={cur / 2**20:.1f} MiB peak={peak / 2**20:.1f} MiB"]
    for stat in snap.statistics("lineno")[:40]:
        lines.append(f"{stat.size / 2**20:9.1f} MiB {stat.count:>10} blocks  {stat.traceback.format()[-1].strip()}")
    Path(f"/out/tracemalloc_{name}.txt").write_text("\n".join(lines) + "\n")
    _log(f"tracemalloc_snapshot name={name} current_mib={cur / 2**20:.1f} peak_mib={peak / 2**20:.1f}")


def install():
    if os.environ.get("PROF_TRACEMALLOC"):
        import tracemalloc
        tracemalloc.start(int(os.environ["PROF_TRACEMALLOC"]))
    from services import analyzer_engine
    original_load = analyzer_engine.load_engine

    def load_engine(*a, **kw):
        eng = original_load(*a, **kw)
        _patch(eng)
        return eng
    analyzer_engine.load_engine = load_engine
    import services.analyzer as sa
    sa.load_engine = load_engine
    if os.environ.get("PROF_ENGINE_SUBPROCESS") == "1":
        _engine_in_child(sa)
    import atexit
    atexit.register(lambda: _snapshot("end"))


def _engine_in_child(sa):
    import dataclasses
    import multiprocessing as mp
    original = sa.run_pviz_analyzer

    def run_pviz_analyzer(*a, **kw):
        ctx = mp.get_context("fork")
        rd, wr = ctx.Pipe(duplex=False)

        def target():
            try:
                wr.send(("ok", dataclasses.asdict(original(*a, **kw))))
            except BaseException as e:  # noqa: BLE001 - passed to the parent
                wr.send(("err", f"{type(e).__name__}: {str(e)[:2000]}"))
        t = time.time()
        p = ctx.Process(target=target)
        p.start()
        wr.close()
        try:
            kind, val = rd.recv()
        except EOFError:
            kind, val = "err", "engine child exited without a result"
        p.join()
        _log(f"engine_subprocess exit={p.exitcode} s={time.time() - t:.1f}")
        if kind != "ok":
            raise RuntimeError(val)
        return sa.AnalyzerResult(**val)
    sa.run_pviz_analyzer = run_pviz_analyzer
    _log("engine_subprocess installed")


def _patch(eng):
    if getattr(eng, "_prof_patched", False):
        return
    attrs = json.loads(os.environ.get("PROF_CFG_ATTRS") or "{}")
    if attrs:
        base_cls = eng.AnalyzerCfg

        def make_cfg(*a, **kw):
            cfg = base_cls(*a, **kw)
            for k, v in attrs.items():
                object.__setattr__(cfg, k, v)
            _log(f"cfg_attrs {attrs}")
            return cfg
        try:
            object.__setattr__(eng, "AnalyzerCfg", make_cfg)
        except Exception:
            eng.__dict__["AnalyzerCfg"] = make_cfg
    headless = eng.build_llm_bundle_headless
    g = headless.__globals__                       # the engine's core.json_export module namespace
    original_export = g["export_llm_bundle"]
    between = os.environ.get("PROF_GC_BETWEEN_STAGES") == "1"

    def export_llm_bundle(config):
        if True:
            g_std_path[0] = str(config.output_path)
            if os.environ.get("PROF_CPROFILE_EXPORT") == "1":
                import cProfile
                import io
                import pstats
                prof = cProfile.Profile()
                out = prof.runcall(original_export, config)
                buf = io.StringIO()
                st = pstats.Stats(prof, stream=buf)
                st.sort_stats("cumulative").print_stats(45)
                st.sort_stats("tottime").print_stats(30)
                Path("/out/cprofile_export.txt").write_text(buf.getvalue())
                _log("cprofile_export written")
            else:
                out = original_export(config)
        if between:
            n = gc.collect()
            _trim()
            _log(f"gc_between_stages collected={n}")
        _snapshot("after_standard_export")
        return out
    g_std_path = [None]
    g["export_llm_bundle"] = export_llm_bundle
    if os.environ.get("PROF_STREAM_JSON") == "1":
        import importlib
        rr = importlib.import_module("analyzer.ruby.ruby_run")
        safe = rr._json_safe

        def _write_json(path, obj):
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("w", encoding="utf-8") as f:
                json.dump(safe(obj), f, indent=2, sort_keys=True)
        rr._write_json = _write_json
        _log("stream_json ruby_run._write_json")
    try:
        object.__setattr__(eng, "_prof_patched", True)
    except Exception:
        pass
    _log(f"installed gc_between={between} cfg_attrs={bool(attrs)}")
