# SPDX-License-Identifier: AGPL-3.0-only
"""Static check of next.config.ts redirects: no destination may match any redirect SOURCE
case-insensitively (Next matches sources case-insensitively), i.e. no loops and no chains."""
import re, sys
src = open(sys.argv[1], encoding="utf-8").read()
pairs = re.findall(r'source:\s*"([^"]+)"\s*,\s*destination:\s*"([^"]+)"', src)
simple = [(s, d) for s, d in pairs if ":" not in s and "*" not in s and "(" not in s]
print(f"redirects: {len(pairs)} ({len(simple)} literal)")
bad = 0
for s, d in pairs:
    for s2, d2 in simple:
        if d.lower() == s2.lower():
            bad += 1
            print(f"CHAIN/LOOP: {s} -> {d} matches the source of {s2} -> {d2}")
    if s.lower() == d.lower():
        bad += 1; print(f"SELF: {s} -> {d}")
print("problems:", bad)
sys.exit(1 if bad else 0)
