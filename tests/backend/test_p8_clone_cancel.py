# SPDX-License-Identifier: AGPL-3.0-only
"""P8 (PVIZ-RELAUNCH-012) B4: prompt, process-group-safe cancellation of an active clone.

services.git_safe.run_git runs git in its own process group and asks the worker's stop check
(cancel / fence) every few seconds; a stop or the wall-clock bound kills git and every helper it
started (remote-https, index-pack, ...). clone_repo_to_temp removes the partial clone, and the
analysis worker settles the job as CANCELED / released (cancel) or publishes nothing (fence).

A stand-in `git` on PATH replaces the real one: it starts a helper child, records both pids, writes
into the clone directory and blocks, like a large fetch. The hardened environment keeps PATH."""
from __future__ import annotations

import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

from helpers import job_payload
from test_p7o_worker_lifecycle import (_alive, _cancel, _run_in_thread, _state, _submit, _usage_events,  # noqa: F401
                                       _wait, fast_supervisor, stand_in)

pytestmark = pytest.mark.current

GIT_STAND_IN = """#!/bin/sh
# stand-in git: a helper child (as git-remote-https / index-pack), pids recorded, a partial clone written
sleep 600 &
echo $$ >> "{pids}"
echo $! >> "{pids}"
for last; do :; done
case "$1" in clone) mkdir -p "$last/.git" && echo partial > "$last/.git/partial";; esac
echo started > "{started}"
wait
"""


@pytest.fixture
def slow_git(tmp_path, monkeypatch):
    """Put the blocking stand-in git first on PATH; returns (pids(), started marker)."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    pids, started = tmp_path / "git.pids", tmp_path / "git.started"
    git = bindir / "git"
    git.write_text(GIT_STAND_IN.format(pids=pids, started=started))
    git.chmod(git.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    import services.git_safe as gs
    monkeypatch.setattr(gs, "STOP_CHECK_SECONDS", 0.2)

    class G:
        marker = started

        @staticmethod
        def pids():
            return [int(x) for x in pids.read_text().split()] if pids.exists() else []
    return G


def _helpers_gone(slow_git, within=5.0):
    """True once none of the stand-in's processes is alive. run_git SIGKILLs the whole group and reaps
    git itself, but a helper dies a moment later (its exit is asynchronous), so check with a bound
    instead of at the instant run_git returns."""
    return _wait(lambda: not any(_alive(p) for p in slow_git.pids()), timeout=within)


def test_stop_request_kills_git_and_its_helpers(slow_git):
    from services.git_safe import GitStopped, run_git
    asked = []

    def should_stop():
        asked.append(time.monotonic())
        return "canceled" if slow_git.marker.exists() else None
    t0 = time.monotonic()
    with pytest.raises(GitStopped) as e:
        run_git(["fetch", "origin"], timeout=60, should_stop=should_stop)
    assert e.value.reason == "canceled" and time.monotonic() - t0 < 5
    assert len(slow_git.pids()) == 2 and _helpers_gone(slow_git)


def test_timeout_kills_git_and_its_helpers(slow_git):
    from services.git_safe import run_git
    t0 = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_git(["fetch", "origin"], timeout=1.5)
    assert time.monotonic() - t0 < 5
    assert len(slow_git.pids()) == 2 and _helpers_gone(slow_git)


def test_git_that_finishes_is_returned_unchanged(tmp_path):
    from services.git_safe import run_git
    r = run_git(["--version"], timeout=30, should_stop=lambda: None)
    assert r.returncode == 0 and r.stdout.startswith(b"git version")
    with pytest.raises(subprocess.CalledProcessError):
        run_git(["-C", str(tmp_path), "rev-parse", "HEAD"], timeout=30)


def test_stopped_clone_removes_the_partial_clone(slow_git):
    from services.repo_clone import CloneStopped, clone_repo_to_temp
    seen = []
    with pytest.raises(CloneStopped) as e:
        clone_repo_to_temp("https://github.com/octo-org/hello-world", "main", on_temp_dir=seen.append,
                           should_stop=lambda: "fenced" if slow_git.marker.exists() else None)
    assert e.value.reason == "fenced"
    assert len(seen) == 1 and not Path(seen[0]).exists()
    assert _helpers_gone(slow_git)


def test_cancel_during_a_clone_stops_git_and_settles_the_job(client, db, verified_user, slow_git, stand_in):
    """B4: the cancel no longer waits for the clone's 180 s bound; nothing is left behind."""
    stand_in("time.sleep(600)\n")
    jid = _submit(client, verified_user)
    worker = _run_in_thread(jid)
    assert _wait(lambda: slow_git.marker.exists())
    t0 = time.monotonic()
    assert _cancel(client, verified_user, jid) == {"status": "cancel_requested"}
    worker.join(30)
    assert not worker.is_alive() and time.monotonic() - t0 < 5
    assert _state(db, jid) == ("canceled", "CANCELED", "released", 0, None)
    assert _usage_events(db, jid) == 1
    assert _helpers_gone(slow_git)
    assert not stand_in.started.exists()                       # the analyzer never ran
    from services.analyzer import job_work_root
    assert not job_work_root(jid).exists()                     # scratch (and its clone record) removed
    assert not [d for d in Path("/tmp").glob("pviz-repo-*") if (d / ".git" / "partial").exists()]


def test_clone_timeout_stays_a_rejected_clone_timeout(client, db, verified_user, slow_git, stand_in, monkeypatch):
    """The bound still ends a stuck clone as before (CLONE_TIMEOUT, rejected), with no git process left."""
    import services.repo_clone as rc
    stand_in("time.sleep(600)\n")
    monkeypatch.setattr(rc.clone_repo_to_temp, "__kwdefaults__", {**rc.clone_repo_to_temp.__kwdefaults__,
                                                                    "timeout": 2})
    r = client.post("/jobs/github", json=job_payload(branch="main"), headers=verified_user.headers)
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    import workers.analysis_task as at
    at.run_full_analysis_job(jid, 0)
    st = _state(db, jid)
    assert st[:3] == ("failed", "CLONE_TIMEOUT", "rejected") and st[3] == 0, st
    assert _helpers_gone(slow_git)
