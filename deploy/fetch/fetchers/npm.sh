#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# fetchers/npm.sh NAME VERSION -- one npm package into /out/NAME-VERSION/package (`npm pack`: no install, no lifecycle script,
# nothing of the package runs). The tarball's sha512 is compared with the integrity the registry's own metadata states.
set -eu
name="$1"; ver="$2"
mkdir -p /work/pack && cd /work/pack
npm pack "$name@$ver" --ignore-scripts --json --silent > pack.json
file="$(node -e 'const j=JSON.parse(require("fs").readFileSync("pack.json"));process.stdout.write(j[0].filename)')"
got="$(node -e 'const j=JSON.parse(require("fs").readFileSync("pack.json"));process.stdout.write(j[0].integrity)')"
want="$(npm view "$name@$ver" dist.integrity --ignore-scripts)"
[ "$got" = "$want" ] || { echo "INTEGRITY MISMATCH $name@$ver got=$got want=$want" >&2; exit 3; }
dest="/out/$(echo "$name" | tr '/' '_')-$ver"
mkdir -p "$dest"
tar -xzf "$file" -C "$dest"
printf '{"ecosystem":"npm","name":"%s","version":"%s","artifact_sha256":"%s","registry_integrity":"%s","verified":"registry-integrity"}\n' \
  "$name" "$ver" "$(sha256sum "$file" | cut -d' ' -f1)" "$want" > "$dest.provenance.json"
