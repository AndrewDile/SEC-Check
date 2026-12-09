"""The web app's code coverage over a UI test run, printed after the results.

The web app counts the lines its requests run (web_app/secheck_web/line_coverage.py), and the
Core API's /test/report collects them. So, like test.sh's ci-total window, the first test opens a
test session that no request joins, and when Python exits (after unittest has printed its
results) its report is read and the web app's part printed. Turn it off with UI_COVERAGE=off.

It counts every request the web app answered in that time, so your own clicking in a browser
during the run counts too.
"""

from __future__ import annotations

import atexit
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
from typing import Optional

ENABLED = os.environ.get("UI_COVERAGE", "on").lower() not in ("off", "0", "false", "no")
_session: Optional[str] = None
_started = False


def _call(url: str, body: Optional[dict] = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def _error(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        try:
            return "HTTP %d: %s" % (exc.code, json.loads(exc.read()).get("message", ""))
        except ValueError:
            return "HTTP %d" % exc.code
    return str(getattr(exc, "reason", exc))


def start(core_url: str) -> None:
    """Open the coverage window, once per run. Never fails a test."""
    global _session, _started
    if _started or not ENABLED:
        return
    _started = True
    session = "ui-tests-" + secrets.token_hex(4)
    try:
        _call(core_url + "/test/setup", {"session_id": session})
    except (urllib.error.URLError, OSError, ValueError) as exc:
        print(
            "\nWeb app code coverage: not measured; /test/setup failed (%s)." % _error(exc),
            file=sys.stderr,
        )
        return
    _session = session
    atexit.register(_report, core_url)


# Why the web app wasn't measured, and what to do about it
HINTS = {
    "HTTP 401": "set WEBAPP_INBOUND_TOKEN in .env (see .env.example), then "
    "docker compose up -d --build api web_app",
    "not configured": "the Core API has no WEB_APP_INTERNAL_URL (docker-compose.yml sets it)",
    "CODE_COVERAGE=off": "the web app has CODE_COVERAGE=off",
    "HTTP 409": "the web app restarted during the run; run the tests again",
}


def summarize(code: dict) -> str:
    """The web app's line from /test/report's coverage.code."""
    basis = code.get("basis") or ""
    found = re.search(r"\bweb app (\d+)/(\d+)", basis)
    if found:
        covered, total = int(found.group(1)), int(found.group(2))
        percent = 100.0 * covered / total if total else 0.0
        return "Web app code coverage: %d/%d lines (%.1f%%) of the code inside its functions." % (
            covered,
            total,
            percent,
        )
    missing = re.search(r"\bweb app \(([^)]*)\)", basis)
    reason = missing.group(1) if missing else "not in the report"
    hint = next((h for key, h in HINTS.items() if reason.startswith(key)), None)
    return "Web app code coverage: not measured (%s).%s" % (
        reason,
        " To fix: %s." % hint if hint else "",
    )


def _report(core_url: str) -> None:
    try:
        report = _call(core_url + "/test/report?session_id=" + _session)
        line = summarize(report["coverage"]["code"])
        if report.get("metrics", {}).get("ended") == "idle":
            line += " The window ended early: the run was longer than SESSION_IDLE_MINUTES."
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as exc:
        line = "Web app code coverage: couldn't read /test/report (%s)." % _error(exc)
    print("\n" + line, file=sys.stderr, flush=True)
