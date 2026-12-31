# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase2/sandbox_driver.py - runs INSIDE the worker container of dev/phase2/sandbox_probe.sh
(`docker compose exec -T worker python - < sandbox_driver.py [oom]`). Prints one SANDBOX_CHECK line per
check and exits 1 if any failed. Uses the worker's real code paths; nothing is mocked."""
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, "/app")
from services import analyzer_sandbox as sb  # noqa: E402
from services.analyzer import AnalyzerFailure, job_work_root  # noqa: E402
from services.analyzer_process import AnalyzerProcessError, AnalyzerStopped, run_analyzer_isolated  # noqa: E402
from services.sandbox_launcher import request  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(f"SANDBOX_CHECK {'PASS' if ok else 'FAIL'} {name}" + (f": {detail}" if detail and not ok else ""), flush=True)
    if not ok:
        FAILS.append(name)


def make_repo():
    repo = Path(tempfile.mkdtemp(prefix="pviz-repo-"))
    (repo / "app").mkdir()
    (repo / "app" / "__init__.py").write_text("")
    (repo / "app" / "core.py").write_text("def normalize(x):\n    return x.strip()\n")
    (repo / "app" / "service.py").write_text(
        "from app.core import normalize\n\n\ndef greet(name):\n    return 'hi ' + normalize(name)\n")
    (repo / "app" / "main.py").write_text(
        "from app.service import greet\n\n\ndef main():\n    print(greet(' x '))\n")
    os.chmod(repo, 0o755)
    return repo


