"""The /dashboard page: a summary of the latency records in timing.py, and the test mode switch
(test_mode.py).

It's served by the Web App but only behind Caddy, which asks for the same password as /logs and
then names the signed-in user in the X-Dashboard-User header (overwriting any the client sent).
Without that header every /dashboard path answers 404, so it can't be reached by going around
Caddy, e.g. on the Web App's own port.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .core_client import CoreClient
from .errors import WebAppError
from .test_mode import TestMode
from .timing import TimingStore
from .web import Response, json_response, redirect, static_file

DASHBOARD = "/dashboard"
# The teams Reset database can recreate, with their usual members: the same as the UI tests'
# TEAM_FIXTURE (ui_tests/ui_base.py). The Core API's own reset leaves no teams.
SAMPLE_TEAMS = {
    "LEGAL": ["carol", "core-gateway", "dana"],
    "CYBER1": ["alice", "core-gateway", "dana"],
    "CYBER2": ["bob", "core-gateway"],
}
PROXY_HEADER = "X-Dashboard-User"  # set by Caddy after basic auth (Caddyfile)
FILES = Path(__file__).resolve().parent / "dashboard_static"


class Dashboard:
    def __init__(
        self,
        timings: TimingStore,
        test_mode: TestMode,
        core: Optional[CoreClient] = None,
        files: Path = FILES,
    ):
        self.timings = timings
        self.test_mode = test_mode
        self.core = core
        self.files = files

    def handle(self, method: str, path: str, headers: Any, body: bytes = b"") -> Response:
        user = headers.get(PROXY_HEADER) if headers else ""
        if not user:
            return _not_found(path)
        if path == DASHBOARD + "/test-mode":
            return self._test_mode(method, user, body)
        if path == DASHBOARD + "/reset":
            return self._reset(method, user, body)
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

    def _test_mode(self, method: str, user: str, body: bytes) -> Response:
        """GET: the switch, and who changed it when. PUT {"Test_Mode": true|false}: change it."""
        if method in ("GET", "HEAD"):
            return json_response(200, self.test_mode.view())
        if method != "PUT":
            return json_response(
                405, {"Error": "METHOD_NOT_ALLOWED", "Message": f"{method} is not supported."}
            )
        try:
            wanted = json.loads(body or b"null").get("Test_Mode")
        except (ValueError, AttributeError):
            wanted = None
        if not isinstance(wanted, bool):
            return json_response(
                400, {"Error": "INVALID_DATA", "Message": 'Send {"Test_Mode": true or false}.'}
            )
        return json_response(200, self.test_mode.set(wanted, by=user))

    def _reset(self, method: str, user: str, body: bytes) -> Response:
        """POST {"Confirm": "RESET", "Sample_Teams": true|false}: wipe the real data through the Core
        API's /reset, then, with Sample_Teams, recreate SAMPLE_TEAMS. It's called inside Docker, not
        through Caddy's /system, so it works with test mode off too."""
        if method != "POST":
            return json_response(
                405, {"Error": "METHOD_NOT_ALLOWED", "Message": f"{method} is not supported."}
            )
        try:
            request = json.loads(body or b"null")
            confirm, sample_teams = request.get("Confirm"), request.get("Sample_Teams", False)
        except (ValueError, AttributeError):
            confirm, sample_teams = None, False
        if not isinstance(sample_teams, bool):
            return json_response(
                400, {"Error": "INVALID_DATA", "Message": "Sample_Teams must be true or false."}
            )
        if confirm != "RESET":
            return json_response(
                400,
                {"Error": "INVALID_DATA", "Message": 'Send {"Confirm": "RESET"} to wipe the data.'},
            )
        steps: list = []
        try:
            self.core.reset(steps)
            if sample_teams:
                for team, members in SAMPLE_TEAMS.items():
                    self.core.team_new(steps, team)
                    for member in members:
                        self.core.team_add_user(steps, team, member)
        except WebAppError as exc:
            out = exc.to_body()
            if steps:  # the reset went through; a sample team didn't
                out["Message"] = (
                    "The data was reset, but not every sample team was recreated: %s"
                    % (out.get("Message"))
                )
                out["Completed_Steps"] = steps
            return json_response(exc.status, out)
        teams = list(SAMPLE_TEAMS) if sample_teams else []
        print(
            f"[webapp] database reset by {user}" + (", sample teams recreated" if teams else ""),
            file=sys.stderr,
            flush=True,
        )
        at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        return json_response(
            200,
            {"Status": "Database reset", "Reset_By": user, "Reset_At": at, "Sample_Teams": teams},
        )


def _not_found(path: str) -> Response:
    return json_response(404, {"Error": "NOT_FOUND", "Message": f"No endpoint at {path}."})
