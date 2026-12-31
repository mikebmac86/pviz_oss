# SPDX-License-Identifier: AGPL-3.0-only
"""dev/overhaul/measure_repo.py - run INSIDE a backend-test image: analyse one repository and summarise its call graph.

    docker run --rm --network none -v REPOS:/repos:ro -v OUT:/out -w /app --entrypoint python IMAGE /scripts/measure_repo.py NAME TAG

Writes /out/NAME.TAG.json: per language the status counts and the open (unresolved + ambiguous) calls by reason, plus the rows
of the reasons the accuracy overhaul added (for sampling). Used to compare an image before and after a pack on a repository
outside the corpus.
"""
import collections
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, "/app")
name, tag = sys.argv[1], sys.argv[2]
os.environ["PVIZ_WORK_DIR"] = f"/tmp/work-{name}-{tag}"
from services.analyzer import run_pviz_analyzer  # noqa: E402

res = run_pviz_analyzer(repo_path=Path("/repos") / name, job_id=f"m-{name}-{tag}")
cg = json.loads(Path(res.standard_json).read_text(encoding="utf-8"))["call_graph"]
d = cg["diagnostics"]
out = {"languages": {}, "new_reason_rows": []}
NEW = ("test_framework_api_call", "library_chain_api_call", "default_import_type_constructor_call", "magic_call_dispatch",
       "implicit_constructor_call", "implicit_default_constructor_call", "local_function_call")
for st in ("unresolved", "external", "ambiguous"):
    for r in d.get(st, []):
        lang = out["languages"].setdefault(r["language"], {"status": collections.Counter(), "open_reasons": collections.Counter()})
        lang["status"][st.upper()] += 1
        if st != "external":
            lang["open_reasons"][r["reason"]] += 1
        if any(r["reason"].endswith(n) for n in NEW):
            out["new_reason_rows"].append({k: r.get(k) for k in ("language", "caller_file", "line", "receiver", "callee_name", "reason")})
for e in cg["edges"]:
    lang = out["languages"].setdefault(e["language"], {"status": collections.Counter(), "open_reasons": collections.Counter()})
    n = int(e.get("call_site_count") or 1)
    lang["status"]["RESOLVED_INTERNAL"] += n
    if any(str(e.get("reason", "")).endswith(x) for x in NEW):
        out["new_reason_rows"].append({"language": e["language"], "caller_file": e["caller_file"], "lines": e.get("lines"),
                                       "callee_symbol": e.get("callee_symbol"), "reason": e.get("reason")})
for v in out["languages"].values():
    v["status"] = dict(v["status"])
    v["open_reasons"] = dict(v["open_reasons"].most_common(12))
Path(f"/out/{name}.{tag}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
print(name, tag, {k: v["status"] for k, v in out["languages"].items()})
