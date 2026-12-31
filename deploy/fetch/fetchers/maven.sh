#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# fetchers/maven.sh GROUP:ARTIFACT VERSION -- one jar from Maven Central into /out (curl only; nothing is unpacked or run).
# The jar's sha1 is compared with the .sha1 file Maven Central publishes next to it.
set -eu
ga="$1"; ver="$2"
group="$(echo "$ga" | cut -d: -f1 | tr . /)"; art="$(echo "$ga" | cut -d: -f2)"
base="https://repo1.maven.org/maven2/$group/$art/$ver/$art-$ver"
mkdir -p /out /work
curl -fsSL -o "/work/$art-$ver.jar" "$base.jar"
want="$(curl -fsSL "$base.jar.sha1" | cut -d' ' -f1)"
got="$(sha1sum "/work/$art-$ver.jar" | cut -d' ' -f1)"
[ "$got" = "$want" ] || { echo "SHA1 MISMATCH $ga:$ver got=$got want=$want" >&2; exit 3; }
cp "/work/$art-$ver.jar" "/out/$art-$ver.jar"
printf '{"ecosystem":"maven","name":"%s","version":"%s","artifact_sha256":"%s","registry_sha1":"%s","verified":"registry-sha1"}\n' \
  "$ga" "$ver" "$(sha256sum "/work/$art-$ver.jar" | cut -d' ' -f1)" "$want" > "/out/$art-$ver.provenance.json"
