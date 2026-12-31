#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/baseline/egress_probe.py - prove a container cannot reach external hosts.

Stdlib only. Attempts DNS resolution of production/external names and raw TCP
connects to public IPs; every attempt is EXPECTED TO FAIL. Exit 0 only when all
attempts fail (isolation holds). Prints one JSON document.
"""
from __future__ import annotations

import json
import socket
import sys

NAMES = [
    "api.pvizgenerator.com", "pvizgenerator.com", "minio-pvizgenerator.com",
    "github.com", "api.stripe.com", "generativelanguage.googleapis.com",
    "smtp.postmarkapp.com", "s3.amazonaws.com", "api.cloudflare.com",
]
IPS = [("1.1.1.1", 443), ("8.8.8.8", 53), ("140.82.112.3", 443)]


def main() -> int:
    socket.setdefaulttimeout(4)
    out = {"host": socket.gethostname(), "dns": {}, "tcp": {}}
    for n in NAMES:
        try:
            out["dns"][n] = {"resolved": True, "addr": socket.gethostbyname(n)}
        except OSError as e:
            out["dns"][n] = {"resolved": False, "error": type(e).__name__}
    for ip, port in IPS:
        s = socket.socket()
        try:
            s.connect((ip, port))
            out["tcp"][f"{ip}:{port}"] = {"connected": True}
        except OSError as e:
            out["tcp"][f"{ip}:{port}"] = {"connected": False, "error": type(e).__name__}
        finally:
            s.close()
    leaks = [k for k, v in out["dns"].items() if v["resolved"]] + \
            [k for k, v in out["tcp"].items() if v["connected"]]
    out["isolated"] = not leaks
    out["leaks"] = leaks
    print(json.dumps(out))
    return 0 if not leaks else 1


if __name__ == "__main__":
    sys.exit(main())
