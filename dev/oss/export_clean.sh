#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/oss/export_clean.sh - make a fresh, one-commit copy of this repository for publication.
#
# Why: the history of this repository holds re-committed demo archives (most of its size), an old local user name
# in showcase files, and a made-up token that earlier tests committed. A new repository with a single commit
# publishes none of that. The private repository stays as it is.
#
# What it does:
#   1. exports the tree of REF with `git archive` (tracked files only; nothing from the working directory);
#   2. replaces the placeholders OWNER/REPO and @mikebmac86 when --repo is given;
#   3. runs the publication gates on the result (below) and prints a size report;
#   4. unless --dry-run, creates a new git repository there with ONE commit by --author.
# It never pushes and never changes the source repository.
#
# Gates (any hit fails the export; --dry-run reports them and still exits 0):
#   - placeholders and unfinished markers left in the text ("github.com/mikebmac86/pviz_oss", "@mikebmac86", "[INSERT CONTACT METHOD]",
#     "Pending legal review", "DRAFT pending legal review");
#   - the maintainer's local user name or a local Windows/macOS home path;
#   - secret-shaped strings (private key blocks, AWS, GitHub, GitLab, Slack and Stripe key shapes).
# Run the pinned secret scanner on the result as well (docs: dev/oss/README.md).
#
# usage: dev/oss/export_clean.sh --ref REF --out DIR --author "Name <id+user@users.noreply.github.com>"
#                                [--repo OWNER/REPO] [--message TEXT] [--dry-run] [--allow-any-email]
#   --author   the identity on the single commit. It must be a GitHub noreply address, so that a private e-mail
#              address never enters public history; --allow-any-email overrides that (do not, unless it is meant).
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
REF="" OUT="" AUTHOR="" SLUG="" MSG="Initial public release" DRY=0 ANYMAIL=0
die() { echo "export_clean: $*" >&2; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --ref) REF=${2:?}; shift ;;
    --out) OUT=${2:?}; shift ;;
    --author) AUTHOR=${2:?}; shift ;;
    --repo) SLUG=${2:?}; shift ;;
    --message) MSG=${2:?}; shift ;;
    --dry-run) DRY=1 ;;
    --allow-any-email) ANYMAIL=1 ;;
    *) die "unknown argument $1" ;;
  esac
  shift
