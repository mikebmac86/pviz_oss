#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/preserve_running_images.sh - keep an exact, restorable copy of every image the
# running deployment uses, and write the rollback manifest that deploy.sh restores from.
#
# Why: the running images are referenced by mutable :main tags. Once CI publishes, the
# registry tag moves (and GHCR may deny pulls); a local image ID is NOT a registry digest
# and cannot be pulled. The only reference guaranteed to bring back the exact bytes is a
# copy of the image itself.
#
# What it does (operator-run, approved: it writes under $BASE/images and $BASE/releases and
# adds local pviz-preserved/* tags; it stops, restarts and pulls nothing, prints no secrets):
#   1. inventory: per service, container image ID, configured reference, repo digests,
#      revision label, creation date, and the daemon's image store (classic or containerd);
#   2. checks free disk against the images' size;
#   3. tags each distinct image pviz-preserved/<kind>:<id12> and saves it with docker save
#      | gzip to $BASE/images/<kind>-<id12>.tar.gz plus a .sha256;
#   4. verifies each archive: checksum, gzip integrity, the archive lists the preserved tag;
#   5. writes releases/prod-preserved-<ts>.env (pviz-preserved refs + archives + exact IDs,
#      no engine settings (a pre-P3 image runs its default, legacy, with none set),
#      /live health path, no revision or internal-key requirement);
#   6. with --register-current, and only if releases/current.env does not exist yet, points
#      current.env at that manifest so the first deploy.sh run makes it previous.env.
#
# usage: preserve_running_images.sh [--register-current]
# env:   PVIZ_DEPLOY_BASE (default /home/pviz/pviz), PVIZ_COMPOSE_PROJECT (default: the
#        project of the running api container)
set -euo pipefail
BASE=${PVIZ_DEPLOY_BASE:-/home/pviz/pviz}
REGISTER=0; [ "${1:-}" = --register-current ] && REGISTER=1
TS=$(date -u +%Y%m%dT%H%M%SZ)
IMG_DIR=$BASE/images
REL_DIR=$BASE/releases
mkdir -p "$IMG_DIR" "$REL_DIR"
chmod 750 "$IMG_DIR"
INV=$IMG_DIR/inventory-$TS.txt

