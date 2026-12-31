#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/trace/go_helper_coverage.sh - line coverage of the Go extractor (backend/pviz_engine/tools/goextract)
# under the engine suite.
#
# The trace matrix measures Python only; the extractors are separate programs. Go can instrument a binary
# (`go build -cover`, Go 1.20+): this script builds such a goextract in the toolchain image the Dockerfile
# uses, puts it in place of the image's helper behind a wrapper that sets GOCOVERDIR, runs the engine suite
# and reports statement coverage per file and the functions never called.
#
# usage: go_helper_coverage.sh BACKEND_TEST_IMAGE OUT_DIR [pytest args, default: /tests/engine -q]
#   BACKEND_TEST_IMAGE  the test image of tests/run_engine_tests.sh (pviz-p1/backend-test:<tag>)
#   OUT_DIR             receives go-helper-coverage.txt (summary), func.txt, cover.txt, pytest.log
#
# The tests that check the helper binary's identity fail with the swapped binary; they are deselected.
# Needs Docker and network access for the golang image (pinned to the Dockerfile's digest).
set -euo pipefail
IMG=$1
# `pwd -W` (Git Bash on Windows) gives the path form Docker and Python accept there
OUT=$(mkdir -p "$2" && cd "$2" && (pwd -W 2>/dev/null || pwd))
shift 2
REPO=$(cd "$(dirname "$0")/../.." && (pwd -W 2>/dev/null || pwd))
GO_IMAGE=$(sed -n 's/^FROM \(golang:[^ ]*\) AS engine_goextract_build.*/\1/p' "$REPO/backend/Dockerfile")
[ -n "$GO_IMAGE" ] || { echo "could not read the golang image from backend/Dockerfile" >&2; exit 2; }
rm -rf "$OUT/bin" "$OUT/data"; mkdir -p "$OUT/bin" "$OUT/data" "$OUT/engine-out"
chmod 0777 "$OUT/data" "$OUT/engine-out" 2>/dev/null || true

docker run --rm -v "$REPO/backend/pviz_engine/tools/goextract:/src:ro" -v "$OUT/bin:/out" -w /src "$GO_IMAGE" \
  sh -c 'go build -cover -o /out/goextract.cover *.go'
printf '#!/bin/sh\nGOCOVERDIR=/gocov/data exec /gocov/bin/goextract.cover "$@"\n' > "$OUT/bin/goextract"
chmod 0755 "$OUT/bin/goextract"

set +e
docker run --rm --network none --env-file "$REPO/tests/backend-test.envfile" \
  -e PYTHONDONTWRITEBYTECODE=1 -e PYTEST_ADDOPTS="-p no:cacheprovider" -e PVIZ_ENGINE_OUT=/out -e PVIZ_ENGINE_GOLDEN_WRITE=0 \
  -v "$REPO/tests:/tests:ro" -v "$OUT/engine-out:/out" -v "$OUT:/gocov" \
  -v "$OUT/bin/goextract:/app/pviz_engine/tools/goextract/goextract:ro" \
  -w /app --entrypoint python "$IMG" -m pytest "${@:-/tests/engine}" -q \
  -k "not test_worker_guards_pass_without_selection_settings and not test_analyzer_preflight_passes" > "$OUT/pytest.log" 2>&1
echo "engine suite rc=$? ($(tail -1 "$OUT/pytest.log"))"
set -e

docker run --rm -v "$REPO/backend/pviz_engine/tools/goextract:/src:ro" -v "$OUT:/gocov" -w /src "$GO_IMAGE" sh -c '
  go tool covdata textfmt -i=/gocov/data -o /gocov/cover.txt && go tool cover -func=/gocov/cover.txt > /gocov/func.txt'

PYTHON=python3; "$PYTHON" -c "" 2>/dev/null || PYTHON=python
"$PYTHON" - "$OUT" <<'PY'
import re, sys
from collections import defaultdict
out = sys.argv[1]
st = defaultdict(lambda: [0, 0])
for line in open(out + "/cover.txt", encoding="utf-8"):
    m = re.match(r"(.+?):\d+\.\d+,\d+\.\d+ (\d+) (\d+)", line)
    if m:
        f, n = m.group(1).rsplit("/", 1)[-1], int(m.group(2))
        st[f][0] += n
        st[f][1] += n if int(m.group(3)) > 0 else 0
rows = [l.split() for l in open(out + "/func.txt", encoding="utf-8") if l.strip() and not l.startswith("total")]
never = sorted((r[0].rsplit("/", 1)[-1].rstrip(":"), r[1]) for r in rows if r[-1] == "0.0%")
tot = [sum(v[0] for v in st.values()), sum(v[1] for v in st.values())]
lines = [f"Go extractor (goextract): {tot[1]:,} of {tot[0]:,} statements executed by the engine suite "
         f"({100 * tot[1] / max(tot[0], 1):.1f}%); {len(never)} of {len(rows)} functions never called.", "",
         f"{'file':18s} {'statements':>10s} {'executed':>9s} {'not executed':>13s}"]
for f, (n, c) in sorted(st.items(), key=lambda x: -(x[1][0] - x[1][1])):
    lines.append(f"{f:18s} {n:10d} {100 * c // max(n, 1):8d}% {n - c:13d}")
lines += ["", "functions never called:"] + [f"  {f} {name}" for f, name in never]
open(out + "/go-helper-coverage.txt", "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")
print("\n".join(lines[:3 + len(st)]))
PY
