#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/overhaul/run_demos.py - analyse the demo trees with the current backend image, as dev/le01/website/analyze.sh does.

    python dev/overhaul/run_demos.py IMAGE TREES_DIR RUNS_DIR [--only id,id] [--scratch DIR]

TREES_DIR/<owner>_<repo>/ (fetch_repos.py --pins) or TREES_DIR/pviz for the self-scan; RUNS_DIR/<id>/ gets bundle.json,
run.json, console.log, exit_code, image_id (what build_demos.py reads). Same container limits as the
worker and analyze.sh: no network, 1792m memory and swap, 2 CPUs, 5400 s. Sequential: one analysis at a time.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / "le01" / "website"
PINS = TOOLS / "inputs" / "pins.tsv"


def pins() -> dict:
    out = {}
    for line in PINS.read_text(encoding="utf-8").splitlines():
        cols = line.split("\t")
        if len(cols) >= 3:
            did, url = cols[0], cols[1]
            out[did] = "pviz" if url == "-" else url[len("https://github.com/"):].replace("/", "_")
    return out


def run_one(image: str, tree: Path, name: str, out: Path, scratch_root: Path, mem="1792m", cpus="2", tmo=5400) -> int:
    out.mkdir(parents=True, exist_ok=True)
    # scratch is a NAMED VOLUME on the Docker host's own disk, as the worker's /tmp is (deploy/docker-compose.readonly.yml); a bind mount of a
    # Windows / network folder makes the analyzer's many small-file reads several times slower. Removed after the run.
    scratch = "pviz-demo-scratch-" + "".join(c if c.isalnum() or c in "_.-" else "-" for c in name)[:60]
    subprocess.run(["docker", "volume", "create", scratch], capture_output=True)
    # the analyzer runs as a non-root user: open the volume's root to it (a fresh named volume is root-owned)
    subprocess.run(["docker", "run", "--rm", "-v", f"{scratch}:/s", "busybox:1.36", "chmod", "0777", "/s"], capture_output=True)
    cname = "le01-demo-" + "".join(c if c.isalnum() or c in "_.-" else "-" for c in name)[:50]
    cmd = ["docker", "run", "--rm", "--name", cname, "--network", "none", "--memory", mem, "--memory-swap", mem, "--cpus", cpus,
           "-e", "PYTHONPATH=/app", "-e", "PVIZ_WORK_DIR=/scratch/work",
           "-e", "PVIZ_TS_ORACLE=1",  # the lab measures with the TypeScript type-checker oracle on (2026-12-11)
           "-v", f"{scratch}:/scratch", "-v", f"{tree}:/src:ro", "-v", f"{TOOLS}:/tools:ro", "-v", f"{out}:/out",
           "--entrypoint", "python", "-w", "/app", image, "-B", "/tools/run_analysis.py", "/src", name, f"demo-{name}", "/out"]
    t = time.time()
    with open(out / "console.log", "wb") as log:
        try:
            rc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=tmo).returncode
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "kill", cname], capture_output=True)
            rc = 124
    subprocess.run(["docker", "volume", "rm", "-f", scratch], capture_output=True)
    (out / "exit_code").write_text(str(rc), encoding="utf-8")
    img = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", image], capture_output=True, text=True).stdout.strip()
    (out / "image_id").write_text(img, encoding="utf-8")
    (out / "image_ref").write_text(image, encoding="utf-8")
    print(f"analyze {name} rc={rc} {time.time() - t:.0f}s", flush=True)
    return rc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("trees", type=Path)
    ap.add_argument("runs", type=Path)
    ap.add_argument("--only", default="")
    ap.add_argument("--scratch", type=Path, default=Path.home() / "pviz-lab" / "demos" / "scratch")
    a = ap.parse_args()
    ids = pins()
    want = [i for i in ids if not a.only or i in a.only.split(",")]
    bad = 0
    for did in want:
        tree = (a.trees / ids[did]).resolve()
        if not tree.is_dir():
            print(f"missing tree for {did}: {tree}", flush=True)
            bad += 1
            continue
        if (a.runs / did / "exit_code").is_file() and (a.runs / did / "exit_code").read_text().strip() == "0" and (a.runs / did / "bundle.json").is_file():
            print(f"have {did}", flush=True)
            continue
        bad += run_one(a.image, tree, did, (a.runs / did).resolve(), a.scratch.resolve()) != 0
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