api=$(docker ps --filter label=com.docker.compose.service=api --format '{{.Names}}' | head -1)
[ -n "$api" ] || { echo "no running api container" >&2; exit 1; }
PROJECT=${PVIZ_COMPOSE_PROJECT:-$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' "$api")}

store=$(docker info -f '{{range .DriverStatus}}{{if eq (index . 0) "driver-type"}}{{index . 1}}{{end}}{{end}}' 2>/dev/null || true)
[ -n "$store" ] || store="classic ($(docker info -f '{{.Driver}}'))"
{
  echo "# running images, project $PROJECT, $TS"
  echo "# docker $(docker version -f '{{.Server.Version}}'), image store: $store"
  echo "# In the classic store an image ID is the config digest; in the containerd store it is"
  echo "# the manifest / index digest. Neither is guaranteed to be pullable from a registry;"
  echo "# only a RepoDigest (repo@sha256:...) is a registry reference."
} > "$INV"

kind_of() {
  case "$1" in
    api|worker|worker_slice|worker_llm|worker_llm_export) echo backend ;;
    frontend) echo frontend ;;
    pviz-mcp-server) echo mcp ;;
    caddy) echo caddy ;;
    *) echo other ;;
  esac
}
declare -A ID_OF=() REF_OF=() DIG_OF=() REV_OF=()
for c in $(docker ps --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Names}}' | sort); do
  svc=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.service" }}' "$c")
  id=$(docker inspect -f '{{.Image}}' "$c")
  ref=$(docker inspect -f '{{.Config.Image}}' "$c")
  dig=$(docker image inspect -f '{{join .RepoDigests " "}}' "$id" 2>/dev/null || true)
  rev=$(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$id" 2>/dev/null || true)
  created=$(docker image inspect -f '{{.Created}}' "$id" 2>/dev/null || true)
  printf '%-20s service=%-18s id=%s ref=%s created=%s revision=%s repo_digests=[%s]\n' \
    "$c" "$svc" "$id" "$ref" "$created" "${rev:-none}" "$dig" >> "$INV"
  k=$(kind_of "$svc")
  [ "$k" = other ] && continue
  if [ -n "${ID_OF[$k]:-}" ] && [ "${ID_OF[$k]}" != "$id" ]; then
    echo "services of kind $k run different images (${ID_OF[$k]} vs $id): reconcile before preserving" | tee -a "$INV" >&2
    exit 1
  fi
  ID_OF[$k]=$id REF_OF[$k]=$ref DIG_OF[$k]=$dig REV_OF[$k]=$rev
done
for k in backend frontend mcp caddy; do
  [ -n "${ID_OF[$k]:-}" ] || { echo "no running $k container in project $PROJECT" | tee -a "$INV" >&2; exit 1; }
done
cat "$INV"

# Disk: compressed archives are smaller than the images; require their full size plus a
# margin (PRESERVE_MARGIN_GB, default 5) so the host keeps room to run.
need=0
for k in backend frontend mcp caddy; do
  s=$(docker image inspect -f '{{.Size}}' "${ID_OF[$k]}")
  need=$((need + s))
done
need_gb=$(( need / 1024 / 1024 / 1024 + ${PRESERVE_MARGIN_GB:-5} ))
free_gb=$(df -BG --output=avail "$IMG_DIR" | tail -1 | tr -dc 0-9)
echo "disk: ${free_gb} GB free in $IMG_DIR, need ${need_gb} GB"
[ "$free_gb" -ge "$need_gb" ] || { echo "not enough disk space" >&2; exit 1; }

declare -A TAG_OF=() ARC_OF=()
for k in backend frontend mcp caddy; do
  id=${ID_OF[$k]}
  tag=pviz-preserved/$k:${id:7:12}
  arc=images/$k-${id:7:12}.tar.gz
  docker tag "$id" "$tag"
  if [ -f "$BASE/$arc" ] && (cd "$IMG_DIR" && sha256sum --quiet -c "$(basename "$arc").sha256" >/dev/null 2>&1); then
    echo "$k: $arc already present and verified"
  else
    echo "$k: saving $tag -> $arc"
    docker save "$tag" | gzip -1 > "$BASE/$arc.partial"
    mv "$BASE/$arc.partial" "$BASE/$arc"
    (cd "$IMG_DIR" && sha256sum "$(basename "$arc")" > "$(basename "$arc").sha256")
  fi
  chmod 640 "$BASE/$arc" "$BASE/$arc.sha256"
  # Integrity: checksum, gzip stream, and the archive names the preserved tag.
  (cd "$IMG_DIR" && sha256sum --quiet -c "$(basename "$arc").sha256")
  gzip -t "$BASE/$arc"
  tar -xzOf "$BASE/$arc" manifest.json | grep -q "\"$tag\"" \
    || { echo "$k: $arc does not list $tag" >&2; exit 1; }
  echo "$k: archive verified ($(du -h "$BASE/$arc" | cut -f1))"
  TAG_OF[$k]=$tag ARC_OF[$k]=$arc
done

MAN=$REL_DIR/prod-preserved-$TS.env
{
  echo "# Rollback manifest for the images that were running at $TS (preserve_running_images.sh)."
  echo "# Restores the exact image IDs from the archives; needs no registry access."
  echo "PVIZ_RELEASE_ID=prod-preserved-$TS"
  echo "PVIZ_RELEASE_GIT_SHA=${REV_OF[backend]:-unknown}"
  echo "PVIZ_RELEASE_NOTES=\"images running before the first manifest-driven release\""
  for k in backend frontend mcp caddy; do
    K=$(echo "$k" | tr a-z A-Z)
    echo "# $k: was ${REF_OF[$k]}; registry digests at preservation: ${DIG_OF[$k]:-none}"
    echo "PVIZ_${K}_IMAGE=${TAG_OF[$k]}"
    echo "PVIZ_${K}_ARCHIVE=${ARC_OF[$k]}"
    echo "PVIZ_EXPECT_${K}_ID=${ID_OF[$k]}"
  done
  cat <<'EOF'
PVIZ_RUNNING_SWEEP_ENABLED=1
PVIZ_RECONCILER_ENABLED=0
PVIZ_MCP_TOKEN_SCOPE_ENFORCED=0
PVIZ_MAX_ANALYSIS_SLOC=
PVIZ_RATE_LIMIT_CLIENT_IP=xff-first
PVIZ_RATE_LIMIT_ROUTE_KEYS=0
PVIZ_SLICE_RATE_LIMIT=
PVIZ_JOB_IDEMPOTENCY_ENABLED=0
# These images predate /health/ready (their /health has the driver defect): /live plus
# deploy.sh's database/Valkey probe. They carry no revision label and ignore
# PVIZ_INTERNAL_API_KEY.
PVIZ_API_HEALTH_PATH=/live
PVIZ_SKIP_REVISION_CHECK=1
PVIZ_REQUIRE_INTERNAL_API_KEY=0
EOF
} > "$MAN"
chmod 640 "$MAN"
echo "rollback manifest: $MAN"
cp "$INV" "$REL_DIR/"

if [ "$REGISTER" = 1 ]; then
  if [ -e "$REL_DIR/current.env" ]; then
    echo "releases/current.env already exists ($(readlink -f "$REL_DIR/current.env")); not changed"
  else
    ln -sfn "$MAN" "$REL_DIR/current.env"
    echo "releases/current.env -> $(basename "$MAN") (the first deploy.sh run makes it previous.env)"
  fi
fi
echo "PRESERVE=PASS"
