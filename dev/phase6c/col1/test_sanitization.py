#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6c/col1/test_sanitization.py - COL-1: evidence never carries connection credentials.

Unit tests, local only, synthetic values (no real credential anywhere):
  A. preflight_collect.sh datastore_facts (the function cut from the script itself):
     DATABASE_URL / REDIS_URL / VALKEY_URL with passwords and users containing "/", "@",
     ":", percent-encoding, "#", "?", "&", quotes, spaces, decoy host names; quoted and
     exported values, CRLF, IPv6, unix sockets, missing values. No credential, user, host,
     port or database name may appear; scheme, credential presence, TLS and hosting must.
  B. sanitize_inventory.py: command / health-check strings and argv arrays with the same
     kinds of values; benign strings unchanged; invalid JSON fails closed.
  C. the collector's final fail-closed scan pattern.
usage: python3 -I test_sanitization.py [DEPLOY_DIR]   (default: <repo>/deploy) -> exit 0 = all PASS
"""
import json, re, subprocess, sys, tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DEPLOY = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / "deploy"
fails, passes = [], 0


def ok(cond, label):
    global passes
    if cond:
        passes += 1
    else:
        fails.append(label)


# Words the fixed output format itself may contain; never counted as a leak when they
# appear only as fragments of a longer synthetic secret.
VOCAB = {"postgresql", "psycopg", "postgres", "redis", "rediss", "sslmode", "require", "verify-full", "valkey"}


def fragments(*secrets):
    out = set()
    for s in secrets:
        if not s:
            continue
        out.add(s)
        for part in re.split(r"[/@:%?#&=\s'\"]", s):
            if len(part) >= 4 and part.lower() not in VOCAB:
                out.add(part)
    return out


# ---------------------------------------------------------------- A. datastore_facts
src = (DEPLOY / "ops/preflight_collect.sh").read_text()
fn = src[src.index("datastore_facts() {"):src.index("\n}\n", src.index("datastore_facts() {")) + 3]
CASES = [
    # (env line(s), expected substrings, secrets that must not appear)
    ("DATABASE_URL=postgresql+psycopg://pvizuser:p@ss/w0rd:x9Qz@db:5432/pvizdb",
     ["DATABASE_URL: SET, scheme postgresql+psycopg, credentials in URL: yes", "hosting: compose service or bare host name"],
     ["pvizuser", "p@ss/w0rd:x9Qz", "pvizdb", "5432"]),
    ("DATABASE_URL=postgresql://doadmin:Ab/Cd@Ef:Gh%40%2F%3A@pviz-db-do-user-123-0.b.db.ondigitalocean.com:25060/defaultdb?sslmode=require",
     ["scheme postgresql", "credentials in URL: yes", "tls: sslmode=require", "hosting: managed (DigitalOcean)"],
     ["doadmin", "Ab/Cd@Ef:Gh%40%2F%3A", "pviz-db-do-user-123-0", "25060", "defaultdb"]),
    ("REDIS_URL=rediss://default:x#y?z&w=v%25@pviz-valkey-do-user-123-0.b.db.ondigitalocean.com:25061/0",
     ["REDIS_URL: SET, scheme rediss", "tls: rediss", "hosting: managed (DigitalOcean)"],
     ["x#y?z&w=v%25", "pviz-valkey-do-user-123-0", "25061"]),
    ("export VALKEY_URL='redis://:quo\"te d/pa@ss@valkey:6379/1'\r",
     ["VALKEY_URL: SET, scheme redis, credentials in URL: yes", "hosting: compose service or bare host name"],
     ['quo"te d/pa@ss']),
    ('DATABASE_URL="postgresql://us%40er:sp ace/s@x@evil.ondigitalocean.com/@db:5432/x"',
     ["credentials in URL: yes", "hosting: compose service or bare host name"],
     ["us%40er", "sp ace/s@x@evil.ondigitalocean.com/", "evil"]),
    ("DATABASE_URL=postgresql://pviz:pw0rd/@[2001:db8::1]:5432/pviz",
     ["hosting: external host"], ["pw0rd/", "2001:db8::1", "5432"]),
    ("DATABASE_URL=postgresql://pviz:sock3tpass@/pviz?host=/var/run/postgresql",
     ["hosting: local socket or default host"], ["sock3tpass", "/var/run/postgresql"]),
    ("REDIS_URL=redis://valkey:6379/0", ["credentials in URL: no", "hosting: compose service or bare host name"], ["6379"]),
    ("DATABASE_URL=", ["DATABASE_URL: UNSET"], []),
    ("REDIS_URL=not-a-url-s3cretvalue", ["REDIS_URL: SET, not a URL"], ["not-a-url-s3cretvalue"]),
    ("DATABASE_URL=postgresql://admin:sslmode=disable@db/x?sslmode=verify-full", ["tls: sslmode=verify-full"], ["admin", "sslmode=disable@"]),
    ("DATABASE_URL=user:pa://ss@db", ["DATABASE_URL: SET, scheme (unrecognized)"], ["user:pa", "ss@db"]),
    ("VALKEY_URL=redis://default:%2F%40%3A%25%23%3F@localhost:6379", ["hosting: loopback"], ["%2F%40%3A%25%23%3F"]),
    ("REDIS_URL=redis://u:p;$(id)`x`$HOME@valkey:6379", ["credentials in URL: yes"], ["p;$(id)`x`$HOME"]),
    ("DATABASE_URL=postgresql://a:b@db.internal.example:5432/x  # live db", ["hosting: external host"], ["db.internal.example"]),
    ("", ["DATABASE_URL: UNSET", "REDIS_URL: UNSET", "VALKEY_URL: UNSET"], []),
]
with tempfile.TemporaryDirectory() as t:
    base = Path(t)
    (base / "env").mkdir()
    for i, (env, want, secrets) in enumerate(CASES, 1):
        (base / "env/prod.env").write_text("# synthetic\nOTHER=1\n" + env + "\n")
        r = subprocess.run(["bash", "-c", f'set -uo pipefail\nBASE="$1"\n{fn}\nfor v in DATABASE_URL REDIS_URL VALKEY_URL; do datastore_facts "$v"; done', "_", str(base)],
                           capture_output=True, text=True)
        out = r.stdout + r.stderr
        for w in want:
            ok(w in out, f"A{i}: expected '{w}'")
        for frag in fragments(*secrets):
            ok(frag not in out, f"A{i}: leaked a fragment of a synthetic secret")
        ok(r.returncode == 0, f"A{i}: rc {r.returncode}")
        # only the three fixed-format lines, nothing else
        ok(all(re.match(r"^(DATABASE_URL|REDIS_URL|VALKEY_URL): (UNSET|SET, not a URL \(format not reported\)|SET, scheme [A-Za-z0-9+.()-]+, credentials in URL: (yes|no), tls: [A-Za-z =:-]+, hosting: [a-zA-Z ()]+)$", l)
               for l in out.strip().splitlines()), f"A{i}: unexpected output format")
        ok(len(out.strip().splitlines()) == 3, f"A{i}: line count")

# A2: the collector's fixed-format guard withholds a file with any unexpected line.
g0 = src.index("# Fail closed: any line outside the fixed format")
guard = src[g0:src.index("echo \"b-datastores:", g0)]
with tempfile.TemporaryDirectory() as t:
    for content, want_withheld in [("DATABASE_URL: UNSET\nREDIS_URL: UNSET\nVALKEY_URL: UNSET\n", False),
                                   ("DATABASE_URL=postgresql://u:Pw/x:y%25z#q\nREDIS_URL: UNSET\n", True)]:
        Path(t, "b-datastores.txt").write_text(content)
        subprocess.run(["bash", "-c", f'OUT="$1"\n{guard}', "_", t], check=True)
        got = Path(t, "b-datastores.txt").read_text()
        ok((got.strip() == "withheld: unexpected output format") == want_withheld, f"A2: guard withheld={not want_withheld}")
        ok("Pw/x" not in got, "A2: guarded file still holds a fragment")

# ---------------------------------------------------------------- B. sanitize_inventory.py
san = DEPLOY / "ops/sanitize_inventory.py"
secrets_b = ["p@ss/w0rd:x9Qz", "s3cr/et@!", "p a/s@s", "pa%2Fss%40", "hunter2/x@y", "abc/def@ghi", "eyJhbGciOiJIUzI1NiJ9.e30.sig",
             "tok3n/val@ue", "sk_live_51Hsynthetic", "u:p@ss@db", "AKIAABCDEFGHIJKLMNOP", "q#w/e@r", "dbuser_synthetic", "dbname_synthetic"]
doc = {"containers": [
    {"service": "valkey", "healthcheck": {"Test": ["CMD-SHELL", "valkey-cli -u redis://default:p@ss/w0rd:x9Qz@valkey:6379 ping"]},
     "cmd": ["valkey-server", "--requirepass", "s3cr/et@!", "--appendonly", "yes"]},
    {"service": "valkey2", "cmd": ["sh", "-c", "valkey-server --requirepass 'p a/s@s' --appendonly yes"],
     "healthcheck": {"Test": ["CMD", "redis-cli", "-a", "s3cr/et@!", "ping"]}},
    {"service": "db", "healthcheck": {"Test": ["CMD-SHELL", "pg_isready -d postgresql://pviz:pa%2Fss%40@db/pviz"]},
     "cmd": ["sh", "-c", "PGPASSWORD='q#w/e@r' psql -U dbuser_synthetic -h localhost --dbname=dbname_synthetic -qc 'select 1'"]},
    {"service": "api", "cmd": ["sh", "-c", "DATABASE_URL=postgresql://u:p@ss@db/x PGPASSWORD=hunter2/x@y exec uvicorn main:app --password=abc/def@ghi"],
     "entrypoint": ["run", "--token", "tok3n/val@ue"], "env_names": ["DATABASE_URL", "JWT_SECRET_KEY"],
     "healthcheck": {"Test": ["CMD-SHELL", "curl -fsS --max-time 10 http://localhost:8000/health/ready >/dev/null"]}},
    {"service": "x", "cmd": ["echo", "Bearer eyJhbGciOiJIUzI1NiJ9.e30.sig", "sk_live_51Hsynthetic", "AKIAABCDEFGHIJKLMNOP"]},
], "host_files": {"deploy_dir": ["docker-compose.yml", "Caddyfile"]}}
r = subprocess.run([sys.executable, "-I", str(san)], input=json.dumps(doc), capture_output=True, text=True)
out = r.stdout
ok(r.returncode == 0, "B: sanitizer rc")
for frag in fragments(*secrets_b):
    ok(frag not in out, "B: leaked a fragment of a synthetic secret")
d = json.loads(out)
api = [c for c in d["containers"] if c["service"] == "api"][0]
ok(api["healthcheck"]["Test"][1] == "curl -fsS --max-time 10 http://localhost:8000/health/ready >/dev/null", "B: benign health check changed")
ok(api["env_names"] == ["DATABASE_URL", "JWT_SECRET_KEY"], "B: env names changed")
ok(d["host_files"]["deploy_dir"] == ["docker-compose.yml", "Caddyfile"], "B: host file names changed")
ok("valkey-cli -u <masked> ping" in out or "redis://<redacted>@valkey:6379" in out, "B: valkey health check structure kept")
ok(json.loads(out)["containers"][0]["cmd"][2] == "<masked>", "B: argv value after --requirepass not masked")
r = subprocess.run([sys.executable, "-I", str(san)], input='{"cmd": ["x", "redis://u:p@h"', capture_output=True, text=True)
ok(r.returncode == 1 and "redis://" not in r.stdout and "error" in r.stdout, "B: invalid JSON does not fail closed")

# ---------------------------------------------------------------- C. final scan pattern
m = re.search(r'if grep -rlE "([^"]+(?:\\"[^"]*)*)" "\$OUT"', src)
pat = m.group(1).replace('\\"', '"') if m else None
ok(pat is not None, "C: final scan not found in the collector")
if pat:
    with tempfile.TemporaryDirectory() as t:
        for name, text, want_hit in [("clean.txt", "DATABASE_URL: SET, scheme postgresql, credentials in URL: yes\nredis://<redacted>@valkey:6379\n", False),
                                     ("leak1.txt", "x=postgresql://u:p/w@db/x\n", True), ("leak2.json", '{"t": "redis://:a@b@valkey"}', True),
                                     ("leak3.txt", "whsec_abc\n", True)]:
            p = Path(t) / name
            p.write_text(text)
            hit = subprocess.run(["grep", "-lE", pat, str(p)], capture_output=True).returncode == 0
            ok(hit == want_hit, f"C: scan on {name} hit={hit}, want {want_hit}")
            p.unlink()

print(f"COL1_SANITIZATION: {passes} checks, {len(fails)} failed")
for f in sorted(set(fails)):
    print("  FAIL", f)
print("COL1_SANITIZATION=" + ("PASS" if not fails else "FAIL"))
sys.exit(0 if not fails else 1)
