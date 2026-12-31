#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# fetchers/gem.sh NAME VERSION -- one gem into /out/NAME-VERSION (`gem fetch` + `gem unpack`: nothing is installed or
# evaluated). The .gem's sha256 is compared with the one rubygems.org's API states for that version.
set -eu
name="$1"; ver="$2"
mkdir -p /work/gems && cd /work/gems
gem fetch "$name" -v "$ver" --quiet
file="$name-$ver.gem"
got="$(sha256sum "$file" | cut -d' ' -f1)"
want="$(ruby -ruri -rnet/http -rjson -e 'u=URI(ARGV[0]); r=Net::HTTP.get_response(u); abort("api status #{r.code}") unless r.code=="200"; print JSON.parse(r.body)["sha"]' "https://rubygems.org/api/v2/rubygems/$name/versions/$ver.json")"
[ "$got" = "$want" ] || { echo "CHECKSUM MISMATCH $name-$ver got=$got want=$want" >&2; exit 3; }
mkdir -p /out
gem unpack "$file" --target /out --quiet
printf '{"ecosystem":"gem","name":"%s","version":"%s","artifact_sha256":"%s","registry_sha256":"%s","verified":"registry-sha256"}\n' \
  "$name" "$ver" "$got" "$want" > "/out/$name-$ver.provenance.json"
