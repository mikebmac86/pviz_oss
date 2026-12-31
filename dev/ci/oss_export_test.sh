#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/ci/oss_export_test.sh - dev/oss/export_clean.sh on a tiny repository: the gates, the e-mail rule, the
# placeholder substitution and the one-commit result. No network. usage: (no arguments)
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
script="$repo/dev/oss/export_clean.sh"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
fails=0
check() { local label=$1; shift; if "$@"; then echo "PASS  $label"; else echo "FAIL  $label"; fails=$((fails + 1)); fi; }
U="mbm""93"

new_src() {  # name: a repository with one commit holding the files the caller writes into $tmp/$1.work first
  local d="$tmp/$1"; rm -rf "$d"; mkdir -p "$d"
  git -C "$d" init -q -b main; git -C "$d" config user.name t; git -C "$d" config user.email t@example.test
  cp -r "$tmp/$1.work/." "$d/"; git -C "$d" add -A; git -C "$d" commit -q -m one
}
work() { rm -rf "$tmp/$1.work"; mkdir -p "$tmp/$1.work"; }
GOOD='Jo Dev <12345+jodev@users.noreply.github.com>'

# a clean repository with placeholders
work a; printf 'see https://github.com/mikebmac86/pviz_oss\n' > "$tmp/a.work/README.md"; printf '* @mikebmac86\n' > "$tmp/a.work/CODEOWNERS"; new_src a

out="$tmp/o1"; "$script" --ref HEAD --out "$out" --author "$GOOD" --repo acme/widget >/dev/null 2>&1 || true
# the script exports the repository it lives in, so run it from a copy placed inside each scenario repository
run_in() {  # scenario, then script args
  local s=$1; shift
  mkdir -p "$tmp/$s/dev/oss"; cp "$script" "$tmp/$s/dev/oss/export_clean.sh"
  git -C "$tmp/$s" add -A >/dev/null 2>&1; git -C "$tmp/$s" -c user.name=t -c user.email=t@example.test commit -q -m s --allow-empty
  bash "$tmp/$s/dev/oss/export_clean.sh" "$@"
}

out="$tmp/o2"; run_in a --ref HEAD --out "$out" --author "$GOOD" >"$tmp/o2.log" 2>&1; rc=$?
check "unreplaced placeholders fail the export"              test "$rc" = 1
check "...and no repository is left behind"                  test ! -d "$out/.git"
out="$tmp/o3"; run_in a --ref HEAD --out "$out" --dry-run >"$tmp/o3.log" 2>&1; rc=$?
check "dry run reports the placeholders but exits 0"         test "$rc" = 0 -a "$(grep -c 'GATE FAIL' "$tmp/o3.log")" -ge 1
check "dry run creates no repository"                        test ! -d "$out/.git"
out="$tmp/o4"; run_in a --ref HEAD --out "$out" --author "$GOOD" --repo acme/widget >"$tmp/o4.log" 2>&1; rc=$?
check "with --repo and a noreply author it succeeds"         test "$rc" = 0
check "placeholders were replaced"                           grep -q 'github.com/acme/widget' "$out/README.md"
check "@mikebmac86 was replaced"                                  grep -q '^\* @acme' "$out/CODEOWNERS"
check "the result is one commit"                             test "$(git -C "$out" rev-list --count HEAD)" = 1
check "the commit carries the noreply identity"              test "$(git -C "$out" log -1 --format=%ae)" = "12345+jodev@users.noreply.github.com"
out="$tmp/o5"; run_in a --ref HEAD --out "$out" --author 'Jo Dev <jo@private-mail.test>' --repo acme/widget >"$tmp/o5.log" 2>&1; rc=$?
check "a non-noreply author e-mail is refused"               test "$rc" = 2
out="$tmp/o6"; run_in a --ref HEAD --out "$out" --author 'Jo Dev <jo@private-mail.test>' --repo acme/widget --allow-any-email >/dev/null 2>&1; rc=$?
check "--allow-any-email overrides the rule"                 test "$rc" = 0
mkdir -p "$tmp/o7"; echo x > "$tmp/o7/f"; run_in a --ref HEAD --out "$tmp/o7" --dry-run >"$tmp/o7.log" 2>&1; rc=$?
check "a non-empty output directory is refused"              test "$rc" = 2

