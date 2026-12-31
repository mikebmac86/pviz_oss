# SPDX-License-Identifier: AGPL-3.0-only
"""P8 (PVIZ-RELAUNCH-012): the analyzer child's JVM options (services/analyzer_process.JAVA_TOOL_OPTIONS).

The engine's Java and Kotlin parser JVMs inherit JAVA_TOOL_OPTIONS from the analyzer child. Without a
setting a JVM's heap is 25 % of the container limit, and a Java repository of ~90k SLOC stalls at the
production limit; the child therefore gets the application default unless an operator set
JAVA_TOOL_OPTIONS (kept as it is) or emptied PVIZ_ANALYZER_JAVA_TOOL_OPTIONS (JVM defaults)."""
from __future__ import annotations

import pytest

from test_p7o_analyzer_process import _run, ap  # noqa: F401

pytestmark = pytest.mark.current

REPORT = """
open(os.path.join(os.path.dirname(PIDS), 'jto'), 'w').write(os.environ.get('JAVA_TOOL_OPTIONS', '<unset>'))
json.dump({"ok": True}, open(RESULT, "w"))
"""


def _seen(ap, tmp_path):
    try:
        _run(ap, tmp_path, REPORT)
    except Exception:  # noqa: BLE001 - the stand-in returns no AnalyzerResult; only the environment matters
        pass
    return (tmp_path / "jto").read_text()


def test_child_gets_the_default_jvm_options(ap, tmp_path, monkeypatch):
    monkeypatch.delenv("JAVA_TOOL_OPTIONS", raising=False)
    assert ap.JAVA_TOOL_OPTIONS.startswith("-XX:MaxRAMPercentage=50")
    assert "-Dpviz.javaparser.solverCacheSize=" in ap.JAVA_TOOL_OPTIONS
    assert _seen(ap, tmp_path) == ap.JAVA_TOOL_OPTIONS


def test_an_operator_setting_is_kept(ap, tmp_path, monkeypatch):
    monkeypatch.setenv("JAVA_TOOL_OPTIONS", "-Xmx1g")
    assert _seen(ap, tmp_path) == "-Xmx1g"


def test_an_empty_application_default_leaves_the_jvm_defaults(ap, tmp_path, monkeypatch):
    monkeypatch.delenv("JAVA_TOOL_OPTIONS", raising=False)
    monkeypatch.setattr(ap, "JAVA_TOOL_OPTIONS", "")
    assert _seen(ap, tmp_path) == "<unset>"