def make_big_repo(files=6000, funcs=40):
    """A repository whose analysis takes long enough (and enough memory) to be stopped, to outlive a
    deadline and to exceed a small memory limit."""
    repo = Path(tempfile.mkdtemp(prefix="pviz-repo-"))
    for d in range(files // 100):
        pkg = repo / f"pkg{d:03d}"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("")
        for i in range(100):
            lines = [f"from pkg{(d + 1) % (files // 100):03d}.m{(i + 1) % 100:03d} import f0 as other", ""]
            for k in range(funcs):
                lines += [f"def f{k}(x):", f"    y = x + {k}",
                          f"    return f{(k + 1) % funcs}(y) if y % 7 else other(y)", ""]
            (pkg / f"m{i:03d}.py").write_text(chr(10).join(lines))
    os.chmod(repo, 0o755)
    return repo


def summary(result):
    b = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    edges = sorted((e["src"], e["dst"], e.get("kind") or "") for e in b.get("edges") or [])
    calls = sorted((e["caller_symbol"], e["callee_symbol"]) for e in (b.get("call_graph") or {}).get("edges") or [])
    return {"nodes": sorted(b.get("nodes") or {}), "edges": edges, "calls": calls,
            "health": (b.get("meta") or {}).get("analysis_health")}


def sandboxes():
    """Names of sandbox containers the launcher still knows (via a wait on each is not possible; ask ping only)."""
    return request({"op": "ping"}, timeout=10)


mode = sys.argv[1] if len(sys.argv) > 1 else "full"
check("PVIZ_ANALYZER_ISOLATION is container", sb.isolation_mode() == "container")

if mode == "oom":
    # The launcher of this run gives a sandbox so little memory that the engine cannot start in it.
    repo, jid = make_big_repo(), str(uuid.uuid4())
    try:
        sb.run_analyzer_in_sandbox(repo_path=repo, job_id=jid, timeout_s=900)
        check("an analysis over the sandbox's memory limit is reported as oom_killed", False, "it completed")
    except AnalyzerProcessError as e:
        check("an analysis over the sandbox's memory limit is reported as oom_killed", e.kind == "oom_killed",
              f"{e.kind}: {e.message}")
    except Exception as e:
        check("an analysis over the sandbox's memory limit is reported as oom_killed", False, repr(e))
    sys.exit(1 if FAILS else 0)

# 1. the exit criterion: the isolation self-test inside a sandbox
report = sb.run_isolation_probe()
check("isolation self-test inside a sandbox holds", bool(report.get("ok")),
      json.dumps([c for c in report.get("checks", []) if not c.get("ok")] or report.get("error"))[:600])
check("the self-test tried the worker's database, queue and storage",
      len(sb.service_targets()) >= 3 and any(c["check"].startswith("no target") and c["detail"]["tried"]
                                             for c in report.get("checks", [])), json.dumps(sb.service_targets()))

# 2. negative control: the same probe run in THIS (worker) container must fail, or it proves nothing
neg = Path(tempfile.mkdtemp(prefix="pviz-probe-neg-"))
args = [a for t in sb.service_targets() for a in ("--target", f"{t[0]}:{t[1]}")]
proc = subprocess.run([sys.executable, "-m", "services.sandbox_probe", "--work", str(neg), *args],
                      cwd="/app", capture_output=True, text=True)
try:
    neg_report = json.loads(proc.stdout)
except ValueError:
    neg_report = {"checks": []}
failed = {c["check"] for c in neg_report.get("checks", []) if not c["ok"]}
check("negative control: outside a sandbox the probe finds credentials in its environment",
      "own environment has no credential-like variable" in failed)
check("negative control: outside a sandbox the probe reaches the database, queue or storage",
      "no target (database, queue, storage) is reachable" in failed)

# 3. a real analysis in a sandbox equals the same analysis in the in-process child
repo = make_repo()
jid = str(uuid.uuid4())
t0 = time.monotonic()
try:
    res = sb.run_analyzer_in_sandbox(repo_path=repo, job_id=jid, timeout_s=600)
    sandboxed = summary(res)
    check("an analysis completes in a sandbox", sandboxed["health"] == "complete" and len(sandboxed["nodes"]) == 4,
          json.dumps(sandboxed)[:300])
    print(f"SANDBOX_INFO sandboxed analysis took {time.monotonic() - t0:.1f}s", flush=True)
except Exception as e:
    sandboxed = None
    check("an analysis completes in a sandbox", False, repr(e)[:500])
try:
    inproc = summary(run_analyzer_isolated(repo_path=repo, job_id=str(uuid.uuid4()), timeout_s=600))
    check("the sandboxed result equals the in-process result", sandboxed == inproc,
          json.dumps({"sandbox": sandboxed, "process": inproc})[:600])
except Exception as e:
    check("the sandboxed result equals the in-process result", False, repr(e)[:300])
check("the result files are where the worker expects them",
      sandboxed is not None and Path(res.standard_json).is_file()
      and str(Path(res.standard_json)).startswith(str(job_work_root(jid))))

# 4. cancel: the sandbox is killed and removed, from outside
big = make_big_repo()
jid2 = str(uuid.uuid4())
calls = {"n": 0}


def stop_soon():
    calls["n"] += 1
    return "canceled" if calls["n"] >= 2 else None


try:
    sb.run_analyzer_in_sandbox(repo_path=big, job_id=jid2, should_stop=stop_soon, timeout_s=600)
    check("a cancel stops the sandbox", False, "the analysis completed")
except AnalyzerStopped as s:
    gone = request({"op": "wait", "name": f"pviz-sandbox-{jid2}-0", "seconds": 0}, timeout=30)
    check("a cancel stops the sandbox", s.reason == "canceled" and gone.get("state") == "missing", json.dumps(gone))
except Exception as e:
    check("a cancel stops the sandbox", False, repr(e)[:300])

# 5. the launcher's own deadline: a sandbox whose worker went away is killed and removed by the janitor
jid3 = str(uuid.uuid4())
root3 = job_work_root(jid3)
root3.mkdir(parents=True, exist_ok=True)
r = request({"op": "run", "job_id": jid3, "attempt": 0, "repo": str(big), "work_root": str(root3),
             "timeout_s": 1, "env": sb.child_env(os.environ)}, timeout=60)
name3 = r.get("name", "")
end = time.monotonic() + 120
state = {}
while time.monotonic() < end:
    state = request({"op": "wait", "name": name3, "seconds": 5}, timeout=60)
    # The janitor kills, then removes. Between the two the container is "exited" (137): keep waiting for the
    # removal instead of reading that moment as the outcome (seen on a CI runner, 2026-11-13).
    if state.get("state") == "missing":
        break
    if state.get("state") != "running":
        time.sleep(1)
check("the launcher kills and removes a sandbox past its deadline with no worker asking",
      state.get("state") == "missing", json.dumps({k: v for k, v in state.items() if k != "log_tail"})[:200])

# 6. what the launcher refuses
def refused(req):
    r = request(req, timeout=30)
    return (not r.get("ok")) and bool(r.get("refused"))


base = {"op": "run", "job_id": str(uuid.uuid4()), "attempt": 0, "repo": str(repo), "timeout_s": 60, "env": {}}
ok_root = str(job_work_root(base["job_id"]))
check("refused: a repository path outside the scratch volume", refused({**base, "work_root": ok_root, "repo": "/etc"}))
check("refused: a path with ..", refused({**base, "work_root": ok_root, "repo": "/tmp/../etc"}))
check("refused: a work directory that is not the job's", refused({**base, "work_root": "/tmp/pviz-work/other"}))
check("refused: the scratch volume itself as the repository", refused({**base, "work_root": ok_root, "repo": "/tmp"}))
check("refused: a job id that is not a UUID", refused({**base, "work_root": ok_root, "job_id": "x; rm -rf /"}))
check("refused: an unknown operation", refused({"op": "exec", "cmd": ["sh"]}))
check("refused: a container name that is not a sandbox", refused({"op": "stop", "name": "pviz-hardening-probe-api-1"}))
check("refused: an unbounded time limit", refused({**base, "work_root": ok_root, "timeout_s": 10 ** 9}))
# extra keys (image, command, mounts, privileged) are ignored, not honoured: the sandbox still isolates
jid4 = str(uuid.uuid4())
root4 = job_work_root(jid4)
root4.mkdir(parents=True, exist_ok=True)
r = request({"op": "run", "job_id": jid4, "attempt": 0, "repo": str(repo), "work_root": str(root4), "timeout_s": 60,
             "env": {"LD_PRELOAD": "/tmp/x.so", "DATABASE_URL": "postgresql://leak", "AWS_SECRET_ACCESS_KEY": "leak",
                     "PVIZ_HARMLESS": "1"},
             "image": "alpine", "cmd": ["sh"], "privileged": True, "network": "host",
             "mounts": ["/var/run/docker.sock:/var/run/docker.sock"]}, timeout=60)
check("a request with extra keys is served with the launcher's own settings", bool(r.get("ok")), json.dumps(r)[:200])
print(f"SANDBOX_INSPECT {r.get('name', '')}", flush=True)       # the shell script inspects this container
time.sleep(2)

print("SANDBOX_DRIVER " + ("PASS" if not FAILS else f"FAIL ({len(FAILS)})"), flush=True)
sys.exit(1 if FAILS else 0)
