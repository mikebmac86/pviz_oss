#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase6c/classic_store_check.sh - image identity, preservation and restore on the
# CLASSIC image store (the containerd snapshotter off), the other store a droplet may run.
# Local only: a throwaway Docker-in-Docker daemon on 127.0.0.1:23750 (no TLS, loopback),
# small images derived from registry:2 (loaded from this host, no pulls).
#
# Proves, on the classic store:
#   1. an image ID (config digest) is NOT the registry manifest digest;
#   2. pull by digest returns the same image ID;
#   3. docker save -> rmi -> docker load restores the same image ID;
#   4. deploy/ops/preserve_running_images.sh against a running 8-service project writes
#      verified archives and a rollback manifest whose IDs equal the running images;
#   5. with every preserved image deleted and the registry stopped,
#      `deploy.sh --check` reports the archives verified and an archive load restores
#      the exact IDs;
#   6. an archive written by the containerd store loads with a DIFFERENT ID here, so an
#      archive must be restored on the store that wrote it (deploy.sh then refuses on the ID
#      check instead of running a mismatched image).
#
# usage: classic_store_check.sh OUT_DIR SCRATCH_DIR [CONTAINERD_ARCHIVE]
set -uo pipefail
OUT=${1:?}; SCR=${2:?}; XARC=${3:-}
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
mkdir -p "$OUT" "$SCR"
RES=$OUT/results.txt; : > "$RES"
nfail=0
check() { if [ "$2" = "$3" ]; then printf '%-46s PASS (%s)\n' "$1" "$2"; else printf '%-46s FAIL (got %s, want %s)\n' "$1" "$2" "$3"; nfail=$((nfail + 1)); fi | tee -a "$RES"; }
info() { printf '%-46s %s\n' "$1" "$2" | tee -a "$RES"; }

printf '{"features": {"containerd-snapshotter": false}}\n' > "$SCR/daemon.json"
docker rm -f pviz-6c-dind >/dev/null 2>&1
docker run -d --privileged --name pviz-6c-dind -e DOCKER_TLS_CERTDIR= -p 127.0.0.1:23750:2375 \
  -v "$SCR/daemon.json:/etc/docker/daemon.json:ro" -v pviz-6c-dind-data:/var/lib/docker docker:29-dind >/dev/null
export DOCKER_HOST=tcp://127.0.0.1:23750
for _ in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 2; done
store=$(docker info -f '{{range .DriverStatus}}{{if eq (index . 0) "driver-type"}}{{index . 1}}{{end}}{{end}}')
info daemon "$(docker version -f '{{.Server.Version}}') driver=$(docker info -f '{{.Driver}}') store=${store:-classic}"
check classic_store "${store:-classic}" "classic"

# registry:2 from the host (no pulls), and four distinct small images built on it.
DOCKER_HOST= docker save registry:2 | docker load -q >/dev/null
for k in backend frontend mcp caddy; do
  printf 'FROM registry:2\nLABEL pviz.kind=%s\nENTRYPOINT []\nCMD ["sh", "-c", "sleep 100000"]\n' "$k" | docker build -q -t "local/$k:main" - >/dev/null
done
docker run -d --name reg -p 5000:5000 registry:2 >/dev/null; sleep 2
docker exec pviz-6c-dind sh -c 'for _ in $(seq 1 20); do wget -qO- http://127.0.0.1:5000/v2/ >/dev/null 2>&1 && break; sleep 1; done'

