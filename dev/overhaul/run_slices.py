#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/overhaul/run_slices.py - dev/le01/website/slices.sh without bash: focused slices of each demo bundle (image, offline, capped).

    python dev/overhaul/run_slices.py IMAGE RUNS NAME...    (RUNS/NAME/slice-plan.json from slice_plans.py)
"""
import json
import subprocess
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent / "le01" / "website"
img, runs, names = sys.argv[1], Path(sys.argv[2]).resolve(), sys.argv[3:]
for n in names:
    rd = runs / n
    (rd / "slices").mkdir(exist_ok=True)
    plan = json.loads((rd / "slice-plan.json").read_text(encoding="utf-8"))["plan"]
    (rd / "slices" / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    with open(rd / "slices" / "console.log", "wb") as log:
        rc = subprocess.run(["docker", "run", "--rm", "--network", "none", "--memory", "1792m", "--memory-swap", "1792m", "--cpus", "2",
                             "-e", "PYTHONPATH=/app", "-v", f"{rd}:/b:ro", "-v", f"{rd / 'slices'}:/out", "-v", f"{TOOLS}:/tools:ro",
                             "--entrypoint", "python", "-w", "/app", img, "-B", "/tools/make_slices.py", "/b/bundle.json", "/out", "/out/plan.json"],
                            stdout=log, stderr=subprocess.STDOUT).returncode
    print(f"== {n} rc={rc}", flush=True)
