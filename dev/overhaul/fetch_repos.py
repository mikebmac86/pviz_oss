#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/overhaul/fetch_repos.py - the pinned demo repositories, fetched through the dependency-fetch sandbox.

    python dev/overhaul/fetch_repos.py OUT_DIR --pins dev/le01/website/inputs/pins.tsv

Fetches the repositories of pins.tsv (deploy/fetch, profile `git`: internal network, allowlist proxy to github.com only, hooks
off, .git removed). Each lands in OUT_DIR/git/<owner>_<name>/ with a provenance file that records the commit. Only the pinned
demo set is fetched: repositories outside the demo set and the corpus are not brought in (accuracy workflow: rotate to new
repositories only once changes stop carrying over to the current ones).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMPOSE = HERE.parent.parent / "deploy" / "fetch" / "docker-compose.fetch.yml"
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REF = re.compile(r"^[A-Za-z0-9_./-]+$")


def compose(env, *args):
    return subprocess.run(["docker", "compose", "-f", str(COMPOSE), *args], env=env, text=True, capture_output=True)


def main() -> int:
    out = Path(sys.argv[1]).resolve() / "git"
    out.mkdir(parents=True, exist_ok=True)
    spec = {"image": "alpine/git@sha256:16ad8e788e1d3b0c30f18da8dde5c0ace3b187445a62d8af893b003ca1e70592", "repos": []}
    if "--pins" not in sys.argv:
        raise SystemExit("usage: fetch_repos.py OUT_DIR --pins pins.tsv")
    if True:
        # the demo pins: id, URL, commit, date (the `pviz` row has no URL and is this repository's own tree)
        spec["repos"] = []
        for line in Path(sys.argv[sys.argv.index("--pins") + 1]).read_text(encoding="utf-8").splitlines():
            cols = line.split("	")
            if len(cols) >= 3 and cols[1].startswith("https://github.com/"):
                spec["repos"].append([cols[1][len("https://github.com/"):], cols[2]])
    env = dict(os.environ, FETCH_PROFILE="git", FETCH_IMAGE=spec["image"], SRC_DIR=str(out), OUT_DIR=str(out))
    compose(env, "up", "-d", "proxy")
    try:
        for repo, ref in spec["repos"]:
            if not REPO.match(repo) or not REF.match(ref):
                raise SystemExit(f"refusing unvalidated spec {repo!r} {ref!r}")
            if (out / repo.replace("/", "_")).is_dir():
                print(f"  have {repo}")
                continue
            print(f"  fetch {repo} {ref}")
            r = compose(env, "run", "--rm", "pkgfetch", "/fetchers/git.sh", repo, ref)
            if r.returncode != 0:
                print(f"    FAILED: {(r.stderr or r.stdout)[-400:]}")
    finally:
        compose(env, "down", "-v")
    for f in sorted(out.glob("*.provenance.json")):
        j = json.loads(f.read_text(encoding="utf-8"))
        print(f"  {j['name']} @ {j['commit'][:10]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
