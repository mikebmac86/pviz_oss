# SPDX-License-Identifier: AGPL-3.0-only
"""Edge-test client. usage: probe.py <scenario> <base-url> [args...]; prints one JSON object.

Runs inside a container with a fixed address on the isolated edge network (see run_edge_tests.sh).
Synthetic addresses only (RFC 5737 documentation ranges); no request leaves the network.
"""
import http.client
import json
import sys
import uuid
from urllib.parse import urlsplit


def req(base, method, path, headers=None, body=None, chunked=False):
    """One request; the body is sent in pieces so an early 413 (edge stops reading) is still observed."""
    u = urlsplit(base)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=30)
    h = dict(headers or {})
    body = body or b""
    if chunked:
        h["Transfer-Encoding"] = "chunked"
    elif body or method in ("POST", "PUT", "PATCH"):
        h["Content-Length"] = str(len(body))
    c.putrequest(method, path)
    for k, v in h.items():
        c.putheader(k, v)
    c.endheaders()
    try:
        for i in range(0, len(body), 4096):
            part = body[i:i + 4096]
            c.send(b"%x\r\n" % len(part) + part + b"\r\n" if chunked else part)
        if chunked:
            c.send(b"0\r\n\r\n")
    except (BrokenPipeError, ConnectionResetError):
        pass                                  # the server already answered and closed
    r = c.getresponse()
    data = r.read()
    out = {"status": r.status, "server": r.getheader("Server"), "body": data[:300].decode("utf-8", "replace")}
    c.close()
    return out


def signup(base, headers):
    body = json.dumps({"email": f"edge-{uuid.uuid4().hex[:10]}@example.com", "password": "test-only-Passw0rd"})
    return req(base, "POST", "/auth/signup", {**headers, "Content-Type": "application/json"}, body.encode())["status"]


def main():
    scenario, base, *args = sys.argv[1:]
    if scenario == "echo":                       # what the upstream receives
        out = req(base, "GET", "/whoami", {"X-Forwarded-For": "6.6.6.6", "CF-Connecting-IP": args[0]})
        res = json.loads(out["body"]) if out["status"] == 200 else out
    elif scenario == "signups":                  # 4 signups, rotating spoofed forwarding headers
        cf = args[0] if args else None
        res = [signup(base, {"X-Forwarded-For": f"203.0.113.{i}", **({"CF-Connecting-IP": cf} if cf else
                                                                       {"CF-Connecting-IP": f"192.0.2.{i}"})})
               for i in range(4)]
    elif scenario == "one-signup":
        res = signup(base, {"CF-Connecting-IP": args[0]})
    elif scenario == "login-after-signups":      # separate route counter: login is not limited by signup
        res = req(base, "POST", "/auth/login", {"Content-Type": "application/json", "CF-Connecting-IP": args[0]},
                  json.dumps({"email": "nobody@example.com", "password": "wrong-password"}).encode())["status"]
    elif scenario == "bodies":                   # request-body limits
        pad = lambda n: json.dumps({"email": "a@example.com", "password": "x" * n}).encode()
        res = {
            "auth_15KB": req(base, "POST", "/auth/login", {"Content-Type": "application/json"}, pad(15 * 1024))["status"],
            "auth_17KB": req(base, "POST", "/auth/login", {"Content-Type": "application/json"}, pad(17 * 1024))["status"],
            "auth_20KB_chunked": req(base, "POST", "/auth/login", {"Content-Type": "application/json"},
                                     pad(20 * 1024), chunked=True)["status"],
            "jobs_60KB": req(base, "POST", "/jobs/github", {"Content-Type": "application/json"}, b"{" + b" " * 60 * 1024 + b"}")["status"],
            "jobs_70KB": req(base, "POST", "/jobs/github", {"Content-Type": "application/json"}, b"{" + b" " * 70 * 1024 + b"}")["status"],
            "jobs_100KB_chunked": req(base, "POST", "/jobs/github", {"Content-Type": "application/json"},
                                      b"{" + b" " * 100 * 1024 + b"}", chunked=True)["status"],
            "contact_1MB": req(base, "POST", "/api/contact", {"Content-Type": "application/json"}, b"x" * 1024 * 1024)["status"],
            "webhook_100KB": req(base, "POST", "/billing/stripe-webhook", {"Content-Type": "application/json"},
                                 b"{" + b" " * 100 * 1024 + b"}")["status"],
        }
    elif scenario == "paths":                    # paths the edge must not expose
        res = {p: (lambda o: {"status": o["status"], "server": o["server"]})(req(base, "GET", p))
               for p in ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect", "/internal/llm-report",
                         "/health", "/health/ready", "/robots.txt", "/"]}
    elif scenario == "origin":
        res = {o: req(base, "POST", "/auth/logout", {"Origin": o, "Cookie": "pviz_auth=x"})["status"]
               for o in ["https://evil.example", "null", "https://pvizgenerator.com"]}
    else:
        raise SystemExit(f"unknown scenario {scenario}")
    print(json.dumps({"scenario": scenario, "base": base, "args": args, "result": res}))


main()
