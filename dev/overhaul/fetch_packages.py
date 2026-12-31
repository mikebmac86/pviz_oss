#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/overhaul/fetch_packages.py - rebuild the committed L2 packs through the dependency-fetch sandbox (accuracy overhaul).

    python dev/overhaul/fetch_packages.py OUT_DIR [--only php|ruby|js|kotlin] [--write]

Steps:
  1. each ecosystem profile of pack_sources.json (composer, gem, npm, maven) is fetched with deploy/fetch/docker-compose.fetch.yml:
     the fetch container sits on an internal-only network behind the allowlist proxy, which for this run lets through that
     ecosystem's registry hosts only (deploy/fetch/profiles/<profile>.hosts). The fetchers download and unpack; none runs a
     package script, and each checks the artifact against what the registry itself states (fetchers/*.sh);
  2. two offline helpers (`--network none`): node's `http.METHODS`, and the class listings of the kotlin-stdlib jar and of
     the JDK's java.lang;
  3. the generators (build_*_pack.py) read the unpacked sources as text and write the packs; each pack gets the
     provenance of every artifact it came from (name, version, sha256, how it was verified).
Without --write the packs go to OUT_DIR/packs; with it they replace the committed ones in the engine tree.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
COMPOSE = ROOT / "deploy" / "fetch" / "docker-compose.fetch.yml"
ENGINE = ROOT / "backend" / "pviz_engine" / "saas_analyzer" / "analyzer"
NAME = re.compile(r"^[A-Za-z0-9@][A-Za-z0-9._/@:-]{0,100}$")
VERSION = re.compile(r"^[0-9][A-Za-z0-9._-]{0,40}$")
PACKS = {  # key -> committed pack path
    "php": ENGINE / "structural" / "packs" / "phpunit_api.json",
    "ruby": ENGINE / "ruby" / "ruby_test_api.json",
    "ruby_framework": ENGINE / "ruby" / "ruby_framework_api.json",
    "js": ENGINE / "ts" / "js_library_api.json",
    "kotlin": ENGINE / "kotlin" / "kotlin_default_imports.json",
    "laravel": ENGINE / "structural" / "packs" / "laravel_api.json",
}
SAFE = {"php": "composer", "laravel": "composer", "ruby": "gem", "js": "npm", "kotlin": "maven"}


def sh(cmd, env=None, check=True):
    r = subprocess.run(cmd, env=env, text=True, capture_output=True)
    if check and r.returncode != 0:
        raise SystemExit(f"command failed ({r.returncode}): {' '.join(map(str, cmd))[:200]}\n{(r.stderr or r.stdout)[-1200:]}")
    return r


def compose(env, *args, check=True):
    return sh(["docker", "compose", "-f", str(COMPOSE), *args], env=env, check=check)


def fetch_profile(group: dict, out: Path) -> None:
    prof = group["profile"]
    dest = out / prof
    dest.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, FETCH_PROFILE=prof, FETCH_IMAGE=group["image"], SRC_DIR=str(dest), OUT_DIR=str(dest))
    compose(env, "up", "-d", "proxy")
    try:
        for name, ver in group["items"]:
            if not NAME.match(name) or not VERSION.match(ver):
                raise SystemExit(f"refusing unvalidated package spec {name!r} {ver!r}")
            if any(row.get("name") == name and str(row.get("version", "")).lstrip("v") == ver.lstrip("v")
                   for row in provenance(out, prof)):
                print(f"  {prof}: {name} {ver} (already fetched)")
                continue
            print(f"  {prof}: {name} {ver}")
            r = compose(env, "run", "--rm", "pkgfetch", f"/fetchers/{group['script']}", name, ver, check=False)
            if r.returncode != 0:
                raise SystemExit(f"fetch of {name} {ver} failed:\n{(r.stderr or r.stdout)[-1500:]}")
    finally:
        compose(env, "down", "-v", check=False)


def offline(image: str, mounts: list, shell: str) -> str:
    cmd = ["docker", "run", "--rm", "--network", "none"]
    for m in mounts:
        cmd += ["-v", m]
    cmd += [image, "sh", "-c", shell]
    return sh(cmd).stdout


def mount(p: Path, ro=True) -> str:
    return f"{p}:/data{':ro' if ro else ''}"


def provenance(out: Path, prof: str, name: str = "") -> list:
    rows = []
    for f in sorted((out / prof).glob("*.provenance.json")):
        row = json.loads(f.read_text(encoding="utf-8"))
        if not name or row.get("name") == name:
            rows.append(row)
    return rows


def stamp(pack: Path, rows: list) -> None:
    data = json.loads(pack.read_text(encoding="utf-8"))
    data["provenance"] = {"built_by": "dev/overhaul/fetch_packages.py through deploy/fetch", "artifacts": rows}
    pack.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--only", choices=sorted(k for k in PACKS if k != "ruby_framework"))
    ap.add_argument("--write", action="store_true", help="replace the committed packs")
    ap.add_argument("--reuse", action="store_true", help="skip a profile whose artifacts are already in OUT_DIR")
    a = ap.parse_args()
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    spec = json.loads((HERE / "pack_sources.json").read_text(encoding="utf-8"))
    want = {SAFE[a.only]} if a.only else set(SAFE.values())
    if a.only == "js":
        want = {"npm"}
    for group in spec["fetch"]:
        if group["profile"] not in want:
            continue
        have = list((out / group["profile"]).glob("*.provenance.json")) if (out / group["profile"]).is_dir() else []
        if a.reuse and len(have) >= len(group["items"]):
            print(f"FETCH {group['profile']}: reuse {len(have)} artifacts")
            continue
        print(f"FETCH {group['profile']} (allowlist: {(ROOT / 'deploy/fetch/profiles' / (group['profile'] + '.hosts')).read_text().split()})")
        fetch_profile(group, out)
    packs_dir = out / "packs"
    packs_dir.mkdir(exist_ok=True)

    def target(key):
        return PACKS[key] if a.write else packs_dir / PACKS[key].name

    if not a.only or a.only == "php":
        sources = [f"v{v.split('.')[0]}={out / 'composer' / ('phpunit_phpunit-' + v)}" for n, v in
                   next(g for g in spec["fetch"] if g["profile"] == "composer")["items"] if n == "phpunit/phpunit"]
        test_libs = [(n, v) for n, v in next(g for g in spec["fetch"] if g["profile"] == "composer")["items"] if n in ("mockery/mockery", "ssddanbrown/asserthtml")]
        sources += [f"lib:{n}={out / 'composer' / (n.replace('/', '_') + '-' + v)}" for n, v in test_libs]
        sh([sys.executable, str(HERE / "build_php_test_pack.py"), str(target("php")), *sources])
        stamp(target("php"), provenance(out, "composer", "phpunit/phpunit") + [r for n, _v in test_libs for r in provenance(out, "composer", n)])
    if not a.only or a.only == "laravel":
        items = next(g for g in spec["fetch"] if g["profile"] == "composer")["items"]
        lv = [v for n, v in items if n == "laravel/framework"]
        cv = [v for n, v in items if n == "nesbot/carbon"]       # Laravel's date objects
        sh([sys.executable, str(HERE / "build_laravel_pack.py"), str(target("laravel")), str(out / "composer" / ("laravel_framework-" + lv[0])),
            *([str(out / "composer" / ("nesbot_carbon-" + cv[0]))] if cv else [])])
        stamp(target("laravel"), provenance(out, "composer", "laravel/framework") + provenance(out, "composer", "nesbot/carbon"))
    if not a.only or a.only == "ruby":
        sh([sys.executable, str(HERE / "build_ruby_test_pack.py"), str(target("ruby")), str(out / "gem")])
        stamp(target("ruby"), provenance(out, "gem"))
        sh([sys.executable, str(HERE / "build_ruby_framework_pack.py"), str(target("ruby_framework")), str(out / "gem")])
        stamp(target("ruby_framework"), provenance(out, "gem"))
    if not a.only or a.only == "js":
        node = spec["offline_images"]["node"]
        methods = offline(node, [], "node -p \"require('http').METHODS.map(m=>m.toLowerCase()).join(' ')+' | '+process.version\"")
        (out / "http-methods.txt").write_text(methods, encoding="utf-8")
        npm = out / "npm"
        # the generator globs `<pkg>-<version>` under its PKGS_DIR and reads `<dir>/package/...`
        sh([sys.executable, str(HERE / "build_js_library_pack.py"), str(target("js")), str(npm), str(out / "http-methods.txt")])
        stamp(target("js"), provenance(out, "npm"))
    if not a.only or a.only == "kotlin":
        maven = out / "maven"
        jar = next(maven.glob("kotlin-stdlib-*.jar"))
        jdk = spec["offline_images"]["jdk"]
        listing = offline(jdk, [mount(maven)], f"jar tf /data/{jar.name} | grep -E '^kotlin/([A-Za-z]+/)?[A-Za-z0-9_]+\\.class$' | sed 's/\\.class//'")
        (out / "kotlin-classes.txt").write_text(listing, encoding="utf-8")
        jl = offline(jdk, [], "jimage list --include 'regex:/java.base/java/lang/[A-Za-z0-9_]+\\.class' $JAVA_HOME/lib/modules "
                              "| grep -E '^\\s*java/lang/[A-Za-z0-9_]+\\.class' | sed 's/\\.class//;s/^ *//'")
        (out / "javalang-classes.txt").write_text(jl, encoding="utf-8")
        rows = provenance(out, "maven")
        sha = rows[0]["artifact_sha256"] if rows else ""
        sh([sys.executable, str(HERE / "build_kotlin_default_pack.py"), str(target("kotlin")), str(out / "kotlin-classes.txt"),
            str(out / "javalang-classes.txt"), sha])
        stamp(target("kotlin"), rows)
    print("FETCH_PACKAGES DONE ->", "committed packs" if a.write else packs_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
