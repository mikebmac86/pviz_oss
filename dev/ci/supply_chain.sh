#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/ci/supply_chain.sh - dependency and image scans of a built backend image, and the secret
# scan of the repository (REMEDIATION Phase 2, item 5). Each is a gate.
#
#   dev/ci/supply_chain.sh pip-audit IMAGE [OUT_DIR]     Python packages installed in IMAGE
#   dev/ci/supply_chain.sh image     IMAGE [OUT_DIR]     OS packages and helper binaries in IMAGE
#   dev/ci/supply_chain.sh secrets   [OUT_DIR]           every commit of this repository, or only the
#                                                        commits of SECRET_SCAN_RANGE (A..B) when it is set
#
# pip-audit  `pip freeze` of the image (offline), audited against the PyPI advisory database.
#            Any advisory fails: there is no accepted list; fix or remove the package.
# image      Trivy, fixable HIGH and CRITICAL findings only. Fails on a finding that is not in
#            dev/ci/image_scan_accepted.json (each entry has a written reason): "nothing new".
# secrets    gitleaks with .gitleaks.toml (five reviewed fixture paths), over the whole history, or over
#            the commits a push added (SECRET_SCAN_RANGE=BASE..HEAD, set by CI). A range whose ends are
#            not both in the clone falls back to the whole history, so no commit is skipped.
#
# The scanners run from pinned container images; the image under test never gets network access.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
PIP_AUDIT_VERSION=2.9.0
TRIVY_IMAGE=aquasec/trivy:0.58.1
GITLEAKS_IMAGE=zricethezav/gitleaks:v8.21.2
PYTHON_IMAGE=python:3.12-slim
cmd="${1:?usage: supply_chain.sh pip-audit|image|secrets ...}"; shift
PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c "" >/dev/null 2>&1; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "python not found" >&2; exit 2; }

case "$cmd" in
  pip-audit)
    image="${1:?image}"; out="${2:-$(mktemp -d)}"; mkdir -p "$out"
    docker run --rm --network none --entrypoint pip "$image" freeze > "$out/pip-freeze.txt"
    rc=0
    docker run --rm -v "$out:/a" "$PYTHON_IMAGE" sh -c \
      "pip install -q --disable-pip-version-check pip-audit==$PIP_AUDIT_VERSION >/dev/null 2>&1 && pip-audit -r /a/pip-freeze.txt --no-deps --disable-pip -f json -o /a/pip-audit.json >/dev/null 2>&1" || rc=$?
    [ -s "$out/pip-audit.json" ] || { echo "PIP_AUDIT FAIL: the audit did not run (rc=$rc)"; exit 1; }
    "$PY" - "$out/pip-audit.json" <<'EOF'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
rows = sorted({(p["name"], p["version"], v["id"], ",".join(v.get("fix_versions") or []) or "no fixed release")
               for p in d["dependencies"] for v in p.get("vulns") or []})
if rows:
    print(f"PIP_AUDIT FAIL: {len(rows)} advisory(ies) in the image's Python packages")
    for name, ver, vid, fix in rows:
        print(f"  {name}=={ver}  {vid}  fix: {fix}")
    sys.exit(1)
print(f"PIP_AUDIT PASS: {len(d['dependencies'])} packages, no known advisory")
EOF
    ;;
  image)
    image="${1:?image}"; out="${2:-$(mktemp -d)}"; mkdir -p "$out"
    docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v "$out:/out" "$TRIVY_IMAGE" image --quiet \
      --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --format json --output /out/trivy.json "$image" >/dev/null
    "$PY" "$here/image_scan.py" "$out/trivy.json" "$here/image_scan_accepted.json"
    ;;
  secrets)
    out="${1:-$(mktemp -d)}"; mkdir -p "$out"
    log_opts="--all"
    range="${SECRET_SCAN_RANGE:-}"
    if [ -n "$range" ]; then
      a="${range%%..*}"; b="${range##*..}"
      if [ "$range" != "$a..$b" ] || ! git -C "$repo" cat-file -e "$a^{commit}" 2>/dev/null \
         || ! git -C "$repo" cat-file -e "$b^{commit}" 2>/dev/null; then
        echo "SECRET_SCAN: range '$range' is not two commits of this clone; scanning the whole history"
      else
        log_opts="$a..$b"
        echo "SECRET_SCAN: commits $log_opts ($(git -C "$repo" rev-list --count "$log_opts") commit(s))"
      fi
    fi
    rc=0
    docker run --rm -v "$repo:/repo:ro" -v "$out:/out" "$GITLEAKS_IMAGE" detect --source /repo --log-opts="$log_opts" \
      --config /repo/.gitleaks.toml --report-format json --report-path /out/gitleaks.json --redact --no-banner \
      > "$out/gitleaks.log" 2>&1 || rc=$?
    n="$("$PY" -c "import json,sys; print(len(json.load(open(sys.argv[1], encoding='utf-8'))))" "$out/gitleaks.json" 2>/dev/null || echo '?')"
    if [ "$rc" = 0 ] && [ "$n" = 0 ]; then
      echo "SECRET_SCAN PASS: $(grep -o '[0-9]* commits scanned' "$out/gitleaks.log" | head -1), no finding"
    else
      echo "SECRET_SCAN FAIL: $n finding(s) (rc=$rc); values are redacted"
      "$PY" -c "
import json, sys
for x in json.load(open(sys.argv[1], encoding='utf-8')):
    print('  ', x['RuleID'], x['File'], 'line', x['StartLine'], 'commit', x['Commit'][:10])" "$out/gitleaks.json" 2>/dev/null || tail -5 "$out/gitleaks.log"
      exit 1
    fi
    ;;
  *) echo "unknown command $cmd" >&2; exit 2 ;;
esac
