# SPDX-License-Identifier: AGPL-3.0-only
"""The trace component (diagnostics/logging.py): PVIZ_TRACE modes, the JSONL sink, configure() precedence, degraded() and stage().

  * summary (the default) prints stage results and one-line outcomes, not every event; full prints all; off prints only DEGRADED / ERROR;
  * the JSONL sink gets every event that passes configure(), whatever the mode;
  * degraded() is always shown, reaches core.stage_failures (-> meta.pipeline_degradations), and never raises;
  * stage() logs its duration and re-raises;
  * an unusable sink is reported once and never breaks the caller.
"""
from __future__ import annotations

import json
import sys

import pytest

sys.path.insert(0, "/app/pviz_engine/saas_analyzer")

from diagnostics import logging as tr  # noqa: E402
from core import stage_failures  # noqa: E402


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for k in ("PVIZ_TRACE", "PVIZ_TRACE_FILE", "PVIZ_RUST_DIAG"):
        monkeypatch.delenv(k, raising=False)
    tr.set_trace_mode(None)
    tr.open_trace(None)
    tr.configure()
    tr.reset_counts()
    stage_failures.drain()
    yield
    tr.set_trace_mode(None)
    tr.open_trace(None)
    tr.configure()
    stage_failures.drain()


def _emit_all():
    tr.log_event("ZONES:zone_pass_begin", "noisy detail", n=1)
    tr.log_event("BUILD:build_done", files=3)
    tr.log_event("DEGRADED:pack", reason="x", fallback="y")


def test_default_mode_is_summary_and_shows_outcomes_not_noise(capsys):
    assert tr.trace_mode() == "summary"
    _emit_all()
    err = capsys.readouterr().err
    assert "BUILD:build_done" in err and "DEGRADED:pack" in err and "zone_pass_begin" not in err


def test_full_mode_prints_everything(capsys):
    tr.set_trace_mode("full")
    _emit_all()
    err = capsys.readouterr().err
    assert "zone_pass_begin" in err and "build_done" in err and "DEGRADED:pack" in err


def test_off_mode_prints_only_degradations(capsys):
    tr.set_trace_mode("off")
    _emit_all()
    err = capsys.readouterr().err
    assert "DEGRADED:pack" in err and "build_done" not in err and "zone_pass_begin" not in err


@pytest.mark.parametrize("raw,mode", [("0", "off"), ("false", "off"), ("1", "full"), ("on", "full"), ("", "summary"), ("nonsense", "summary"),
                                      ("FULL", "full")])
def test_the_environment_value_is_read_leniently(monkeypatch, raw, mode):
    monkeypatch.setenv("PVIZ_TRACE", raw)
    tr.set_trace_mode(None)
    assert tr.trace_mode() == mode


def test_the_sink_records_every_event_whatever_the_mode(tmp_path, capsys):
    path = tmp_path / "t" / "trace.jsonl"
    tr.set_trace_mode("off")
    tr.open_trace(str(path))
    _emit_all()
    tr.open_trace(None)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [r["kind"] for r in rows] == ["ZONES:zone_pass_begin", "BUILD:build_done", "DEGRADED:pack"]
    assert rows[0]["fields"] == {"n": 1} and rows[0]["msg"] == "noisy detail"
    assert "build_done" not in capsys.readouterr().err


def test_the_sink_path_can_come_from_the_environment(tmp_path, monkeypatch):
    path = tmp_path / "env.jsonl"
    monkeypatch.setenv("PVIZ_TRACE_FILE", str(path))
    tr.log_event("TRACE:hello")
    tr.open_trace(None)
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[0])["kind"] == "TRACE:hello"


