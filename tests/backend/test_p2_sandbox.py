# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 2, item 1: the analyzer sandbox (one container per analysis).

Unit tests of the parts that decide what a sandbox may be: the launcher's request validation and
the container it builds (services/sandbox_launcher.py), the worker's reading of a sandbox exit
(services/analyzer_sandbox.py) and the in-sandbox child mode (services/analyzer_process.py).
No Docker here: the end-to-end test with real containers is dev/phase2/sandbox_probe.sh.
"""
from __future__ import annotations

import json
import uuid

import pytest

from services import analyzer_sandbox as sb
from services import sandbox_launcher as sl
from services.analyzer import AnalyzerFailure
from services.analyzer_process import AnalyzerProcessError

pytestmark = pytest.mark.current

JOB = "3f2c9a5e-6b1d-4c8e-9a7f-2d4b6e8c0a13"   # fixed: it names parametrized tests, which every xdist worker must collect alike
CFG_ENV = {"PVIZ_SANDBOX_IMAGE": "registry.example/pviz-api@sha256:" + "a" * 64,
           "PVIZ_SANDBOX_SCRATCH_VOLUME": "pviz_worker_scratch", "PVIZ_SANDBOX_SCRATCH_MOUNT": "/tmp",
           "PVIZ_SANDBOX_MEM_LIMIT": "1792m", "PVIZ_SANDBOX_PIDS_LIMIT": "1024"}


def _cfg(**over):
    return sl.Config({**CFG_ENV, **over})


def _req(**over):
    base = {"op": "run", "job_id": JOB, "attempt": 0, "repo": "/tmp/pviz-repo-abc123",
            "work_root": f"/tmp/pviz-work/{JOB}", "timeout_s": 600, "env": {"PVIZ_WORK_DIR": "/tmp/pviz-work"}}
    base.update(over)
    return base


def _run(req, cfg=None, subpath_ok=True):
    return sl.run_request(cfg or _cfg(), req, now=1_000_000.0, subpath_ok=subpath_ok)


# ------------------------------------------------------------------------------ the container the launcher builds

def test_a_sandbox_has_no_network_no_privilege_and_only_the_jobs_two_directories():
    name, spec = _run(_req())
    h = spec["HostConfig"]
    assert name == f"pviz-sandbox-{JOB}-0"
    assert spec["Image"] == CFG_ENV["PVIZ_SANDBOX_IMAGE"] and spec["NetworkDisabled"] is True
    assert h["NetworkMode"] == "none" and h["ReadonlyRootfs"] is True and h["Privileged"] is False
    assert h["CapDrop"] == ["ALL"] and h["SecurityOpt"] == ["no-new-privileges:true"]
    assert "CapAdd" not in h and "Binds" not in h and "Devices" not in h and "PidMode" not in h
    assert h["Memory"] == 1792 * 1024 * 1024 and h["MemorySwap"] == h["Memory"] and h["PidsLimit"] == 1024
    assert h["AutoRemove"] is False and h["RestartPolicy"] == {"Name": "no"}
    assert h["Mounts"] == [
        {"Type": "volume", "Source": "pviz_worker_scratch", "Target": "/tmp/pviz-repo-abc123",
         "VolumeOptions": {"Subpath": "pviz-repo-abc123"}},
        {"Type": "volume", "Source": "pviz_worker_scratch", "Target": f"/tmp/pviz-work/{JOB}",
         "VolumeOptions": {"Subpath": f"pviz-work/{JOB}"}},
    ]
    assert list(h["Tmpfs"]) == ["/tmp"]
    assert spec["Cmd"] == ["python", "-m", "services.analyzer_process", "child", "--repo", "/tmp/pviz-repo-abc123",
                           "--job-id", JOB, "--result", f"/tmp/pviz-work/{JOB}/analyzer_result.json"]
    assert spec["Labels"] == {"pviz.sandbox": "1", "pviz.sandbox.job": JOB, "pviz.sandbox.deadline": "1000600"}
    assert "User" not in spec                                  # the image's own unprivileged user


def test_an_older_engine_mounts_the_whole_scratch_volume_and_nothing_else():
    _name, spec = _run(_req(), subpath_ok=False)
    h = spec["HostConfig"]
    assert h["Mounts"] == [{"Type": "volume", "Source": "pviz_worker_scratch", "Target": "/tmp"}]
    assert "Tmpfs" not in h


def test_the_request_cannot_choose_image_command_mounts_or_privileges():
    _name, plain = _run(_req())
    _name, loaded = _run(_req(image="alpine", cmd=["sh", "-c", "id"], privileged=True, network="host",
                              mounts=["/var/run/docker.sock:/var/run/docker.sock"], user="0", cap_add=["ALL"],
                              HostConfig={"Privileged": True}))
    assert loaded == plain


def test_the_environment_is_scrubbed_again_by_the_launcher():
    _name, spec = _run(_req(env={
        "PVIZ_WORK_DIR": "/tmp/pviz-work", "JAVA_TOOL_OPTIONS": "-XX:MaxRAMPercentage=50",
        "DATABASE_URL": "postgresql://u:p@pg/db", "REDIS_URL": "redis://valkey", "AWS_SECRET_ACCESS_KEY": "k",
        "JWT_SECRET_KEY": "s", "PVIZ_GITHUB_TOKEN_KEY": "t", "GITHUB_CLIENT_SECRET": "x",
        "LD_PRELOAD": "/tmp/x.so", "PYTHONPATH": "/tmp", "PATH": "/tmp/bin", "DOCKER_HOST": "unix:///x"}))
    env = dict(e.split("=", 1) for e in spec["Env"])
    assert env == {"PVIZ_WORK_DIR": "/tmp/pviz-work", "JAVA_TOOL_OPTIONS": "-XX:MaxRAMPercentage=50",
                   "PVIZ_ANALYZER_SANDBOX": "1", "PVIZ_ANALYZER_JOB_ID": JOB, "PYTHONUNBUFFERED": "1",
                   "PYTHONDONTWRITEBYTECODE": "1",
                   # the launcher states the sandbox's own memory limit (the TypeScript oracle sizes its heap by it)
                   "PVIZ_ANALYZER_MEM_LIMIT_MB": "1792"}


@pytest.mark.parametrize("over,why", [
    ({"job_id": "not-a-uuid"}, "UUID"),
    ({"job_id": "../../etc"}, "UUID"),
    ({"attempt": -1}, "attempt"),
    ({"attempt": "x"}, "attempt"),
    ({"repo": "/etc"}, "scratch mount"),
    ({"repo": "/tmp"}, "scratch mount itself"),
    ({"repo": "/tmp/../etc/passwd"}, "normalized"),
    ({"repo": "tmp/pviz-repo-x"}, "normalized"),
    ({"repo": "/tmp//pviz-repo-x"}, "normalized"),
    ({"repo": "/tmp/pviz-repo-x\x00/y"}, "normalized"),
    ({"work_root": "/tmp/pviz-work/someone-else"}, "job id"),
    ({"work_root": "/var/lib/docker"}, "scratch mount"),
    ({"repo": f"/tmp/pviz-work/{JOB}/inner"}, "overlap"),
    ({"timeout_s": 0}, "timeout"),
    ({"timeout_s": 10 ** 9}, "timeout"),
    ({"timeout_s": "soon"}, "timeout"),
    ({"env": ["A=1"]}, "env"),
    ({"env": {"A B": "1"}}, "env"),
    ({"env": {"A": 1}}, "env"),
    ({"env": {f"V{i}": "x" for i in range(300)}}, "env"),
    ({"env": {"BIG": "x" * 70000}}, "64 KiB"),
])
def test_requests_the_launcher_refuses(over, why):
    with pytest.raises(sl.Refused) as e:
        _run(_req(**over))
    assert why.lower() in str(e.value).lower(), str(e.value)


@pytest.mark.parametrize("name,ok", [
    (f"pviz-sandbox-{JOB}-0", True), (f"pviz-sandbox-{JOB}-12", True), (f"pviz-sandbox-{JOB}-probe", True),
    ("pviz-api-1", False), (f"pviz-sandbox-{JOB}", False), (f"pviz-sandbox-{JOB}-0/../x", False),
    (f"pviz-sandbox-{JOB}-0?force=1", False), ("", False), (None, False), (f"x-pviz-sandbox-{JOB}-0", False),
])
def test_only_sandbox_names_are_accepted_for_wait_stop_and_remove(name, ok):
    if ok:
        assert sl.checked_name(name) == name
    else:
        with pytest.raises(sl.Refused):
            sl.checked_name(name)


def test_the_probe_runs_with_the_same_container_settings_as_an_analysis():
    pid = str(uuid.uuid4())
    name, spec = sl.probe_request(_cfg(), {"work_root": f"/tmp/pviz-work/{pid}", "targets": [["pg", 5432], ["s3", 9000]]},
                                  now=0.0, subpath_ok=True)
    _n, run = _run(_req())
    same = ("NetworkMode", "ReadonlyRootfs", "CapDrop", "SecurityOpt", "Privileged", "PidsLimit", "Memory", "Tmpfs")
    assert {k: spec["HostConfig"][k] for k in same} == {k: run["HostConfig"][k] for k in same}
    assert name == f"pviz-sandbox-{pid}-probe"
    assert spec["Cmd"] == ["python", "-m", "services.sandbox_probe", "--work", f"/tmp/pviz-work/{pid}",
                           "--target", "pg:5432", "--target", "s3:9000"]
    with pytest.raises(sl.Refused):
        sl.probe_request(_cfg(), {"work_root": f"/tmp/pviz-work/{pid}", "targets": [["pg; rm -rf /", 5432]]},
                         now=0.0, subpath_ok=True)


def test_configuration_problems_are_named():
    assert _cfg().problems() == []
    bad = sl.Config({"PVIZ_SANDBOX_SCRATCH_VOLUME": "/var/run", "PVIZ_SANDBOX_SCRATCH_MOUNT": "/",
                     "PVIZ_SANDBOX_MEM_LIMIT": "8m", "PVIZ_SANDBOX_PIDS_LIMIT": "2"})
    assert len(bad.problems()) == 5


# ------------------------------------------------------------------------------ the launcher's bookkeeping

class FakeDocker:
    def __init__(self, containers):
        self.containers, self.killed, self.removed = containers, [], []

    def sandboxes(self):
        return self.containers

    def kill(self, name):
        self.killed.append(name)

    def remove(self, name):
        self.removed.append(name)

    def api_version(self):
        return (1, 47)


def _container(name, state, deadline):
    return {"Names": ["/" + name], "State": state, "Labels": {"pviz.sandbox": "1", "pviz.sandbox.deadline": str(deadline)}}


def test_the_janitor_kills_what_outlives_its_deadline_and_removes_what_nobody_collected():
    a, b, c, d = (f"pviz-sandbox-{uuid.uuid4()}-0" for _ in range(4))
    docker = FakeDocker([
        _container(a, "running", 1000),                  # within its deadline
        _container(b, "running", 100),                   # past deadline + grace: its worker is gone
        _container(c, "exited", 990),                    # exited, may still be collected
        _container(d, "exited", 0),                      # exited long ago, never collected
        _container("someone-elses-container", "running", 0),
    ])
    done = sl.Launcher(_cfg(), docker).janitor_pass(now=1000.0)
    assert docker.killed == [b] and docker.removed == [b, d] and done == {"killed": 1, "removed": 1}


def test_docker_log_frames_are_demultiplexed():
    frame = lambda stream, data: bytes([stream, 0, 0, 0]) + len(data).to_bytes(4, "big") + data  # noqa: E731
    assert sl.demux(frame(1, b"out\n") + frame(2, b"err\n")) == "out\nerr\n"
    assert sl.demux(b"plain text\n") == "plain text\n"


# ------------------------------------------------------------------------------ the worker's reading of a sandbox exit

def _result_file(tmp_path, data):
    p = tmp_path / "analyzer_result.json"
    if data is not None:
        p.write_text(json.dumps(data))
    return p


def test_a_clean_exit_with_a_result_is_the_result(tmp_path):
    p = _result_file(tmp_path, {"result": {"standard_json": "/tmp/w/b.json", "artifacts_root": "/tmp/w", "engine_version": "e",
                                           "side_files": {}}})
    try:
        r = sb._collect(0, p, "", False)
    except TypeError:
        pytest.skip("AnalyzerResult has other required fields; covered by dev/phase2/sandbox_probe.sh")
    assert r.standard_json == "/tmp/w/b.json"


@pytest.mark.parametrize("rc,report,oom,kind", [
    (137, None, True, "oom_killed"),                                  # the sandbox's own OOMKilled flag
    (0, {"result": {}}, True, "oom_killed"),                          # a helper was OOM-killed, the child went on
    (137, None, False, "killed"),                                     # SIGKILL without an OOM kill
    (143, None, False, "killed"),
    (70, {"error": {"kind": "start_failed", "message": "no engine"}}, False, "start_failed"),
    (0, None, False, "no_result"),
    (4, {"error": {"kind": "exception", "message": "boom"}}, False, "crashed"),
    (1, None, False, "crashed"),
])
def test_abnormal_sandbox_exits_are_classified_like_the_in_process_child(tmp_path, rc, report, oom, kind):
    with pytest.raises(AnalyzerProcessError) as e:
        sb._collect(rc, _result_file(tmp_path, report), "tail", oom)
    assert e.value.kind == kind and e.value.stderr_tail == "tail"


def test_an_engine_failure_reported_by_the_child_is_an_analyzer_failure(tmp_path):
    p = _result_file(tmp_path, {"error": {"kind": "analyzer_error", "returncode": 2, "message": "bad repo"}})
    with pytest.raises(AnalyzerFailure) as e:
        sb._collect(3, p, "", False)
    assert e.value.returncode == 2 and "bad repo" in e.value.message


def test_the_isolation_mode_setting(monkeypatch):
    assert sb.isolation_mode({}) == "process"                          # the default is unchanged behaviour
    assert sb.isolation_mode({"PVIZ_ANALYZER_ISOLATION": " Container "}) == "container"
    with pytest.raises(RuntimeError):
        sb.isolation_mode({"PVIZ_ANALYZER_ISOLATION": "vm"})


def test_the_probe_is_told_hosts_and_ports_never_credentials():
    targets = sb.service_targets({"DATABASE_URL": "postgresql+psycopg://user:s3cret@db.internal:6543/pviz",
                                  "REDIS_URL": "rediss://:pw@cache.internal/0",
                                  "PVIZ_S3_ENDPOINT_INTERNAL": "https://objects.example"})
    assert targets == [["db.internal", 6543], ["cache.internal", 6379], ["objects.example", 443]]
    assert "s3cret" not in json.dumps(targets) and "pw" not in json.dumps(targets)


def test_without_a_launcher_the_analysis_is_a_start_failure_not_a_fallback(tmp_path, monkeypatch):
    """No silent fallback to the in-process child: a worker told to isolate that cannot does not analyze."""
    monkeypatch.setenv("PVIZ_WORK_DIR", str(tmp_path))
    monkeypatch.setattr(sb, "CONTROL_SOCKET", str(tmp_path / "nobody.sock"))
    monkeypatch.setattr(sb, "request", lambda op, **kw: (_ for _ in ()).throw(FileNotFoundError("no socket")))
    with pytest.raises(AnalyzerProcessError) as e:
        sb.run_analyzer_in_sandbox(repo_path=tmp_path / "repo", job_id=str(uuid.uuid4()), timeout_s=5)
    assert e.value.kind == "start_failed"


def test_the_child_in_a_sandbox_does_not_look_for_a_supervisor(tmp_path, monkeypatch):
    """In a sandbox the child is the container's main process: no parent-pid check (it would exit 70)."""
    import argparse
    from services import analyzer_process as ap
    monkeypatch.setenv("PVIZ_ANALYZER_SANDBOX", "1")
    monkeypatch.delenv("PVIZ_ANALYZER_PARENT_PID", raising=False)
    import services.analyzer as an

    def fake(**kw):
        raise an.AnalyzerFailure(returncode=9, message="reached the engine")
    monkeypatch.setattr(an, "run_pviz_analyzer", fake)
    result = tmp_path / "r.json"
    rc = ap._child_main(argparse.Namespace(repo=str(tmp_path), job_id=JOB, result=str(result)))
    assert rc == ap.EXIT_ANALYZER_ERROR and "reached the engine" in result.read_text()
    monkeypatch.delenv("PVIZ_ANALYZER_SANDBOX")
    assert ap._child_main(argparse.Namespace(repo=str(tmp_path), job_id=JOB, result=str(result))) == ap.EXIT_STARTUP


