# SPDX-License-Identifier: AGPL-3.0-only
"""Assertions over run_edge_tests.sh output. usage: check_edge.py <out_dir>; exit 1 on any failure."""
import json
import sys
from pathlib import Path

out = Path(sys.argv[1])
rows = [json.loads(line) for line in (out / "results.jsonl").read_text().splitlines() if line.strip()]
keys = (out / "limiter-keys.txt").read_text().split()
SUB = "172.31.250"
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok), detail))


def find(scenario, base_part, *args):
    for r in rows:
        if r["scenario"] == scenario and base_part in r["base"] and tuple(r["args"]) == args:
            return r["result"]
    raise KeyError((scenario, base_part, args))


pre_u, pre_cf = find("echo", ".11:", "7.7.7.7"), find("echo", ".11:", "198.51.100.1")
new_u, new_cf = find("echo", ".12:", "7.7.7.7"), find("echo", ".12:", "198.51.100.1")
# Evaluation (recorded, not asserted): how the pre-P2a edge forwards. With Caddy v2.11 an untrusted client's
# X-Forwarded-For is already replaced by its address, but every visitor arriving through Cloudflare is
# forwarded as the Cloudflare edge address (all of them would share one rate-limit identity).
check("evaluation: pre-P2a edge, untrusted client -> upstream X-Forwarded-For", True, pre_u["x_forwarded_for"])
check("evaluation: pre-P2a edge, CF client -> upstream X-Forwarded-For", True, pre_cf["x_forwarded_for"])
check("P2a edge: untrusted client's spoofed XFF/CF-Connecting-IP discarded",
      new_u["x_forwarded_for"] == f"{SUB}.100", new_u)
check("P2a edge: Cloudflare client -> visitor address from CF-Connecting-IP",
      new_cf["x_forwarded_for"] == "198.51.100.1", new_cf)

check("rotating spoofed headers via edge do not evade signup limit",
      find("signups", ".10:") == [202, 202, 202, 429], find("signups", ".10:"))
check("visitor behind Cloudflare limited by its own address",
      find("signups", ".10:", "198.51.100.1") == [202, 202, 202, 429], find("signups", ".10:", "198.51.100.1"))
check("a second visitor behind the same Cloudflare edge is distinguished",
      find("one-signup", ".10:", "198.51.100.2") == 202)
check("direct untrusted request to the API cannot bypass with forwarding headers",
      find("signups", ".20:") == [202, 202, 202, 429], find("signups", ".20:"))
check("independent route counter: login not limited by signup budget",
      find("login-after-signups", ".10:", "198.51.100.1") == 401)
import re
idents = {k.split(":")[2] for k in keys if k.startswith("fastapi-limiter:route:")}
# .50 itself appears for requests the "Cloudflare" peer sent without CF-Connecting-IP (body/origin probes):
# Caddy then uses the TCP peer, as it should. No client-chosen value may appear.
check("limiter identities are exactly the real clients",
      idents == {f"{SUB}.100", f"{SUB}.101", f"{SUB}.50", "198.51.100.1", "198.51.100.2"}, sorted(idents))
check("no spoofed forwarding value became an identity",
      not [k for k in keys if re.search(r":(203\.0\.113|192\.0\.2|6\.6\.6\.6|7\.7\.7\.7)", k)], keys)
key_re = re.compile(r"^fastapi-limiter:route:[0-9a-f.:]+:(GET|POST|PATCH|PUT|DELETE):/[^:]*:\d+/\d+$")
check("limiter keys are per client, method, route template and limit",
      keys and all(key_re.match(k) for k in keys), keys)


b = find("bodies", ".10:")
check("auth body 15KB reaches the API", b["auth_15KB"] in (401, 422), b)
check("auth body 17KB refused 413 at edge", b["auth_17KB"] == 413, b)
check("auth chunked 20KB refused 413 at edge", b["auth_20KB_chunked"] == 413, b)
check("API body 60KB reaches the API", b["jobs_60KB"] in (401, 422), b)
check("API body 70KB refused 413 at edge", b["jobs_70KB"] == 413, b)
check("API chunked 100KB refused 413 at edge", b["jobs_100KB_chunked"] == 413, b)
check("contact 1MB refused 413 at edge", b["contact_1MB"] == 413, b)
check("retired Stripe webhook path has the API limit (100KB refused 413 at edge)", b["webhook_100KB"] == 413, b)

pe, pa = find("paths", ".10:"), find("paths", ".20:")
for p in ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect", "/internal/llm-report", "/health",
          "/health/ready"]:
    check(f"edge answers 404 itself for {p}", pe[p]["status"] == 404 and pe[p]["server"] == "Caddy", pe[p])
for p in ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"]:
    check(f"API itself does not serve {p}", pa[p]["status"] == 404, pa[p])
check("robots.txt and API root still served through edge", pe["/robots.txt"]["status"] == 200 and pe["/"]["status"] == 200)

o = find("origin", ".10:")
check("cross-site Origin refused through edge", o["https://evil.example"] == 403 and o["null"] == 403, o)
check("allowed Origin reaches auth (401 for a bogus cookie)", o["https://pvizgenerator.com"] == 401, o)

failed = [c for c in checks if not c[1]]
for name, ok, detail in checks:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   [{detail}]" if detail != "" and (not ok or name.startswith('evaluation')) else ""))
print(f"\nEDGE CHECKS: {len(checks) - len(failed)} passed, {len(failed)} failed")
sys.exit(1 if failed else 0)