# 1-2: ID vs registry digest; pull by digest.
docker tag local/backend:main localhost:5000/pviz-api:main
docker push -q localhost:5000/pviz-api:main >/dev/null
ID=$(docker image inspect -f '{{.Id}}' local/backend:main)
DIG=$(docker image inspect -f '{{range .RepoDigests}}{{println .}}{{end}}' localhost:5000/pviz-api:main | head -1)
info image_id "$ID"
info repo_digest "$DIG"
check id_is_not_registry_digest "$([ "${DIG#*@}" = "$ID" ] && echo same || echo different)" "different"
docker rmi -f "$ID" >/dev/null
docker pull -q "$DIG" >/dev/null
check pull_by_digest_same_id "$(docker image inspect -f '{{.Id}}' "$DIG")" "$ID"
docker tag "$DIG" local/backend:main

# 3: save -> rmi -> load.
docker save local/frontend:main | gzip -1 > "$SCR/fe.tar.gz"
FID=$(docker image inspect -f '{{.Id}}' local/frontend:main)
docker rmi -f "$FID" >/dev/null
docker load -q -i "$SCR/fe.tar.gz" >/dev/null
check save_rmi_load_same_id "$(docker image inspect -f '{{.Id}}' local/frontend:main)" "$FID"

# 4: preserve a running 8-service project (service names as production).
P=$SCR/droplet; rm -rf "$P"; mkdir -p "$P/deploy" "$P/releases" "$P/env"
cp -r "$REPO/deploy/." "$P/deploy/"
touch "$P/env/prod.env"
cat > "$P/deploy/live-mini.yml" <<'EOF'
services:
  caddy: {image: local/caddy:main}
  api: {image: local/backend:main}
  worker: {image: local/backend:main}
  worker_slice: {image: local/backend:main}
  worker_llm: {image: local/backend:main}
  worker_llm_export: {image: local/backend:main}
  frontend: {image: local/frontend:main}
  pviz-mcp-server: {image: local/mcp:main}
EOF
docker compose -p deploy -f "$P/deploy/live-mini.yml" up -d >/dev/null 2>&1
check mini_project_running "$(docker ps -q --filter label=com.docker.compose.project=deploy | wc -l | tr -d ' ')" "8"
PVIZ_DEPLOY_BASE=$P PRESERVE_MARGIN_GB=1 bash "$P/deploy/ops/preserve_running_images.sh" --register-current > "$OUT/preserve.txt" 2>&1
check preserve_classic "$(tail -1 "$OUT/preserve.txt")" "PRESERVE=PASS"
MAN=$(readlink -f "$P/releases/current.env")
for k in BACKEND FRONTEND MCP CADDY; do
  kk=$(echo "$k" | tr A-Z a-z)
  check "preserved_${kk}_id_equals_running" "$(sed -n "s/^PVIZ_EXPECT_${k}_ID=//p" "$MAN")" "$(docker image inspect -f '{{.Id}}' "local/$kk:main")"
done
cp "$MAN" "$OUT/"

# 5: delete every preserved image (containers removed first), stop the registry,
#    then check mode and the archive restore.
docker compose -p deploy -f "$P/deploy/live-mini.yml" down >/dev/null 2>&1
docker rm -f reg >/dev/null
for k in backend frontend mcp caddy; do docker rmi -f "$(sed -n "s/^PVIZ_EXPECT_$(echo $k | tr a-z A-Z)_ID=//p" "$MAN")" >/dev/null 2>&1; done
check preserved_images_deleted "$(for k in BACKEND FRONTEND MCP CADDY; do docker image inspect "$(sed -n "s/^PVIZ_EXPECT_${k}_ID=//p" "$MAN")" >/dev/null 2>&1 && echo present; done | wc -l | tr -d ' ')" "0"
# deploy.sh --check against the production compose file (project "deploy", nothing running).
( cd "$P/deploy" && PVIZ_DEPLOY_BASE=$P MIN_FREE_GB=1 bash deploy.sh --check --with-mcp --with-edge "$MAN" ) > "$OUT/check.txt" 2>&1
check deploy_check_archives_verified "$(grep -c 'archive verified' "$OUT/check.txt")/$(tail -1 "$OUT/check.txt" | grep -c 'check passed')" "4/1"
for k in BACKEND FRONTEND MCP CADDY; do
  docker load -q -i "$P/$(sed -n "s/^PVIZ_${k}_ARCHIVE=//p" "$MAN")" >/dev/null
  ref=$(sed -n "s/^PVIZ_${k}_IMAGE=//p" "$MAN")
  check "restored_$(echo $k | tr A-Z a-z)_id" "$(docker image inspect -f '{{.Id}}' "$ref" 2>/dev/null)" "$(sed -n "s/^PVIZ_EXPECT_${k}_ID=//p" "$MAN")"
done

# 6: an archive from the containerd store gets another ID here.
if [ -n "$XARC" ] && [ -f "$XARC" ]; then
  want=$(sed -n 's/^PVIZ_EXPECT_MCP_ID=//p' "$(dirname "$XARC")/../releases/current.env" 2>/dev/null || true)
  got=$(docker load -i "$XARC" 2>/dev/null | sed -n 's/^Loaded image: //p' | head -1 | xargs -r docker image inspect -f '{{.Id}}')
  info containerd_archive_id_in_classic "$got (containerd ID was ${want:-unknown})"
  check cross_store_id_differs "$([ -n "$got" ] && [ "$got" != "$want" ] && echo different || echo same-or-failed)" "different"
fi

unset DOCKER_HOST
docker rm -f pviz-6c-dind >/dev/null; docker volume rm pviz-6c-dind-data >/dev/null
rm -f "$SCR/fe.tar.gz"
echo "CLASSIC_STORE=$([ "$nfail" = 0 ] && echo PASS || echo FAIL) ($nfail failed)" | tee -a "$RES"
