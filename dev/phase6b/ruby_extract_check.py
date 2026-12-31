#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6b/ruby_extract_check.py - ENV-1: the engine's Ruby extractor works in this image.
Images built from a Windows (CRLF) working tree carry `#!/usr/bin/env ruby\r` in the Ruby
launcher, so Ruby analysis silently yields 0 Ruby nodes (Phase 6 §6.4; found on the former
legacy extractor, checked here for the engine's own extractor since P3). Release images must
come from a clean (LF) checkout. This check, run inside an image with --network none, fails on
such an image:
  * no launcher under /app/pviz_engine/tools/rubyextract/exe contains a CR byte (a CR in the
    shebang breaks the extractor). The engine's vendored lib/*.rb files are CRLF upstream
    (25 files, part of the engine digest; Ruby reads them fine): counted and reported, not failed;
  * the analyzer on a two-file Ruby fixture produces both Ruby files as nodes and at least
    one edge, with the Ruby language engine at full fidelity.
usage: ruby_extract_check.py [--out OUT_DIR]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "/app")
os.environ.setdefault("PVIZ_WORK_DIR", tempfile.mkdtemp(prefix="pviz-jobs-"))

USER_RB = '''require_relative "../../lib/greeter"
class User
  def initialize(name)
    @name = name
  end
  def greet
    Greeter.new.hello(@name)
  end
end
'''
GREETER_RB = '''class Greeter
  def hello(name)
    "hello #{name}"
  end
end
'''


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    results = []

    def check(name, ok, detail=None):
        results.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" {json.dumps(detail)}" if detail is not None else ""),
              flush=True)

    root = Path("/app/pviz_engine/tools/rubyextract")
    crlf_launchers = [str(p) for p in (root / "exe").rglob("*") if p.is_file() and b"\r" in p.read_bytes()]
    crlf_lib = [str(p) for p in (root / "lib").rglob("*") if p.is_file() and b"\r" in p.read_bytes()]
    check("ruby_launcher_has_no_crlf", not crlf_launchers,
          {"launchers_with_cr": len(crlf_launchers), "lib_files_with_cr_info": len(crlf_lib)})

    repo = Path(tempfile.mkdtemp(prefix="pviz-ruby-fixture-"))
    (repo / "app/models").mkdir(parents=True)
    (repo / "lib").mkdir()
    (repo / "app/models/user.rb").write_text(USER_RB)
    (repo / "lib/greeter.rb").write_text(GREETER_RB)
    from services.analyzer import job_work_root, run_pviz_analyzer
    job = "ruby-extract-check"
    try:
        result = run_pviz_analyzer(repo_path=repo, job_id=job)
        bundle = json.loads(Path(result.standard_json).read_text())
        nodes = json.dumps(bundle.get("nodes") or {})
        edges = bundle.get("edges") or []
        n_edges = len(edges) if hasattr(edges, "__len__") else 0
        check("ruby_nodes_and_edges", "user.rb" in nodes and "greeter.rb" in nodes and n_edges >= 1,
              {"nodes": len(bundle.get("nodes") or {}), "edges": n_edges})
        ruby = [r for r in ((bundle.get("meta") or {}).get("language_analysis") or [])
                if isinstance(r, dict) and r.get("language") == "ruby"]
        check("ruby_engine_full_fidelity", bool(ruby) and all(r.get("fidelity") == "full" and not r.get("degraded")
                                                                for r in ruby),
              [{k: r.get(k) for k in ("engine_used", "fidelity", "degraded")} for r in ruby])
    except Exception as e:  # noqa: BLE001
        check("ruby_nodes_and_edges", False, {"error": type(e).__name__})
    finally:
        shutil.rmtree(repo, ignore_errors=True)
        shutil.rmtree(job_work_root(job), ignore_errors=True)

    passed = sum(r["ok"] for r in results)
    verdict = "PASS" if passed == len(results) else "FAIL"
    if args.out:
        Path(args.out).mkdir(parents=True, exist_ok=True)
        Path(args.out, "ruby-extract-check.json").write_text(json.dumps(
            {"results": results, "passed": passed, "total": len(results), "verdict": verdict}, indent=2))
    print(f"RUBY_EXTRACT_CHECK={verdict} ({passed}/{len(results)})")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
