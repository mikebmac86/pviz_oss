#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/baseline/make_fixtures.py - build the Phase 0 baseline corpora.

Creates, under <out>/src/<name>/ (plain trees) and <out>/git/<name>.git (bare
repos with a single deterministic commit on `main`):

  polyglot-mini      hand-written 7-language repo with cross-file edges
  sentinel           copy of the reference self-validation sentinel corpus
                     (read-only source: /workspace/pviz-reference)
  pviz-app-snapshot  `git archive HEAD` of this application (backend/ and
                     frontend/), with every .env* file excluded

Deterministic: fixed commit identity/dates. Writes a manifest with per-file
sha256 so later phases can prove they analyzed identical input.
Stdlib + git only; run with `python3 -I`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import io
from pathlib import Path

APP_REPO = Path("/workspace/pviz-generator")
SENTINEL = Path("/workspace/pviz-reference/backend/tools/self_validation/sentinel_corpus")

GIT_ENV = {
    "GIT_AUTHOR_NAME": "pviz-phase0", "GIT_AUTHOR_EMAIL": "phase0@pviz-local.invalid",
    "GIT_COMMITTER_NAME": "pviz-phase0", "GIT_COMMITTER_EMAIL": "phase0@pviz-local.invalid",
    "GIT_AUTHOR_DATE": "2026-10-25T00:00:00Z", "GIT_COMMITTER_DATE": "2026-10-25T00:00:00Z",
    "GIT_CONFIG_NOSYSTEM": "1", "HOME": "/nonexistent", "GIT_TERMINAL_PROMPT": "0",
}

POLYGLOT = {
    "README.md": "# polyglot-mini\nPhase 0 baseline fixture with cross-file edges in 7 languages.\n",
    # Python
    "py/app/__init__.py": "",
    "py/app/core.py": (
        "def normalize(value: str) -> str:\n"
        "    return value.strip().lower()\n\n\n"
        "class Store:\n"
        "    def __init__(self):\n"
        "        self.items = {}\n\n"
        "    def put(self, key, value):\n"
        "        self.items[normalize(key)] = value\n"
    ),
    "py/app/service.py": (
        "from app.core import Store, normalize\n\n\n"
        "class Service:\n"
        "    def __init__(self):\n"
        "        self.store = Store()\n\n"
        "    def register(self, name: str) -> str:\n"
        "        key = normalize(name)\n"
        "        self.store.put(key, True)\n"
        "        return key\n"
    ),
    "py/app/main.py": (
        "from app.service import Service\n\n\n"
        "def main() -> None:\n"
        "    print(Service().register(' Demo '))\n\n\n"
        "if __name__ == '__main__':\n"
        "    main()\n"
    ),
    "py/tests/test_service.py": (
        "from app.service import Service\n\n\n"
        "def test_register():\n"
        "    assert Service().register(' X ') == 'x'\n"
    ),
    # TypeScript
    "web/package.json": '{"name": "web", "version": "1.0.0", "private": true}\n',
    "web/tsconfig.json": '{"compilerOptions": {"strict": true, "module": "esnext", "target": "es2020"}}\n',
    "web/src/format.ts": "export function formatName(name: string): string {\n  return name.trim().toUpperCase();\n}\n",
    "web/src/client.ts": (
        "import { formatName } from './format';\n\n"
        "export class Client {\n  greet(name: string): string {\n    return `hi ${formatName(name)}`;\n  }\n}\n"
    ),
    "web/src/index.ts": "import { Client } from './client';\n\nconsole.log(new Client().greet('demo'));\n",
    # Go
    "go/go.mod": "module example.invalid/mini\n\ngo 1.22\n",
    "go/calc/calc.go": "package calc\n\n// Double returns twice n.\nfunc Double(n int) int { return n * 2 }\n",
    "go/report/report.go": (
        "package report\n\nimport (\n\t\"fmt\"\n\n\t\"example.invalid/mini/calc\"\n)\n\n"
        "// Line renders a value.\nfunc Line(n int) string { return fmt.Sprintf(\"%d\", calc.Double(n)) }\n"
    ),
    "go/cmd/mini/main.go": (
        "package main\n\nimport (\n\t\"fmt\"\n\n\t\"example.invalid/mini/report\"\n)\n\n"
        "func main() { fmt.Println(report.Line(21)) }\n"
    ),
    # Java
    "java/src/main/java/com/example/Greeter.java": (
        "package com.example;\n\npublic class Greeter {\n"
        "    public String greet(String name) { return \"hi \" + name; }\n}\n"
    ),
    "java/src/main/java/com/example/App.java": (
        "package com.example;\n\npublic class App {\n"
        "    public static void main(String[] args) {\n"
        "        System.out.println(new Greeter().greet(\"demo\"));\n    }\n}\n"
    ),
    # Kotlin
    "kotlin/src/main/kotlin/com/example/Repo.kt": (
        "package com.example\n\nclass Repo {\n    fun load(id: Int): String = \"item-$id\"\n}\n"
    ),
    "kotlin/src/main/kotlin/com/example/Main.kt": (
        "package com.example\n\nfun main() {\n    println(Repo().load(1))\n}\n"
    ),
    # Rust
    "rust/Cargo.toml": "[package]\nname = \"mini\"\nversion = \"0.1.0\"\nedition = \"2021\"\n",
    "rust/src/util.rs": "pub fn double(n: i32) -> i32 {\n    n * 2\n}\n",
    "rust/src/main.rs": "mod util;\n\nuse util::double;\n\nfn main() {\n    println!(\"{}\", double(21));\n}\n",
    # Ruby
    "ruby/lib/mini/greeter.rb": (
        "module Mini\n  class Greeter\n    def greet(name)\n      \"hi #{name}\"\n    end\n  end\nend\n"
    ),
    "ruby/lib/mini.rb": "require_relative 'mini/greeter'\n\nputs Mini::Greeter.new.greet('demo')\n",
}


