# SPDX-License-Identifier: AGPL-3.0-only
"""Analyze /src/<name> (read-only mount, copied without .git) and write the bundle, its side files and the
engine version to /out/<name>/. Runs inside the backend test image, offline:

    docker run --rm --network none --env-file tests/backend-test.envfile -e PYTHONDONTWRITEBYTECODE=1 \
        -v <clones>:/src:ro -v <out>:/out -v <repo>/tests/accuracy:/accuracy:ro -w /app \
        --entrypoint python <backend-test image> /accuracy/analyze_repo.py <name>
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "/app")
name = sys.argv[1]
work = Path(tempfile.mkdtemp())
os.environ["PVIZ_WORK_DIR"] = str(work / "work")
repo = work / name
shutil.copytree(f"/src/{name}", repo, ignore=shutil.ignore_patterns(".git"))

from services.analyzer import run_pviz_analyzer  # noqa: E402
from services.engine_identity import engine_version  # noqa: E402

res = run_pviz_analyzer(repo_path=repo, job_id=f"corpus-{name}")
out = Path("/out") / name
out.mkdir(parents=True, exist_ok=True)
shutil.copy2(res.standard_json, out / "bundle.json")
for p in res.side_files.values():
    if p:
        shutil.copy2(p, out / Path(p).name)
(out / "engine_version.txt").write_text(engine_version() + "\n", encoding="utf-8")
b = json.loads(Path(res.standard_json).read_text(encoding="utf-8"))
by_lang = {k: v for k, v in ((b["call_graph"]["summary"]).get("by_language") or {}).items() if v.get("call_sites_total")}
print("ANALYZED", name, b["meta"].get("analysis_health"), engine_version()[:16], json.dumps(by_lang))
