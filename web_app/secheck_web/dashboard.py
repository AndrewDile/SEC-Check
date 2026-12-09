"""The /dashboard page: a summary of the latency records in timing.py.

It's served by the Web App but only behind Caddy, which asks for the same password as /logs and
then names the signed-in user in the X-Dashboard-User header (overwriting any the client sent).
Without that header every /dashboard path answers 404, so it can't be reached by going around
Caddy, e.g. on the Web App's own port.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .timing import TimingStore
from .web import Response, json_response, redirect, static_file

DASHBOARD = "/dashboard"
PROXY_HEADER = "X-Dashboard-User"  # set by Caddy after basic auth (Caddyfile)
FILES = Path(__file__).resolve().parent / "dashboard_static"


class Dashboard:
    def __init__(self, timings: TimingStore, files: Path = FILES):
        self.timings = timings
        self.files = files

    def handle(self, method: str, path: str, headers: Any) -> Response:
        if not (headers.get(PROXY_HEADER) if headers else ""):
            return _not_found(path)
        if method not in ("GET", "HEAD"):
            return json_response(
                405, {"Error": "METHOD_NOT_ALLOWED", "Message": f"{method} is not supported."}
            )
        if path == DASHBOARD:
            return redirect(DASHBOARD + "/")
        rest = path[len(DASHBOARD) :]
        if rest == "/summary":
            return json_response(200, self.timings.summary())
        if not rest.startswith("/"):
            return _not_found(path)
        return static_file(self.files, rest[1:] or "index.html") or _not_found(path)


def _not_found(path: str) -> Response:
    return json_response(404, {"Error": "NOT_FOUND", "Message": f"No endpoint at {path}."})