# gates: local user name, home path, secret shapes
work b; printf 'clean\n' > "$tmp/b.work/a.txt"; printf 'C:\\Users\\%s\\Desktop\n' "$U" > "$tmp/b.work/b.txt"; new_src b
out="$tmp/o8"; run_in b --ref HEAD --out "$out" --author "$GOOD" >"$tmp/o8.log" 2>&1; rc=$?
check "the local user name fails the export"                 test "$rc" = 1 -a "$(grep -c 'no local user name' "$tmp/o8.log")" -ge 1
work c; printf 'key = "%s%s"\n' "AKIA" "ABCDEFGHIJKLMNOP" > "$tmp/c.work/c.txt"; new_src c
out="$tmp/o9"; run_in c --ref HEAD --out "$out" --author "$GOOD" >"$tmp/o9.log" 2>&1; rc=$?
check "an AWS-key-shaped string fails the export"            test "$rc" = 1 -a "$(grep -c 'no secret-shaped' "$tmp/o9.log")" -ge 1
work e; printf -- '-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7\n-----END PRIVATE KEY-----\n' > "$tmp/e.work/k.pem"; new_src e
out="$tmp/o12"; run_in e --ref HEAD --out "$out" --author "$GOOD" >"$tmp/o12.log" 2>&1; rc=$?
check "a private key block fails the export"                 test "$rc" = 1 -a "$(grep -c 'no private key blocks' "$tmp/o12.log")" -ge 1
work f; printf 'the header "-----BEGIN PRIVATE KEY-----" alone, as text, is only a string\n' > "$tmp/f.work/n.txt"; new_src f
out="$tmp/o13"; run_in f --ref HEAD --out "$out" --author "$GOOD" >"$tmp/o13.log" 2>&1; rc=$?
check "a bare PEM header with no key material passes"        test "$rc" = 0
work g; printf 'cwd C:\\Users\\alice\\Desktop\\work\n' > "$tmp/g.work/g.txt"; new_src g
out="$tmp/o14"; run_in g --ref HEAD --out "$out" --author "$GOOD" >"$tmp/o14.log" 2>&1; rc=$?
check "a real Windows home path fails the export"            test "$rc" = 1 -a "$(grep -c 'no local home path' "$tmp/o14.log")" -ge 1
work h; printf 'cwd C:\\Users\\user\\Desktop\\work\n' > "$tmp/h.work/h.txt"; new_src h
out="$tmp/o15"; run_in h --ref HEAD --out "$out" --author "$GOOD" >"$tmp/o15.log" 2>&1; rc=$?
check "the sanitized C:\\Users\\user\\ placeholder passes"        test "$rc" = 0
work d; printf 'fine\n' > "$tmp/d.work/d.txt"; new_src d
out="$tmp/o10"; run_in d --ref HEAD --out "$out" --author "$GOOD" >"$tmp/o10.log" 2>&1; rc=$?
check "a clean tree passes every gate"                       test "$rc" = 0
out="$tmp/o16"; run_in d --ref HEAD --out "$out" --author "$GOOD" --repo acme/widget >"$tmp/o16.log" 2>&1; rc=$?
check "--repo on a tree with no placeholders still runs the gates" test "$rc" = 0 -a "$(grep -c 'gate ok' "$tmp/o16.log")" -ge 5
# a tracked file that the tree's own .gitignore matches must still be in the one commit (the demo archives are *.zip)
work z; printf '*.zip\n' > "$tmp/z.work/.gitignore"; printf 'zip' > "$tmp/z.work/demo.zip"; printf 'x\n' > "$tmp/z.work/x.txt"
new_src z; git -C "$tmp/z" add -f demo.zip; git -C "$tmp/z" -c user.name=t -c user.email=t@example.test commit -q -m z
out="$tmp/o17"; run_in z --ref HEAD --out "$out" --author "$GOOD" >"$tmp/o17.log" 2>&1; rc=$?
check "a tracked file matching the tree's .gitignore is kept"  test "$rc" = 0 -a "$(git -C "$out" ls-files | grep -c '^demo.zip$')" = 1
run_in d --ref nonexistent-ref --out "$tmp/o11" --dry-run >/dev/null 2>&1; rc=$?
check "an unknown ref is refused"                            test "$rc" = 2

if [ "$fails" = 0 ]; then echo "oss_export: all checks passed"; else echo "oss_export: $fails FAILED"; fi
exit "$fails"
