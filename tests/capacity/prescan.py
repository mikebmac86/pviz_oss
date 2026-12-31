# SPDX-License-Identifier: AGPL-3.0-only
"""Pre-scan a source tree with the API's own counter (services.repo_scan): files, SLOC, languages.
Runs inside the backend image: python prescan.py /src [OUT.json]. No network, read-only source."""
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, "/app")
from services.repo_scan import (_build_language_breakdown_from_cache, _count_sloc_parallel_cached,  # noqa: E402
                                _discover_all_code_files)

root = Path(sys.argv[1])
t = time.time()
eligible, other = _discover_all_code_files(root)
sloc = _count_sloc_parallel_cached(eligible + other)
out = {
    "eligible_files": len(eligible),
    "eligible_sloc": sum(int(sloc.get(p, 0)) for p in eligible),
    "other_code_files": len(other),
    "other_code_sloc": sum(int(sloc.get(p, 0)) for p in other),
    "language_breakdown_sloc": _build_language_breakdown_from_cache(eligible + other, sloc),
    "extensions_eligible": dict(Counter(p.suffix.lower() for p in eligible).most_common(15)),
    "all_files": sum(1 for p in root.rglob("*") if p.is_file() and ".git" not in p.parts),
    "prescan_seconds": round(time.time() - t, 1),
}
print(json.dumps(out))
if len(sys.argv) > 2:
    Path(sys.argv[2]).write_text(json.dumps(out, indent=2))