def test_an_unusable_sink_is_reported_once_and_does_not_break_the_caller(tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    tr.open_trace(str(blocker / "child" / "t.jsonl"))   # a directory under a file: cannot be created
    tr.log_event("TRACE:still_works")
    tr.log_event("TRACE:still_works")
    err = capsys.readouterr().err
    assert err.count("sink_unavailable") == 1 and "still_works" in err


def test_silence_and_caps_of_configure_still_apply_to_both_outputs(tmp_path, capsys):
    path = tmp_path / "c.jsonl"
    tr.set_trace_mode("full")
    tr.open_trace(str(path))
    tr.configure(silenced={"NOISE"}, max_per_kind={"CHAT:line": 2})
    tr.log_event("NOISE:a")
    for _ in range(4):
        tr.log_event("CHAT:line")
    tr.open_trace(None)
    kinds = [json.loads(line)["kind"] for line in path.read_text(encoding="utf-8").splitlines()]
    assert kinds == ["CHAT:line", "CHAT:line"]
    err = capsys.readouterr().err
    assert "NOISE" not in err and err.count("CHAT:line") == 3 and "suppressed after 2" in err


def test_counts_include_events_that_were_not_printed():
    tr.set_trace_mode("off")
    tr.log_event("ZONES:zone_pass_begin")
    tr.log_event("ZONES:zone_pass_begin")
    assert tr.snapshot()["kinds"]["ZONES:zone_pass_begin"] == 2


def test_degraded_is_shown_in_every_mode_and_reaches_the_failure_list(capsys):
    tr.set_trace_mode("off")
    tr.degraded("java_classpath", "no dependency jars", fallback="solver ran on source roots only", stage="java", language="java",
                affected_outputs=["call_graph"], severity="medium")
    assert "DEGRADED:java_classpath" in capsys.readouterr().err
    got = stage_failures.drain()
    assert len(got) == 1 and got[0]["component"] == "java_classpath" and got[0]["language"] == "java"
    assert got[0]["fallback"].startswith("solver ran") and got[0]["affected_outputs"] == ["call_graph"] and got[0]["severity"] == "medium"


def test_degraded_carries_the_exception(capsys):
    tr.degraded("pack_load", "unreadable", fallback="empty pack", exc=ValueError("bad json"))
    assert "ValueError: bad json" in capsys.readouterr().err
    assert stage_failures.drain()[0]["component"] == "pack_load"


def test_stage_logs_duration_and_failure_and_reraises(capsys):
    with tr.stage("java_parse", files=7):
        pass
    err = capsys.readouterr().err
    assert "STAGE:java_parse_done" in err and "ms=" in err and "files=7" in err and "_begin" not in err
    with pytest.raises(RuntimeError):
        with tr.stage("boom"):
            raise RuntimeError("nope")
    assert "STAGE:boom_failed" in capsys.readouterr().err


def test_diag_flag_honours_the_legacy_switch_and_full_mode(monkeypatch):
    assert tr.diag_flag("PVIZ_RUST_DIAG") is False
    monkeypatch.setenv("PVIZ_RUST_DIAG", "yes")
    assert tr.diag_flag("PVIZ_RUST_DIAG") is True
    monkeypatch.delenv("PVIZ_RUST_DIAG")
    tr.set_trace_mode("full")
    assert tr.diag_flag("PVIZ_RUST_DIAG") is True


def test_a_language_diag_line_follows_the_trace_unless_its_legacy_switch_is_on(capsys):
    tr.set_trace_mode("summary")
    tr.diag_print("JAVA_DIAG", "build_enter", files=7)
    tr.diag_print("JAVA_DIAG", "parse_done", files=7)
    err = capsys.readouterr()
    assert "build_enter" not in err.err and "JAVA_DIAG:parse_done" in err.err and err.out == ""
    tr.diag_print("JAVA_DIAG", "build_enter", enabled=True, files=7)
    assert "[JAVA_DIAG] build_enter files=7" in capsys.readouterr().out


def test_listed_outcome_kinds_are_summary_lines(capsys):
    tr.set_trace_mode("summary")
    tr.log_event("BUCKETS:incremental_cache", computed=["ts"], reused=[])
    assert "BUCKETS:incremental_cache" in capsys.readouterr().err


def test_an_expected_absence_is_reported_apart_from_a_real_swallow(capsys):
    tr.set_trace_mode("full")
    tr.swallowed("analyzer/x:read", FileNotFoundError("no composer.json"))
    tr.swallowed("analyzer/x:import", ModuleNotFoundError("no module named 'backend'"))
    tr.swallowed("analyzer/x:parse", ValueError("bad"))
    kinds = tr.snapshot()["kinds"]
    assert kinds["ABSENT:analyzer/x:read"] == 1 and kinds["ABSENT:analyzer/x:import"] == 1
    assert kinds["SWALLOWED:analyzer/x:parse"] == 1 and "SWALLOWED:analyzer/x:read" not in kinds


def test_swallowed_is_counted_but_printed_only_in_full_mode(capsys):
    tr.set_trace_mode("summary")
    tr.swallowed("analyzer/x:go", ValueError("bad"))
    assert capsys.readouterr().err == ""
    assert tr.snapshot()["kinds"]["SWALLOWED:analyzer/x:go"] == 1
    tr.set_trace_mode("full")
    tr.swallowed("analyzer/x:go", ValueError("bad"))
    assert "SWALLOWED:analyzer/x:go" in capsys.readouterr().err
    tr.swallowed("analyzer/x:go")   # no exception object: still fine
