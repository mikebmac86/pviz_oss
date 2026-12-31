#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase3/make_large_fixture.py - a large polyglot repository for the capacity check.

Runs INSIDE the backend image (--network none) and assembles, from sources the
image and the app repo already contain (nothing is downloaded):

  python/   selected pure-Python packages from site-packages
  go/       a subset of the Go standard library (/usr/local/go/src), testdata excluded
  ruby/     the Ruby standard library (/usr/lib/ruby/3.3.0)
  web/      the app frontend's TS/JS/TSX sources (mounted at /frontend, read-only)
  jvm/, rust/  the reference helper sources (Java, Kotlin, Rust)

Only source files are copied. Writes <out>/large-polyglot/ and
<out>/large-polyglot.manifest.json (files, lines and bytes per language, tree sha256).

usage: make_large_fixture.py <out-dir>
"""
from __future__ import annotations

import hashlib
import json
import shutil
import site
import sys
from pathlib import Path

PY_PACKAGES = ("sqlalchemy", "pydantic", "fastapi", "starlette", "rq", "redis", "httpx", "httpcore", "anyio",
               "alembic", "stripe", "jinja2", "click", "dateutil", "boto3", "s3transfer", "uvicorn")
GO_PACKAGES = ("net", "crypto", "encoding", "go", "text", "html", "image", "compress", "archive", "database",
               "context", "fmt", "io", "os", "sort", "strings", "strconv", "bufio", "bytes", "errors", "flag",
               "log", "math", "mime", "path", "regexp", "sync", "time", "unicode")
EXT = {".py": "python", ".go": "go", ".rb": "ruby", ".ts": "typescript", ".tsx": "typescript", ".js": "javascript",
       ".jsx": "javascript", ".mjs": "javascript", ".java": "java", ".kt": "kotlin", ".rs": "rust"}
SKIP_DIRS = {"testdata", "__pycache__", "node_modules", ".next", "public", "content", "build", "target", ".gradle"}


def copy_sources(src: Path, dst: Path, exts) -> None:
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src)
        if p.is_file() and p.suffix in exts and not (set(rel.parts[:-1]) & SKIP_DIRS) and not p.is_symlink():
            t = dst / rel
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, t)


def main() -> int:
    out = Path(sys.argv[1])
    root = out / "large-polyglot"
    if root.exists():
        shutil.rmtree(root)
    sp = Path(next(p for p in site.getsitepackages() if p.endswith("site-packages")))
    for pkg in PY_PACKAGES:
        if (sp / pkg).is_dir():
            copy_sources(sp / pkg, root / "python" / pkg, {".py"})
    for pkg in GO_PACKAGES:
        src = Path("/usr/local/go/src") / pkg
        if src.is_dir():
            copy_sources(src, root / "go" / pkg, {".go"})
        elif src.with_suffix("").is_dir():
            copy_sources(src, root / "go" / pkg, {".go"})
    copy_sources(Path("/usr/lib/ruby/3.3.0"), root / "ruby", {".rb"})
    for d in ("app", "components", "lib", "types", "hooks", "context", "utils"):
        if (Path("/frontend") / d).is_dir():
            copy_sources(Path("/frontend") / d, root / "web" / d, {".ts", ".tsx", ".js", ".jsx", ".mjs"})
    tools = Path("/app/pviz_engine/tools")
    copy_sources(tools / "javaparser_cli" / "src", root / "jvm" / "javaparser", {".java"})
    copy_sources(tools / "kotlinparser_cli" / "src", root / "jvm" / "kotlinparser", {".kt"})
    copy_sources(tools / "rustparser_cli", root / "rust" / "rustparser_cli", {".rs", ".toml"})
    (root / "README.md").write_text("Phase 3 capacity fixture (generated; see dev/phase3/make_large_fixture.py)\n")

    stats, h = {}, hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            data = p.read_bytes()
            h.update(f"{hashlib.sha256(data).hexdigest()}  {p.relative_to(root).as_posix()}\n".encode())
            lang = EXT.get(p.suffix, "other")
            s = stats.setdefault(lang, {"files": 0, "lines": 0, "bytes": 0})
            s["files"] += 1
            s["lines"] += data.count(b"\n")
            s["bytes"] += len(data)
    total = {k: sum(s[k] for s in stats.values()) for k in ("files", "lines", "bytes")}
    manifest = {"tree_sha256": h.hexdigest(), "total": total, "by_language": stats,
                "python_packages": [p for p in PY_PACKAGES if (sp / p).is_dir()], "go_packages": list(GO_PACKAGES)}
    (out / "large-polyglot.manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