def run(cmd, cwd=None):
    subprocess.run(cmd, cwd=cwd, check=True, env=GIT_ENV, capture_output=True, text=True)


def write_polyglot(dst: Path) -> None:
    for rel, text in POLYGLOT.items():
        p = dst / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def write_sentinel(dst: Path) -> None:
    shutil.copytree(SENTINEL, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def write_app_snapshot(dst: Path) -> str:
    """Committed HEAD of backend/ + frontend/; every .env* path excluded."""
    head = subprocess.run(["git", "-C", str(APP_REPO), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()
    data = subprocess.run(
        ["git", "-C", str(APP_REPO), "archive", "--format=tar", head, "--",
         "backend", "frontend",
         ":(exclude,glob)**/.env", ":(exclude,glob)**/.env.*", ":(exclude,glob)**/*.env",
         ":(exclude,glob)**/env.*",
         # static showcase assets / blog content: large, not analyzable source
         ":(exclude)frontend/public", ":(exclude)frontend/content"],
        check=True, capture_output=True).stdout
    dst.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        tf.extractall(dst, filter="data")
    leaked = [str(p) for p in dst.rglob("*") if p.name.startswith(".env") or p.name.endswith(".env")]
    if leaked:
        raise SystemExit(f"refusing: env files present in snapshot: {leaked}")
    return head


def make_bare(src: Path, bare: Path) -> str:
    work = bare.with_suffix(".work")
    shutil.copytree(src, work)
    run(["git", "init", "-q", "-b", "main"], cwd=work)
    run(["git", "add", "-A"], cwd=work)
    run(["git", "commit", "-q", "-m", f"phase0 fixture {src.name}"], cwd=work)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=work, check=True,
                         capture_output=True, text=True, env=GIT_ENV).stdout.strip()
    run(["git", "clone", "-q", "--bare", str(work), str(bare)])
    shutil.rmtree(work)
    return sha


def manifest(src: Path) -> dict:
    files = {}
    for p in sorted(x for x in src.rglob("*") if x.is_file()):
        files[p.relative_to(src).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    by_ext: dict = {}
    for rel in files:
        ext = Path(rel).suffix.lower() or "<none>"
        by_ext[ext] = by_ext.get(ext, 0) + 1
    tree = hashlib.sha256("".join(f"{k}\0{v}\n" for k, v in files.items()).encode()).hexdigest()
    return {"file_count": len(files), "tree_sha256": tree,
            "by_extension": dict(sorted(by_ext.items(), key=lambda kv: -kv[1])), "files": files}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out)
    src_root, git_root = out / "src", out / "git"
    if src_root.exists() or git_root.exists():
        raise SystemExit(f"refusing to overwrite existing fixtures under {out}")
    src_root.mkdir(parents=True)
    git_root.mkdir(parents=True)

    result = {}
    builders = {
        "polyglot-mini": lambda d: (write_polyglot(d), None)[1],
        "sentinel": lambda d: (write_sentinel(d), None)[1],
        "pviz-app-snapshot": write_app_snapshot,
    }
    for name, build in builders.items():
        d = src_root / name
        if name == "polyglot-mini":
            d.mkdir()
        origin = build(d)
        commit = make_bare(d, git_root / f"{name}.git")
        m = manifest(d)
        result[name] = {"origin_commit": origin, "fixture_commit": commit,
                        "clone_url": f"file:///fixtures/git/{name}.git", **m}
        print(f"{name}: files={m['file_count']} tree={m['tree_sha256'][:12]} commit={commit[:12]}")

    (out / "fixtures-manifest.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