done
[ -n "$REF" ] && [ -n "$OUT" ] || die "--ref and --out are required"
git -C "$SRC" rev-parse --verify --quiet "$REF^{tree}" >/dev/null || die "unknown ref $REF"
if [ -e "$OUT" ] && [ -n "$(ls -A "$OUT" 2>/dev/null)" ]; then die "$OUT exists and is not empty"; fi
if [ -n "$SLUG" ]; then [[ "$SLUG" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || die "--repo must look like OWNER/REPO"; fi
if [ "$DRY" = 0 ]; then
  [ -n "$AUTHOR" ] || die "--author is required (or use --dry-run)"
  [[ "$AUTHOR" =~ ^(.+)\ \<([^<>@\ ]+@[^<>\ ]+)\>$ ]] || die "--author must be \"Name <email>\""
  A_NAME=${BASH_REMATCH[1]} A_MAIL=${BASH_REMATCH[2]}
  if [ "$ANYMAIL" = 0 ] && [[ "$A_MAIL" != *@users.noreply.github.com ]]; then
    die "the author e-mail must be a GitHub noreply address (id+user@users.noreply.github.com); it would be public"
  fi
fi

mkdir -p "$OUT"
git -C "$SRC" archive --format=tar "$REF" | tar -x -C "$OUT"
echo "exported $(git -C "$SRC" rev-parse --short "$REF^{tree}") (tree) to $OUT"

if [ -n "$SLUG" ]; then
  owner=${SLUG%%/*}
  # grep exits 1 when nothing matches (a tree with no placeholders left); that must not end the export
  { grep -rIl --exclude-dir=showcases -e 'github.com/mikebmac86/pviz_oss' -e '@mikebmac86' "$OUT" 2>/dev/null || true; } | while IFS= read -r f; do
    sed -i -e "s#github.com/mikebmac86/pviz_oss#github.com/$SLUG#g" -e "s#@mikebmac86#@$owner#g" "$f"
  done
  echo "placeholders replaced with $SLUG"
fi

# ---- gates ------------------------------------------------------------------------------------------------------
fails=0
gate() {  # label, matcher (E = line by line; Ezl = whole files, listing them), regex, extra grep args...; DROP = matches to ignore
  local label=$1 mode=$2 re=$3; shift 3
  local outf errf rc=0 hits
  outf=$(mktemp); errf=$(mktemp)
  # a grep that cannot run (bad pattern, unsupported option, locale) must FAIL the gate, never pass it
  LC_ALL=C grep -rIn"$mode" "$@" -e "$re" "$OUT" >"$outf" 2>"$errf" || rc=$?
  if [ "$rc" -gt 1 ]; then
    echo "GATE ERROR $label: grep failed: $(head -1 "$errf" | cut -c1-120)"; fails=$((fails + 1))
  else
    hits=$(tr '\0' '\n' < "$outf" | { if [ -n "${DROP:-}" ]; then grep -vE -e "$DROP" || true; else cat; fi; } | cut -c1-150 | head -8)
    if [ -n "$hits" ]; then
      echo "GATE FAIL  $label"; echo "$hits" | sed -e "s#^$OUT/##" -e 's/^/    /'; fails=$((fails + 1))
    else
      echo "gate ok    $label"
    fi
  fi
  rm -f "$outf" "$errf"
}
SELF=(--exclude=export_clean.sh --exclude=oss_export_test.sh)
gate "no placeholders or unfinished markers" E \
  'github\.com/OWNER/REPO|@mikebmac86\b|\[INSERT CONTACT METHOD\]|Pending legal review|DRAFT pending legal review' \
  --exclude-dir=showcases --exclude-dir=.git "${SELF[@]}"
# the user name is assembled so that this file does not contain it
U="mbm""93"
gate "no local user name" E "$U" --exclude-dir=.git "${SELF[@]}" --exclude=package-lock.json
# home paths: the showcases quote other projects' source, which has such strings; elsewhere only the sanitized "user"
# placeholder (C:\\Users\\user\\) is allowed
DROP='C:\\\\?Users\\\\?user\\\\?|/Users/user/' \
gate "no local home path outside the showcase data" E 'C:\\\\?Users\\\\?[A-Za-z]|/Users/[a-z][a-z0-9_.-]+/' --exclude-dir=showcases --exclude-dir=.git "${SELF[@]}" --exclude=package-lock.json
# private keys: a header followed by key material, in a real PEM file (newline) or in JSON/text (escaped \\n); whole-file match
gate "no private key blocks" Ezl '-----BEGIN [A-Z ]*PRIVATE KEY-----([[:space:]]|\\\\n|\\\\r)*[A-Za-z0-9+/]{40,}' --exclude-dir=.git "${SELF[@]}"
gate "no secret-shaped strings" E \
  'AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{50,}|xox[baprs]-[A-Za-z0-9-]{10,}|(sk|rk)_live_[A-Za-z0-9]{20,}|glpat-[A-Za-z0-9_-]{20,}' \
  --exclude-dir=.git "${SELF[@]}" --exclude=test_sanitization.py   # that test holds deliberately fake keys

# ---- report ------------------------------------------------------------------------------------------------------
set +e +o pipefail   # the report is informational: a missing folder or a closed pipe must not end the export
files=$(find "$OUT" -type f -not -path "$OUT/.git/*" | wc -l)
echo "files: $files, size: $(du -sh "$OUT" | cut -f1)"
echo "largest top-level areas:"; du -sk "$OUT"/* "$OUT"/.github 2>/dev/null | sort -rn | head -6 | awk '{printf "  %6.1f MB  %s\n", $1/1024, $2}' | sed "s#$OUT/##"
echo "zip archives: $(find "$OUT" -name '*.zip' | wc -l), largest single file: $(find "$OUT" -type f -not -path "$OUT/.git/*" -printf '%s %p\n' | sort -rn | head -1 | awk '{printf "%.1f MB", $1/1048576}')"

set -eo pipefail
if [ "$fails" -gt 0 ]; then
  if [ "$DRY" = 1 ]; then echo "dry run: $fails gate(s) would fail"; exit 0; fi
  rm -rf "$OUT/.git" 2>/dev/null || true
  echo "export_clean: $fails gate(s) failed; no repository was created. The files are in $OUT for inspection." >&2
  exit 1
fi
if [ "$DRY" = 1 ]; then echo "dry run: all gates pass; nothing committed"; exit 0; fi

# ---- one commit --------------------------------------------------------------------------------------------------
git -C "$OUT" init -q -b main
git -C "$OUT" config core.autocrlf false
git -C "$OUT" config user.name "$A_NAME"; git -C "$OUT" config user.email "$A_MAIL"
# -f: the exported tree has its own .gitignore, and a plain `add` would skip every tracked file it matches (the demo
# archives match *.zip); the source repository tracks them, so the public copy must too.
git -C "$OUT" add -A -f
want=$(find "$OUT" -type f -not -path "$OUT/.git/*" | wc -l); got=$(git -C "$OUT" ls-files | wc -l)
if [ "$want" != "$got" ]; then
  rm -rf "$OUT/.git" 2>/dev/null || true
  die "the commit would hold $got of the $want exported files; no repository was created"
fi
git -C "$OUT" commit -q -m "$MSG"
git -C "$OUT" gc -q 2>/dev/null || true
echo "committed $(git -C "$OUT" rev-parse --short HEAD) as $A_NAME; .git is $(du -sh "$OUT/.git" | cut -f1); nothing was pushed"