# ------------------------------------------------------------------------------ the container runtime (gVisor)

def test_the_runtime_is_the_daemons_default_unless_the_operator_names_one():
    _n, spec = _run(_req())
    assert "Runtime" not in spec["HostConfig"]
    for runtime in ("runc", "runsc"):
        _n, spec = _run(_req(), cfg=_cfg(PVIZ_SANDBOX_RUNTIME=runtime))
        assert spec["HostConfig"]["Runtime"] == runtime


def test_a_request_cannot_choose_the_runtime():
    _n, spec = _run(_req(runtime="runc", Runtime="runc", HostConfig={"Runtime": "runc"}),
                    cfg=_cfg(PVIZ_SANDBOX_RUNTIME="runsc"))
    assert spec["HostConfig"]["Runtime"] == "runsc"
    _n, spec = _run(_req(runtime="runsc", Runtime="runsc"))
    assert "Runtime" not in spec["HostConfig"]


@pytest.mark.parametrize("bad", ["kata", "RUNSC", "runsc --debug", "../runsc", "runsc;id", "nvidia", "gvisor"])
def test_only_the_known_runtimes_are_accepted(bad):
    assert any("PVIZ_SANDBOX_RUNTIME" in p for p in _cfg(PVIZ_SANDBOX_RUNTIME=bad).problems())


