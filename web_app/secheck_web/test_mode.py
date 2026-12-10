"""Test mode: the switch on the /dashboard page that keeps the deployment open for testing.

On (the default, and again after every restart):
- Caddy lets /system (the Core API, which takes no credentials) through. Other teams' testers
  and our own need it.
- The sign-in page offers dev mode (pick any user, no password).

Off:
- Caddy refuses /system: before passing on each request it asks GET /webapp/v1/test-mode/gate
  (forward_auth in the Caddyfile), which answers 403 TESTING_DISABLED.
- Dev mode is refused (app.py), and /webapp/v1/dev/users answers 404. Only password login works.

The switch is kept in memory, so a restart turns test mode back on.
"""

from __future__ import annotations

import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

OFF_MESSAGE = (
    "Testing is switched off on this deployment, so the Core API (/system) isn't open. "
    "Its team can turn test mode back on at /dashboard."
)
DEV_MODE_OFF = "Dev mode is switched off on this deployment. Log in with a password."


class TestMode:
    """Thread-safe on/off switch, with who changed it last and when."""

    __test__ = False  # not a test case, despite the name

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._on = True
        self._changed_at = time.time()
        self._changed_by: Optional[str] = None  # None: the default at startup

    @property
    def on(self) -> bool:
        return self._on

    def set(self, on: bool, by: str) -> Dict[str, Any]:
        with self._lock:
            if on != self._on:
                self._on, self._changed_at, self._changed_by = on, time.time(), by
                state = "on" if on else "off"
                print(f"[webapp] test mode turned {state} by {by}", file=sys.stderr, flush=True)
        return self.view()

    def view(self) -> Dict[str, Any]:
        """For the dashboard: the state, and who changed it when."""
        with self._lock:
            changed = datetime.fromtimestamp(self._changed_at, timezone.utc)
            return {
                "Test_Mode": self._on,
                "Changed_At": changed.isoformat(timespec="seconds").replace("+00:00", "Z"),
                "Changed_By": self._changed_by,
            }
