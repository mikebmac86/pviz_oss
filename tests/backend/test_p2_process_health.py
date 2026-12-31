# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 2, item 2: container health checks of the processes that serve no HTTP
(services/process_health.py; deploy/docker-compose.yml runs them for worker, worker_slice and
reconciler).

The worker check runs against the suite's real Valkey with a real RQ worker registration; the
reconciler check against a real file. No mocks of RQ or of the clock beyond `now`.
"""
from __future__ import annotations

import os
import socket
import time

import pytest
import redis
from rq import Queue, Worker

from services import process_health as ph


@pytest.fixture()
def conn():
    c = redis.from_url(os.environ["REDIS_URL"])
    yield c
    for w in Worker.all(connection=c):
        if w.name.startswith("p2-health-"):
            w.register_death()


def _registered(conn, queue: str, name: str) -> Worker:
    w = Worker([Queue(queue, connection=conn)], connection=conn, name=name)
    w.register_birth()
    return w


def test_a_registered_worker_of_this_host_on_the_queue_is_healthy(conn):
    _registered(conn, "p2-health-q", "p2-health-a")
    ok, why = ph.worker_healthy("p2-health-q")
    assert ok and "p2-health-a" in why, why


def test_no_registration_is_unhealthy(conn):
    ok, why = ph.worker_healthy("p2-health-nobody")
    assert not ok, why


def test_a_worker_on_another_queue_is_unhealthy_for_this_queue(conn):
    _registered(conn, "p2-health-other", "p2-health-b")
    ok, why = ph.worker_healthy("p2-health-q2")
    assert not ok and "not listening" in why, why


def test_a_worker_of_another_container_does_not_count(conn):
    _registered(conn, "p2-health-q3", "p2-health-c")
    ok, why = ph.worker_healthy("p2-health-q3", hostname="some-other-container")
    assert not ok and "no worker of host" in why, why


def test_a_worker_that_died_is_unhealthy(conn):
    w = _registered(conn, "p2-health-q4", "p2-health-d")
    assert ph.worker_healthy("p2-health-q4")[0]
    w.register_death()
    assert not ph.worker_healthy("p2-health-q4")[0]


def test_an_unreachable_broker_is_unhealthy_not_an_exception():
    def boom():
        raise redis.exceptions.ConnectionError("down")
    ok, why = ph.worker_healthy("analysis", list_workers=boom)
    assert not ok and "broker not reachable" in why, why


def test_the_hostname_used_is_the_containers_own(conn):
    w = _registered(conn, "p2-health-q5", "p2-health-e")
    assert w.hostname == socket.gethostname()


def test_reconciler_heartbeat(tmp_path, monkeypatch):
    hb = tmp_path / "nested" / "reconciler.heartbeat"
    monkeypatch.setenv(ph.HEARTBEAT_ENV, str(hb))
    ok, why = ph.reconciler_healthy(30)
    assert not ok and "no heartbeat" in why, why             # no pass has finished yet
    ph.touch_reconciler_heartbeat()
    assert hb.exists()
    assert ph.reconciler_healthy(30)[0]
    limit = ph.HEARTBEAT_INTERVALS * 30 + ph.HEARTBEAT_SLACK_SECONDS
    assert ph.reconciler_healthy(30, now=time.time() + limit - 5)[0]
    ok, why = ph.reconciler_healthy(30, now=time.time() + limit + 5)
    assert not ok and "limit" in why, why                    # the loop is stuck


def test_a_heartbeat_that_cannot_be_written_never_stops_the_reconciler(tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv(ph.HEARTBEAT_ENV, str(blocker / "below-a-file" / "hb"))
    ph.touch_reconciler_heartbeat()                           # must not raise
    assert not ph.reconciler_healthy(30)[0]


def test_cli_exit_codes(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(ph.HEARTBEAT_ENV, str(tmp_path / "hb"))
    assert ph.main(["reconciler", "--interval", "30"]) == 1
    ph.touch_reconciler_heartbeat()
    assert ph.main(["reconciler", "--interval", "30"]) == 0
    assert ph.main(["worker", "--queue", "p2-health-nobody-cli"]) == 1
    out = capsys.readouterr().out
    assert "unhealthy:" in out and "healthy:" in out


def test_the_reconciler_loop_touches_the_heartbeat(tmp_path, monkeypatch):
    """One real pass of `python -m services.reconciler --once` writes the heartbeat."""
    from services import reconciler
    hb = tmp_path / "hb"
    monkeypatch.setenv(ph.HEARTBEAT_ENV, str(hb))
    assert reconciler.main(["--once"]) == 0
    assert hb.exists()
