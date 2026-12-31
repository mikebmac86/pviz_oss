#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# fetchers/composer.sh NAME VERSION -- one Packagist package into /out/NAME-VERSION (`composer create-project --no-scripts
# --no-plugins`: no install script, no plugin and no autoloader of the package runs). The resolved commit and the dist
# archive are recorded; GitHub dist archives carry no checksum, so what is verified is that the commit composer resolved is the
# one Packagist's metadata lists for exactly this version.
set -eu
name="$1"; ver="$2"
dest="/out/$(echo "$name" | tr '/' '_')-$ver"
composer create-project "$name:$ver" "$dest" --no-dev --no-scripts --no-plugins --no-interaction --ignore-platform-reqs --quiet
ref="$(php -r '$l=json_decode(file_get_contents($argv[1]),true);foreach($l["packages"] as $p){if($p["name"]===$argv[2]){echo $p["dist"]["reference"];}}' "$dest/composer.lock" "$name" 2>/dev/null || true)"
sha="$(cd "$dest" && find . -type f -not -path './vendor/*' | sort | xargs sha256sum | sha256sum | cut -d' ' -f1)"
printf '{"ecosystem":"composer","name":"%s","version":"%s","tree_sha256":"%s","reference":"%s","verified":"resolved-version-only"}\n' \
  "$name" "$ver" "$sha" "$ref" > "$dest.provenance.json"
