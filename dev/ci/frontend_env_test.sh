#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/ci/frontend_env_test.sh - deploy/ops/make_frontend_env.sh and frontend_env_check.sh: the frontend's environment
# file holds the allowed variables and nothing else, values are never printed, and deploy.sh runs the check before it
# changes anything. No Docker. usage: (no arguments)
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
make="$repo/deploy/ops/make_frontend_env.sh"; chk="$repo/deploy/ops/frontend_env_check.sh"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
fails=0
check() { local label=$1; shift; if "$@"; then echo "PASS  $label"; else echo "FAIL  $label"; fails=$((fails + 1)); fi; }
absent() { ! grep -q -- "$1" "$2"; }

JWT="jwt-secret-value-0123456789abcdef0123456789abcdef"
DB="postgresql://pviz:very-secret-db-password@db.internal:5432/pviz"
# a prod.env like the real one: CRLF line endings, comments, many secrets
printf '%s\r\n' "# Frontend" "NEXT_PUBLIC_API_BASE_URL=https://api.example.test" "" "PVIZ_API_INTERNAL_URL=http://api:8000" \
  "DATABASE_URL=$DB" "JWT_SECRET_KEY=$JWT" "AWS_SECRET_ACCESS_KEY=aws-secret-key-value-xyz" "GITHUB_CLIENT_SECRET=gh-oauth-secret" \
  "PVIZ_GITHUB_TOKEN_KEY=fernet-key-value-abc" "PVIZ_SMTP_PASSWORD=smtp-password-value" "PVIZ_AUTH_MW_FALLBACK_ME=false" \
  "PVIZ_AUTH_MW_ENFORCE_VERIFIED=true" > "$tmp/prod.env"

PVIZ_PROD_ENV="$tmp/prod.env" PVIZ_FRONTEND_ENV_OUT="$tmp/frontend.env" bash "$make" > "$tmp/make.out" 2>&1; rc=$?
check "make_frontend_env succeeds on a CRLF prod.env"                 test "$rc" = 0 -a -f "$tmp/frontend.env"
check "frontend.env holds the allowed variables that prod.env has"    test "$(sed 's/=.*//' "$tmp/frontend.env" | sort | tr '\n' ' ')" = "JWT_SECRET_KEY PVIZ_API_INTERNAL_URL PVIZ_AUTH_MW_ENFORCE_VERIFIED PVIZ_AUTH_MW_FALLBACK_ME "
check "values are copied exactly, without carriage returns"          grep -qx "JWT_SECRET_KEY=$JWT" "$tmp/frontend.env"
check "no carriage return in the file"                               test "$(tr -cd '\r' < "$tmp/frontend.env" | wc -c)" = 0
for secret in "$DB" "aws-secret-key-value-xyz" "gh-oauth-secret" "fernet-key-value-abc" "smtp-password-value"; do :; done
check "no other secret reaches frontend.env"                         bash -c "! grep -qE 'DATABASE_URL|AWS_|GITHUB_|SMTP|TOKEN_KEY|very-secret|fernet-key' '$tmp/frontend.env'"
check "the generator prints names, never a value"                    absent "$JWT" "$tmp/make.out"
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) check "(mode 600 is not testable on Windows)" true ;; *) check "frontend.env is mode 600" test "$(stat -c %a "$tmp/frontend.env")" = 600 ;; esac

PVIZ_PROD_ENV="$tmp/prod.env" PVIZ_FRONTEND_ENV_OUT="$tmp/frontend.env" bash "$make" > "$tmp/make2.out" 2>&1; rc=$?
check "it refuses to overwrite without --force"                      test "$rc" = 2
PVIZ_PROD_ENV="$tmp/prod.env" PVIZ_FRONTEND_ENV_OUT="$tmp/frontend.env" bash "$make" --force > /dev/null 2>&1; rc=$?
check "--force replaces it"                                          test "$rc" = 0
printf 'DATABASE_URL=x\n' > "$tmp/nojwt.env"
PVIZ_PROD_ENV="$tmp/nojwt.env" PVIZ_FRONTEND_ENV_OUT="$tmp/o2.env" bash "$make" > "$tmp/make3.out" 2>&1; rc=$?
check "a prod.env without JWT_SECRET_KEY writes nothing"             test "$rc" = 1 -a ! -e "$tmp/o2.env"

bash "$chk" "$tmp/frontend.env" > "$tmp/c1.out" 2>&1; check "the check accepts the generated file"              test "$?" = 0
printf 'JWT_SECRET_KEY=%s\nDATABASE_URL=%s\nNEXT_PUBLIC_X=1\n' "$JWT" "$DB" > "$tmp/bad.env"
bash "$chk" "$tmp/bad.env" > "$tmp/c2.out" 2>&1; rc=$?
check "the check refuses a file that names DATABASE_URL"             test "$rc" = 1 -a "$(grep -c DATABASE_URL "$tmp/c2.out")" -ge 1
check "...and prints no value"                                       bash -c "! grep -qE 'very-secret|$JWT' '$tmp/c2.out'"
printf 'JWT_SECRET_KEY=a\r\nNEXT_PUBLIC_SITE_URL=https://x.test\r\nNEXT_PUBLIC_ANYTHING=1\r\nNODE_ENV=production\r\n' > "$tmp/ok2.env"
bash "$chk" "$tmp/ok2.env" > /dev/null 2>&1; check "NEXT_PUBLIC_*, NODE_ENV and CRLF are accepted"               test "$?" = 0
printf 'PVIZ_API_INTERNAL_URL=http://api:8000\n' > "$tmp/nokey.env"
bash "$chk" "$tmp/nokey.env" > /dev/null 2>&1; check "a file without JWT_SECRET_KEY is refused"                test "$?" = 1
bash "$chk" "$tmp/does-not-exist.env" > /dev/null 2>&1; check "a missing file is refused (exit 2)"                test "$?" = 2
printf 'export DATABASE_URL=x\nJWT_SECRET_KEY=a\n' > "$tmp/exp.env"
bash "$chk" "$tmp/exp.env" > /dev/null 2>&1; check "an exported forbidden variable is still caught"            test "$?" = 1

# deploy.sh and compose: structure only (deploy.sh itself needs a droplet)
d="$repo/deploy/deploy.sh"
fe=$(grep -n 'frontend_env_check.sh" "\$FE_ENV"' "$d" | head -1 | cut -d: -f1); ck=$(grep -n '^if \[ "\$CHECK" = 1 \]; then' "$d" | head -1 | cut -d: -f1)
check "deploy.sh runs the frontend env check before the --check exit" test -n "$fe" -a -n "$ck" -a "${fe:-9999}" -lt "${ck:-0}"
check "deploy.sh refuses prod.env as the frontend's file"            grep -q 'the frontend env file is prod.env' "$d"
check "compose defaults the frontend to frontend.env"                grep -q 'PVIZ_FRONTEND_ENV_FILE:-../env/frontend.env' "$repo/deploy/docker-compose.yml"
check "compose no longer defaults it to prod.env"                    bash -c "! grep -q 'PVIZ_FRONTEND_ENV_FILE:-../env/prod.env' '$repo/deploy/docker-compose.yml'"

if [ "$fails" = 0 ]; then echo "frontend_env: all checks passed"; else echo "frontend_env: $fails FAILED"; fi
exit "$fails"
