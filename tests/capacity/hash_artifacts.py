# SPDX-License-Identifier: AGPL-3.0-only
"""Digests of every intermediate artifact a capacity run leaves in its scratch directory
(ENGINE-EFFICIENCY-01). Standard library only; run in its own container, never in the measured one.

usage: python hash_artifacts.py WORK_DIR OUT_JSON

For every file under WORK_DIR: size and raw SHA-256. For every JSON file additionally a normalized
digest (compare_bundles.py's run-specific keys removed, keys sorted), so a byte difference caused only
by a timestamp can be told apart from a content difference. Paths are recorded relative to WORK_DIR.
"""
import hashlib
import json
import sys
from pathlib import Path

VOLATILE = {"generated_at", "created_utc", "job_id", "bundle_path"}
# norm_t additionally drops time-like keys and ISO timestamps (intermediate artifacts carry build times
# under many names); the dropped key names are recorded, so a difference hidden by norm_t stays visible.
TIME_KEYS = {"created", "created_at", "generated", "generated_utc", "built_at", "built_utc", "timestamp", "ts",
             "started", "started_at", "finished", "finished_at", "elapsed", "duration"}
TIME_SUFFIXES = ("_utc", "_ms", "_at", "_seconds", "_elapsed")
ISO = __import__("re").compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")


def norm(x):
    if isinstance(x, dict):
        return {k: norm(v) for k, v in x.items() if k not in VOLATILE}
    if isinstance(x, list):
        return [norm(v) for v in x]
    return x


def norm_t(x, dropped):
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if k in VOLATILE or k in TIME_KEYS or (isinstance(k, str) and k.endswith(TIME_SUFFIXES)):
                dropped.add(k)
                continue
            out[k] = norm_t(v, dropped)
        return out
    if isinstance(x, list):
        return [norm_t(v, dropped) for v in x]
    if isinstance(x, str) and ISO.match(x):
        dropped.add("<iso-timestamp value>")
        return "<ts>"
    return x


def raw_sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    root, out = Path(sys.argv[1]), Path(sys.argv[2])
    files = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        rec = {"bytes": p.stat().st_size, "sha256": raw_sha(p)}
        if p.suffix == ".json":
            try:
                obj = json.loads(p.read_bytes())
                rec["norm"] = hashlib.sha256(json.dumps(norm(obj), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                dropped = set()
                rec["norm_t"] = hashlib.sha256(json.dumps(norm_t(obj, dropped), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                rec["norm_t_dropped"] = sorted(dropped)
            except (ValueError, UnicodeDecodeError) as e:
                rec["norm_error"] = type(e).__name__
        files[str(p.relative_to(root))] = rec
    out.write_text(json.dumps({"root": str(root), "count": len(files), "files": files}, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
