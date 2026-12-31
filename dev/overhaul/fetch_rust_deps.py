#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/overhaul/fetch_rust_deps.py - lab driver for the dependency-fetch sandbox (accuracy overhaul phase 2, Rust).

    python dev/overhaul/fetch_rust_deps.py REPO_DIR OUT_DIR --image pviz-js/backend:TAG [--verify-deterministic]

Steps (each timed; nothing outside containers):
  1. the repository's own dependency map (analyzer/dependency_map.py, read from text): a Cargo.lock is required, so
     only locked versions are ever fetched;
  2. deploy/fetch/docker-compose.fetch.yml: `cargo vendor --locked` behind the egress allowlist proxy, in a sandbox
     with no route out (cargo verifies every archive against the lock file's checksum);
  3. the packs: the engine image's own parser reads the vendored SOURCES with no network (`std_pack.py build-deps`);
  4. with --verify-deterministic, step 3 runs twice and the packs must be byte-identical.

OUT_DIR gets `vendor/` (crate sources) and `packs/` (`<crate>@<version>.json.gz`); analyse with
`-e PVIZ_RUST_DEP_PACKS=/deps/packs -v OUT_DIR/packs:/deps/packs:ro`. The packs are keyed by crate and version, so
OUT_DIR is a warm cache: a crate already vendored under the same name and version is not fetched again by a later run
that reuses it (copy `vendor/` entries between OUT_DIRs, or point several repositories at one).
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMPOSE = HERE.parent.parent / "deploy" / "fetch" / "docker-compose.fetch.yml"
CLI = "/app/pviz_engine/tools/rustparser_cli/target/release/rustparser_cli"
STD_PACK = "/opt/pviz-ref/packs/rust-std.json.gz"


def run(cmd, **kw):
    return subprocess.run(cmd, check=False, text=True, capture_output=True, **kw)


def timed(label, fn):
    t = time.time()
    out = fn()
    print(f"  {label}: {time.time() - t:.1f}s")
    return out


def pack_digests(packs: Path) -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(packs.glob("*.json.gz"))}


def build_packs(image: str, out: Path, engine_src: str = "") -> None:
    # the digest check compares the DECOMPRESSED packs (gzip headers carry a time), see content_digests
    mount = ["-v", f"{engine_src}:/app/pviz_engine/saas_analyzer:ro"] if engine_src else []
    cmd = ["docker", "run", "--rm", "--network", "none", "-v", f"{out}:/deps", *mount,
           "-w", "/app/pviz_engine/saas_analyzer", "--entrypoint", "python", image, "-B",
           "analyzer/rust/std_pack.py", "build-deps", "/deps/vendor", STD_PACK, "/deps/packs", CLI]
    r = run(cmd)
    print("   ", (r.stdout or r.stderr).strip().splitlines()[-1] if (r.stdout or r.stderr).strip() else "")
    if r.returncode != 0:
        raise SystemExit(f"pack build failed: {(r.stderr or r.stdout)[-400:]}")


def verify_lock_checksums(repo: Path, vendor: Path) -> tuple:
    """Independent of cargo: every vendored crate's archive checksum (`.cargo-checksum.json` "package") must equal
    the one the repository's Cargo.lock pins. Returns (checked, mismatches)."""
    import json
    import tomllib
    lock = tomllib.loads((repo / "Cargo.lock").read_text(encoding="utf-8"))
    pinned = {(p["name"], p["version"]): p.get("checksum") for p in lock.get("package", []) if p.get("source")}
    checked, bad = 0, []
    for d in sorted(vendor.iterdir()):
        sidecar = d / ".cargo-checksum.json"
        if not sidecar.is_file():
            continue
        pkg = json.loads(sidecar.read_text(encoding="utf-8")).get("package")
        name, _, version = d.name.rpartition("-")
        # a directory is `<name>-<version>`; names may contain '-', versions never start with a letter
        parts = d.name.split("-")
        for i in range(len(parts), 0, -1):
            cand_name, cand_ver = "-".join(parts[:i]), "-".join(parts[i:])
            if (cand_name, cand_ver) in pinned:
                name, version = cand_name, cand_ver
                break
        want = pinned.get((name, version))
        checked += 1
        if not want or not pkg or want != pkg:
            bad.append(d.name)
    return checked, bad


def content_digests(packs: Path) -> dict:
    import gzip
    return {p.name: hashlib.sha256(gzip.open(p).read()).hexdigest() for p in sorted(packs.glob("*.json.gz"))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--image", required=True, help="the engine image (its parser and std pack build the packs)")
    ap.add_argument("--verify-deterministic", action="store_true")
    ap.add_argument("--engine-src", default="", help="mount this analyzer source over the image's (lab: a build not yet in an image)")
    a = ap.parse_args()
    repo, out = a.repo.resolve(), a.out.resolve()
    if not (repo / "Cargo.lock").is_file():
        print("no Cargo.lock: nothing to fetch (only locked versions are ever fetched)")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    if (out / "vendor").exists():
        shutil.rmtree(out / "vendor")
    print(f"FETCH_RUST_DEPS {repo.name}")
    env = dict(os.environ, SRC_DIR=str(repo), OUT_DIR=str(out))

    def fetch():
        r = subprocess.run(["docker", "compose", "-f", str(COMPOSE), "run", "--rm", "fetch"], env=env, text=True,
                           capture_output=True)
        subprocess.run(["docker", "compose", "-f", str(COMPOSE), "down", "-v"], env=env, capture_output=True)
        if r.returncode != 0:
            raise SystemExit(f"fetch failed:\n{(r.stderr or r.stdout)[-800:]}")
    timed("cargo vendor --locked through the allowlist proxy", fetch)
    crates = [d for d in (out / "vendor").iterdir() if d.is_dir()]
    print(f"    {len(crates)} crates vendored")
    checked, bad = verify_lock_checksums(repo, out / "vendor")
    print(f"    lock checksums: {checked - len(bad)}/{checked} match" + (f" -- MISMATCH {bad[:5]}" if bad else ""))
    if bad or checked != len(crates):
        return 1
    if (out / "packs").exists():
        shutil.rmtree(out / "packs")
    timed("signature packs (no network)", lambda: build_packs(a.image, out, a.engine_src))
    first = content_digests(out / "packs")
    print(f"    {len(first)} packs, {sum(p.stat().st_size for p in (out / 'packs').glob('*.json.gz')) // 1024} KB")
    if a.verify_deterministic:
        shutil.rmtree(out / "packs")
        build_packs(a.image, out, a.engine_src)
        second = content_digests(out / "packs")
        same = first == second
        print(f"    deterministic: {'yes' if same else 'NO'}")
        if not same:
            return 1
    print("FETCH_RUST_DEPS PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