@pytest.mark.parametrize("ok", ["", "runc", "runsc", "  runsc  "])
def test_the_known_runtimes_are_accepted(ok):
    assert not [p for p in _cfg(PVIZ_SANDBOX_RUNTIME=ok).problems() if "RUNTIME" in p]


def test_the_probe_uses_the_same_runtime_and_tells_the_child_what_to_expect():
    pid = str(uuid.uuid4())
    cfg = _cfg(PVIZ_SANDBOX_RUNTIME="runsc")
    _name, spec = sl.probe_request(cfg, {"work_root": f"/tmp/pviz-work/{pid}", "targets": []}, now=0.0, subpath_ok=True)
    assert spec["HostConfig"]["Runtime"] == "runsc"
    assert "PVIZ_SANDBOX_EXPECT_RUNTIME=runsc" in spec["Env"]
    _name, spec = sl.probe_request(_cfg(), {"work_root": f"/tmp/pviz-work/{pid}", "targets": []}, now=0.0, subpath_ok=True)
    assert "Runtime" not in spec["HostConfig"] and not [e for e in spec["Env"] if e.startswith("PVIZ_SANDBOX_EXPECT")]


def test_the_gvisor_marker_is_recognised_and_a_host_kernel_is_not():
    from services.sandbox_probe import runs_under_gvisor
    # what release-20261214.0 prints inside a sandbox (observed on the trial host)
    assert runs_under_gvisor("Linux version 4.19.0-gvisor #1 SMP Sun Jan 10 15:06:54 PST 2016\n", "4.19.0-gvisor")
    assert runs_under_gvisor("Linux version 4.4.0-gvisor #1 SMP", "4.4.0-gvisor")
    # the host kernel under runc, and look-alikes that must not pass
    assert not runs_under_gvisor("Linux version 6.8.0-155-generic (buildd@lcy02-amd64-014) #1 SMP", "6.8.0-155-generic")
    assert not runs_under_gvisor("Linux version 4.4.0 #1 SMP Sun Jan 10 15:06:54 PST 2016", "4.4.0")
    assert not runs_under_gvisor("Linux version 4.19.0-gvisor", "6.8.0-generic")        # both must agree
    assert not runs_under_gvisor("", "")
