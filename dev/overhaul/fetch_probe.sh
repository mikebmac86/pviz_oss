#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/overhaul/fetch_probe.sh - checks that the dependency-fetch sandbox (deploy/fetch) holds its containment.
#
#   [PROFILE=crates|npm|gem|composer|maven|git] dev/overhaul/fetch_probe.sh
#
# Boots deploy/fetch/docker-compose.fetch.yml's proxy and probes from a throwaway container on the INTERNAL network
# (the fetch container's own network), then removes everything. Exit 0 when every check holds:
#   - no direct route to the internet from the internal network;
#   - through the proxy: the registry hosts work; any other host, plain HTTP, another port, the cloud metadata
#     address and private addresses are all refused.
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
compose="$here/../../deploy/fetch/docker-compose.fetch.yml"
export SRC_DIR="${SRC_DIR:-$here}" OUT_DIR="${OUT_DIR:-$here}" FETCH_PROFILE="${PROFILE:-crates}"
net="pviz-fetch_fetch_net"
fail=0
check() {  # description, expected (ok|refused), command...
  local what="$1" want="$2"; shift 2
  if "$@" >/dev/null 2>&1; then got=ok; else got=refused; fi
  if [ "$got" = "$want" ]; then echo "  PASS $what"; else echo "  FAIL $what (wanted $want, got $got)"; fail=1; fi
}
docker compose -f "$compose" up -d proxy >/dev/null 2>&1
trap 'docker compose -f "$compose" down -v >/dev/null 2>&1 || true' EXIT
sleep 3
curlrun() { docker run --rm --network "$net" curlimages/curl:8.10.1 -sS -m 8 "$@"; }
P="--proxy http://proxy:3128"
case "$FETCH_PROFILE" in
  crates)   OKURL=https://index.crates.io/config.json;                 OKURL2=https://static.crates.io/crates/itoa/itoa-1.0.11.crate; OTHER=https://registry.npmjs.org/ ;;
  npm)      OKURL=https://registry.npmjs.org/;                         OKURL2=https://registry.npmjs.org/left-pad;                     OTHER=https://index.crates.io/config.json ;;
  gem)      OKURL=https://rubygems.org/api/v1/gems/rake.json;          OKURL2=https://index.rubygems.org/info/rake;                     OTHER=https://registry.npmjs.org/ ;;
  composer) OKURL=https://repo.packagist.org/packages.json;            OKURL2=https://api.github.com/;                                  OTHER=https://github.com/ ;;
  git)      OKURL=https://github.com/koajs/koa/info/refs?service=git-upload-pack; OKURL2=https://github.com/koajs/koa; OTHER=https://gitlab.com/ ;;
  maven)    OKURL=https://repo1.maven.org/maven2/;                     OKURL2=https://repo1.maven.org/maven2/junit/junit/maven-metadata.xml; OTHER=https://rubygems.org/ ;;
  *) echo "unknown PROFILE $FETCH_PROFILE"; exit 2 ;;
esac
HOST1="$(echo "$OKURL" | sed 's|https://\([^/]*\)/.*||')"
echo "FETCH_PROBE containment of the dependency-fetch sandbox (profile: $FETCH_PROFILE)"
check "no direct route out of the internal network"        refused curlrun --noproxy '*' -o /dev/null "$OKURL"
check "registry host through the proxy"                    ok      curlrun $P -f -o /dev/null "$OKURL"
check "second allowed host / path through the proxy"       ok      curlrun $P -I -f -o /dev/null "$OKURL2"
check "another ecosystem's host is refused"                refused curlrun $P -f -o /dev/null "$OTHER"
check "any other host is refused (example.com)"            refused curlrun $P -f -o /dev/null https://example.com/
check "plain HTTP to an allowed host is refused"           refused curlrun $P -f -o /dev/null "http://$HOST1/"
check "another port on an allowed host is refused"         refused curlrun $P -f -o /dev/null "https://$HOST1:8443/"
check "the cloud metadata address is refused"              refused curlrun $P -f -o /dev/null http://169.254.169.254/latest/meta-data/
check "a private address is refused"                       refused curlrun $P -f -o /dev/null https://10.0.0.1/
check "loopback through the proxy is refused"              refused curlrun $P -f -o /dev/null http://127.0.0.1:3128/
if [ "$fail" = 0 ]; then echo "FETCH_PROBE PASS"; else echo "FETCH_PROBE FAIL"; exit 1; fi
