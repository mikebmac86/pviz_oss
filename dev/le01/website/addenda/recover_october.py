# SPDX-License-Identifier: AGPL-3.0-only
"""Recover the October 2026 addenda evidence (the builders' --oct directory) from this repository's history.

usage:
  python3 -I recover_october.py --web REPO --out OCT [--commit 50737b7]

The October evidence was published as three download zips (fastapi, context, vscode) and committed in 50737b7
("demos, showcase: track the download zips"); the November refresh replaced them with zips of the current
analyzer, so the October ones are only in history. Each October zip has exactly the layout build_addenda.py reads
under OCT/<fastapi|context|vscode>/ (legacy/ and reference/ runs, AST truth, pins, recovery logs, slices).

One input was never in a zip: OCT/vscode/october-published-sizes.json, the sizes of the October legacy and
reference bundles. It is read back from the October vscode page's own table ("Bundle size readable / compressed
(MB)"), which printed them.

Writes OCT/<key>/... and OCT/RECOVERED.json (source commit, zip paths and their sha256). Standard library only.
"""
import argparse
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

SHOWCASES = "frontend/public/showcases"
ZIPS = {
    "fastapi": "2026-10-fastapi-progression-reference-addendum/fastapi-reference-addendum-evidence.zip",
    "context": "2026-10-repository-context-strategies-reference-findings/context-strategies-reference-findings.zip",
    "vscode": "2026-10-vscode-slicing-reference-addendum/vscode-reference-addendum-evidence.zip",
}
VSCODE_PAGE = "2026-10-vscode-slicing-reference-addendum/metrics.json"
SIZE_ROW = "Bundle size readable / compressed (MB)"


def git_show(repo: Path, commit: str, path: str) -> bytes:
    r = subprocess.run(["git", "-C", str(repo), "show", f"{commit}:{path}"], capture_output=True)
    if r.returncode != 0:
        sys.exit(f"git show {commit}:{path} failed: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


def published_sizes(page: dict) -> dict:
    """{legacy|reference: {readable_mb, compressed_mb}} from the October page's structure table."""
    for block in page.get("blocks") or ():
        if block.get("type") != "table" or "Legacy, nearest commit" not in (block.get("columns") or ()):
            continue
        cols = block["columns"]
        for row in block.get("rows") or ():
            if row and row[0] == SIZE_ROW:
                out = {}
                for key, col in (("legacy", "Legacy, nearest commit"), ("reference", "Reference, nearest commit")):
                    readable, compressed = (float(x.strip()) for x in str(row[cols.index(col)]).split("/"))
                    out[key] = {"readable_mb": readable, "compressed_mb": compressed}
                return out
    sys.exit(f"{VSCODE_PAGE}: no '{SIZE_ROW}' row in the structure table")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--web", required=True, type=Path, help="repository root")
    ap.add_argument("--out", required=True, type=Path, help="the OCT directory to write")
    ap.add_argument("--commit", default="50737b7", help="the commit that holds the October zips")
    a = ap.parse_args()
    manifest = {"commit": a.commit, "zips": {}}
    for key, rel in ZIPS.items():
        data = git_show(a.web, a.commit, f"{SHOWCASES}/{rel}")
        dest = a.out / key
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in z.namelist():
                target = (dest / name).resolve()
                if dest.resolve() not in target.parents:          # no entry may leave its directory
                    sys.exit(f"{rel}: unsafe entry {name}")
                if name.endswith("/"):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(name))
            manifest["zips"][key] = {"path": f"{SHOWCASES}/{rel}", "sha256": hashlib.sha256(data).hexdigest(),
                                     "entries": len(z.namelist())}
    page = json.loads(git_show(a.web, a.commit, f"{SHOWCASES}/{VSCODE_PAGE}"))
    sizes = published_sizes(page)
    (a.out / "vscode" / "october-published-sizes.json").write_text(json.dumps(sizes, indent=1) + "\n", encoding="utf-8")
    manifest["october_published_sizes"] = sizes
    (a.out / "RECOVERED.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
