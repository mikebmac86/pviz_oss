# SPDX-License-Identifier: AGPL-3.0-only
"""services/trace.py: the application side's counterpart of the engine trace (stdlib logging, `pviz.trace`).

  * swallowed() counts every site and logs at DEBUG: quiet by default, printed under PVIZ_TRACE=full;
  * warn_swallowed() logs at WARNING: always visible;
  * it never raises, whatever it is given.
"""
from __future__ import annotations

import logging
import sys

import pytest

sys.path.insert(0, "/app")

from services import trace  # noqa: E402


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv("PVIZ_TRACE", raising=False)
    trace.reset()
    trace.log.setLevel(logging.NOTSET)
    yield
    trace.reset()


def test_a_swallowed_exception_is_counted_and_quiet_by_default(caplog):
    with caplog.at_level(logging.INFO, logger="pviz.trace"):
        trace.swallowed("services/x:f", OSError("gone"))
        trace.swallowed("services/x:f", OSError("gone"))
    assert trace.counts() == {"services/x:f": 2}
    assert caplog.records == []


def test_full_mode_prints_it_with_the_error(monkeypatch, caplog):
    monkeypatch.setenv("PVIZ_TRACE", "full")
    with caplog.at_level(logging.DEBUG, logger="pviz.trace"):
        trace.swallowed("services/x:g", ValueError("bad"), job="j1")
    assert any("services/x:g" in r.getMessage() and "ValueError: bad" in r.getMessage() and "job='j1'" in r.getMessage() for r in caplog.records)


def test_a_warning_is_always_visible(caplog):
    with caplog.at_level(logging.INFO, logger="pviz.trace"):
        trace.warn_swallowed("services/x:h", RuntimeError("container not removed"))
    rec = [r for r in caplog.records if "services/x:h" in r.getMessage()]
    assert rec and rec[0].levelno == logging.WARNING and trace.counts()["services/x:h"] == 1


def test_it_never_raises():
    trace.swallowed("services/x:i")
    trace.swallowed("services/x:i", object(), level=999, bad=object())
    trace.warn_swallowed("", None)
