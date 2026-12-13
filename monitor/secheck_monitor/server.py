"""GET /status and /healthz, nothing that changes anything."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler


def make_handler(watchdog):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?")[0].rstrip("/") or "/"
            if path == "/healthz":
                self._send(200, {"ok": True})
            elif path in ("/status", "/"):
                self._send(200, watchdog.status())
            else:
                self._send(404, {"error": "not found"})

        def _send(self, code: int, body: dict):
            data = json.dumps(body, indent=2).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *args):  # one line per request would drown the readings
            pass

    return Handler
