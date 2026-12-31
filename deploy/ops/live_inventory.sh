#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/live_inventory.sh - sanitized inventory of the running deployment, for
# reconciling it with deploy/docker-compose.yml (deploy/ops/compare_live.py).
#
# Read-only: no pull, restart or change; runs no `docker compose config` (which inlines
# env_file values). Prints environment variable NAMES only (never values), mounts,
# networks, commands, limits, shutdown and health settings per container, and hashes and
# names of the host files. Output: one JSON document on stdout.
#
# usage (on the droplet, as the deploy user):
#   bash live_inventory.sh > live-inventory.json
# env: PVIZ_DEPLOY_BASE (default /home/pviz/pviz), PVIZ_COMPOSE_PROJECT (default: the
#      project of the running api container)
set -euo pipefail
BASE=${PVIZ_DEPLOY_BASE:-/home/pviz/pviz}
PROJECT=${PVIZ_COMPOSE_PROJECT:-}
if [ -z "$PROJECT" ]; then
  api=$(docker ps --filter label=com.docker.compose.service=api --format '{{.Names}}' | head -1)
  [ -n "$api" ] || { echo '{"error":"no running api container; set PVIZ_COMPOSE_PROJECT"}'; exit 1; }
  PROJECT=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' "$api")
fi

# Everything below goes through Go templates that emit names, never values; the env
# entries are cut at the first "=" before they leave the template.
TPL='{
 "container": {{json .Name}},
 "service": {{json (index .Config.Labels "com.docker.compose.service")}},
 "project": {{json (index .Config.Labels "com.docker.compose.project")}},
 "config_files": {{json (index .Config.Labels "com.docker.compose.project.config_files")}},
 "working_dir": {{json (index .Config.Labels "com.docker.compose.project.working_dir")}},
 "image_ref": {{json .Config.Image}},
 "image_id": {{json .Image}},
 "cmd": {{json .Config.Cmd}},
 "entrypoint": {{json (index .Config "Entrypoint")}},
 "user": {{json (index .Config "User")}},
 "env_names": [{{range $i, $e := .Config.Env}}{{if $i}},{{end}}{{json (index (split $e "=") 0)}}{{end}}],
 "mounts": [{{range $i, $m := .Mounts}}{{if $i}},{{end}}{{json $m}}{{end}}],
 "networks": [{{$first := true}}{{range $k, $v := .NetworkSettings.Networks}}{{if not $first}},{{end}}{{json $k}}{{$first = false}}{{end}}],
 "ports": {{json .HostConfig.PortBindings}},
 "restart": {{json .HostConfig.RestartPolicy.Name}},
 "init": {{json (index .HostConfig "Init")}},
 "memory": {{json .HostConfig.Memory}},
 "memory_reservation": {{json .HostConfig.MemoryReservation}},
 "nano_cpus": {{json .HostConfig.NanoCpus}},
 "stop_timeout": {{json (index .Config "StopTimeout")}},
 "stop_signal": {{json (index .Config "StopSignal")}},
 "healthcheck": {{json (index .Config "Healthcheck")}},
 "log_driver": {{json .HostConfig.LogConfig.Type}},
 "log_opts": {{json .HostConfig.LogConfig.Config}},
 "running": {{json .State.Running}},
 "restart_count": {{json .RestartCount}},
 "started_at": {{json .State.StartedAt}}
}'

ITPL='{"image_id": {{json .Id}}, "repo_tags": {{json .RepoTags}}, "repo_digests": {{json .RepoDigests}}, "created": {{json .Created}}, "revision": {{with (index .Config "Labels")}}{{json (index . "org.opencontainers.image.revision")}}{{else}}null{{end}}, "image_env_names": [{{range $i, $e := .Config.Env}}{{if $i}},{{end}}{{json (index (split $e "=") 0)}}{{end}}], "image_cmd": {{json .Config.Cmd}}, "image_entrypoint": {{json (index .Config "Entrypoint")}}, "image_healthcheck": {{json (index .Config "Healthcheck")}}, "size": {{json .Size}}}'

fhash() { [ -f "$1" ] && sha256sum "$1" | cut -c1-64 || echo missing; }
names_only() { [ -f "$1" ] && grep -oE '^[[:space:]]*(export[[:space:]]+)?[A-Za-z_][A-Za-z0-9_]*=' "$1" | sed -E 's/^[[:space:]]*(export[[:space:]]+)?//; s/=$//' | sort -u | sed 's/.*/"&"/' | paste -sd, - || true; }
store=$(docker info -f '{{range .DriverStatus}}{{if eq (index . 0) "driver-type"}}{{index . 1}}{{end}}{{end}}' 2>/dev/null || true)

# Commands and health checks can carry credentials (e.g. "valkey-cli -a <password>",
# URLs with user:password@). sanitize_inventory.py removes those values from every string
# of the document (see its header); it fails closed, so an unsanitized document is never
# printed.
HERE=$(cd "$(dirname "$0")" && pwd)
sanitize() {
  python3 "$HERE/sanitize_inventory.py"
}

{
echo "{"
echo " \"generated_at\": \"$(date -u +%Y-%m-%dT%H:%M:%SZ)\","
echo " \"project\": \"$PROJECT\","
echo " \"docker\": {\"server\": \"$(docker version -f '{{.Server.Version}}')\", \"compose\": \"$(docker compose version --short 2>/dev/null)\", \"storage_driver\": \"$(docker info -f '{{.Driver}}')\", \"image_store\": \"${store:-classic}\"},"
echo " \"host_files\": {"
echo "  \"compose_sha256\": \"$(fhash "$BASE/deploy/docker-compose.yml")\","
echo "  \"caddyfile_sha256\": \"$(fhash "$BASE/deploy/Caddyfile")\","
echo "  \"caddyfile_inode\": \"$(stat -c %i "$BASE/deploy/Caddyfile" 2>/dev/null || echo missing)\","
echo "  \"deploy_dir\": [$(ls -1A "$BASE/deploy" 2>/dev/null | sed 's/.*/"&"/' | paste -sd, -)],"
echo "  \"env_dir\": [$(ls -1A "$BASE/env" 2>/dev/null | sed 's/.*/"&"/' | paste -sd, -)],"
echo "  \"prod_env_names\": [$(names_only "$BASE/env/prod.env")],"
echo "  \"etc_environment_names\": [$(names_only /etc/environment)]"
echo " },"
echo " \"containers\": ["
first=1
for c in $(docker ps -a --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Names}}' | sort); do
  [ $first = 1 ] || echo ","; first=0
  docker inspect -f "$TPL" "$c"
done
echo " ],"
echo " \"images\": ["
first=1
for i in $(docker ps -a --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Names}}' | xargs -r docker inspect -f '{{.Image}}' | sort -u); do
  [ $first = 1 ] || echo ","; first=0
  docker image inspect -f "$ITPL" "$i"
done
echo " ]"
echo "}" 
} | sanitize
