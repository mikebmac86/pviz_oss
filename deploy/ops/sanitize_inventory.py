#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""deploy/ops/sanitize_inventory.py - remove credential-bearing values from the live inventory.

live_inventory.sh pipes its JSON document through this filter. Every string in the
document is checked; values that can carry credentials are removed, not partially redacted:

  * URLs with user-info (scheme://user:pass@host...): everything between "://" and the
    LAST "@" of the token becomes <redacted>, so passwords containing "/", "@", ":", "%",
    "?", "#" or other URL characters cannot survive;
  * the value after a credential or connection option (-a, -p, --pass, --password,
    --requirepass, --token, --api-key, --auth, -u, --user, --uri, --url, -U, --username,
    -d, --dbname), as "--opt value", "--opt=value", or as the next element of an argv array;
  * NAME=value assignments whose name looks secret (TOKEN, SECRET, PASSWORD, PASSWD, PASS,
    PWD, KEY, DSN, CREDENTIAL, AUTH) or ends in _URL/_URI;
  * last resort: a string that still contains "scheme://...@" or a known secret prefix is
    replaced whole by <removed: possible credential>.

Fails closed: if the input is not valid JSON, it prints an error object and exits 1, so an
unsanitized document is never written.
usage: ... | python3 sanitize_inventory.py > live-inventory.json
"""
import json
import re
import sys

URL_USERINFO = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*://)[^\s\"'<>]*@")
CRED_OPTS = ("-a", "-p", "--pass", "--password", "--requirepass", "--token", "--api-key", "--auth",
             "-u", "--user", "--uri", "--url", "-U", "--username", "-d", "--dbname")
OPT_VALUE = re.compile(r"(?:(?<=\s)|^)(" + "|".join(re.escape(o) for o in CRED_OPTS) + r")(=|\s+)(\"[^\"]*\"|'[^']*'|\S+)")
SECRET_NAME = r"[A-Za-z_][A-Za-z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|PASS|PWD|KEY|DSN|CREDENTIAL|AUTH|_URL|_URI)[A-Za-z0-9_]*"
ASSIGN = re.compile(r"\b(" + SECRET_NAME + r")=(\"[^\"]*\"|'[^']*'|\S+)", re.I)
LEFTOVER = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^\s\"'<>]*@|sk_live|sk_test|whsec_|AKIA[0-9A-Z]{12}|eyJ[A-Za-z0-9_-]{10,}\.")


def clean_str(s):
    s = URL_USERINFO.sub(r"\1<redacted>@", s)
    s = OPT_VALUE.sub(lambda m: f"{m.group(1)}{m.group(2)}<masked>", s)
    s = ASSIGN.sub(lambda m: f"{m.group(1)}=<masked>", s)
    if LEFTOVER.search(s.replace("<redacted>@", "")):
        return "<removed: possible credential>"
    return s


def walk(v):
    if isinstance(v, str):
        return clean_str(v)
    if isinstance(v, list):
        out, mask_next = [], False
        for x in v:
            if mask_next and isinstance(x, str):
                out.append("<masked>")
                mask_next = False
                continue
            mask_next = isinstance(x, str) and x.strip() in CRED_OPTS
            out.append(walk(x))
        return out
    if isinstance(v, dict):
        return {k: walk(x) for k, x in v.items()}
    return v


def main():
    raw = sys.stdin.read()
    try:
        doc = json.loads(raw)
    except ValueError as e:
        print(json.dumps({"error": f"inventory could not be parsed for sanitizing ({type(e).__name__}); nothing written"}))
        return 1
    print(json.dumps(walk(doc), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
