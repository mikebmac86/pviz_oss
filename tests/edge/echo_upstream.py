# SPDX-License-Identifier: AGPL-3.0-only
"""Upstream stand-in for the edge test: answers every request with what it received (JSON)."""
import http.server
import json


class Echo(http.server.BaseHTTPRequestHandler):
    def _answer(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        body = json.dumps({
            "peer": self.client_address[0],
            "x_forwarded_for": self.headers.get("X-Forwarded-For"),
            "cf_connecting_ip": self.headers.get("CF-Connecting-IP"),
            "path": self.path,
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _answer

    def log_message(self, *a):
        pass


http.server.ThreadingHTTPServer(("0.0.0.0", 8000), Echo).serve_forever()
