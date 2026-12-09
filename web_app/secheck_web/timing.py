"""Latency timing for the /dashboard page.

Two halves:

- Server side: each Web App API request is timed, along with every Core API call it makes
  (core_client.py adds to the request's CoreTime). The response's Server-Timing header reports
  both, so the browser can split its wait into this server's work and the Core API's.
- Browser side: app.js times each user action from the click to the repainted page, adds the
  Server-Timing figures of the requests it made, and sends one record to POST /timings. The
  records are kept here, in memory, and summarized for the dashboard.

The Core API isn't changed: its time, as seen from here, includes the database and the hop
between the containers.
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List, Optional

from .errors import WebAppError, invalid


# ------------------------------------------------------------------ server side
@dataclass
class CoreTime:
    """The Core API calls made while handling one Web App request."""

    ms: float = 0.0
    calls: int = 0


CORE_TIME: ContextVar[Optional[CoreTime]] = ContextVar("core_time", default=None)


def add_core_call(ms: float) -> None:
    """Called by the Core API client after each call (successful or not)."""
    current = CORE_TIME.get()
    if current is not None:
        current.ms += ms
        current.calls += 1


def server_timing(total_ms: float, core: CoreTime) -> str:
    """The Server-Timing header: this request's whole time here (webapp, which includes the
    Core API calls), the time spent waiting on the Core API (core), and how many calls that was
    (corecalls). app.js reads it."""
    return (
        f'webapp;dur={total_ms:.1f};desc="Web app", '
        f'core;dur={core.ms:.1f};desc="Core API", '
        f'corecalls;desc="{core.calls}"'
    )


# ------------------------------------------------------------------ records from the browser
MAX_RECORDS = 5000
MAX_PER_MINUTE = 600  # records accepted per minute, from everyone together
MAX_MS = 10 * 60 * 1000.0  # 10 minutes
ACTION_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.:#/-]{0,63}$")
COMPONENTS = ("Browser_ms", "Network_ms", "WebApp_ms", "Core_ms")


def _ms(body: Dict[str, Any], key: str) -> float:
    value = body.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise invalid(f"{key} must be a number of milliseconds.")
    if not 0 <= value <= MAX_MS:
        raise invalid(f"{key} must be between 0 and {MAX_MS:.0f}.")
    return float(value)


def _count(body: Dict[str, Any], key: str, low: int, high: int) -> int:
    value = body.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise invalid(f"{key} must be a whole number from {low} to {high}.")
    return value


def parse_record(body: Any) -> Dict[str, Any]:
    """Check one record from app.js. The browser can't be trusted, so this only rejects values
    that can't be real: the parts must add up to the total."""
    if not isinstance(body, dict):
        raise invalid("The body must be a JSON object.")
    action = body.get("Action")
    if not isinstance(action, str) or not ACTION_NAME.match(action):
        raise invalid("Action must be 1-64 letters, digits, spaces or _ . : # / -.")
    record: Dict[str, Any] = {"Action": action, "Total_ms": _ms(body, "Total_ms")}
    for key in COMPONENTS:
        record[key] = _ms(body, key)
    record["Requests"] = _count(body, "Requests", 1, 100)
    record["Core_Calls"] = _count(body, "Core_Calls", 0, 1000)
    parts = sum(record[k] for k in COMPONENTS)
    if abs(parts - record["Total_ms"]) > 1 + 0.01 * record["Total_ms"]:
        raise invalid("Browser_ms, Network_ms, WebApp_ms and Core_ms must add up to Total_ms.")
    return record


def _percentile(sorted_values: List[float], p: float) -> float:
    """Nearest-rank percentile of an ascending list."""
    rank = max(1, math.ceil(p * len(sorted_values)))
    return sorted_values[rank - 1]


def _iso(seconds: float) -> str:
    when = datetime.fromtimestamp(seconds, timezone.utc)
    return when.isoformat(timespec="seconds").replace("+00:00", "Z")


class TimingStore:
    """The last MAX_RECORDS records, in memory. Thread-safe."""

    def __init__(self, max_records: int = MAX_RECORDS, max_per_minute: int = MAX_PER_MINUTE):
        self._records: Deque[Dict[str, Any]] = deque(maxlen=max_records)
        self._recent: Deque[float] = deque()  # arrival times in the last minute, for the cap
        self._max_per_minute = max_per_minute
        self._lock = threading.Lock()
        self.started = time.time()

    def add(self, body: Any) -> Dict[str, Any]:
        record = parse_record(body)
        now = time.time()
        with self._lock:
            while self._recent and self._recent[0] <= now - 60:
                self._recent.popleft()
            if len(self._recent) >= self._max_per_minute:
                raise WebAppError(
                    "RATE_LIMITED", "Too many timing records; try again in a minute.", status=429
                )
            self._recent.append(now)
            record["At"] = now
            self._records.append(record)
        return record

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            records = list(self._records)
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for r in records:
            groups.setdefault(r["Action"], []).append(r)
        actions = [self._summarize(name, rs) for name, rs in groups.items()]
        actions.sort(key=lambda a: (-a["Median_ms"], a["Action"]))  # slowest first
        return {
            "Since": _iso(records[0]["At"] if records else self.started),
            "Server_Started": _iso(self.started),
            "Records": len(records),
            "Max_Records": self._records.maxlen,
            "Overall": self._summarize("All actions", records) if records else None,
            "Actions": actions,
        }

    @staticmethod
    def _summarize(name: str, records: List[Dict[str, Any]]) -> Dict[str, Any]:
        totals = sorted(r["Total_ms"] for r in records)
        n = len(records)
        average = {key: round(sum(r[key] for r in records) / n, 1) for key in COMPONENTS}
        slowest = max(average, key=lambda key: average[key])
        return {
            "Action": name,
            "Count": n,
            "Median_ms": round(_percentile(totals, 0.5), 1),
            "P95_ms": round(_percentile(totals, 0.95), 1),
            "Max_ms": round(totals[-1], 1),
            "Average": average,
            "Slowest_Component": slowest[: -len("_ms")],
            "Average_Requests": round(sum(r["Requests"] for r in records) / n, 1),
            "Average_Core_Calls": round(sum(r["Core_Calls"] for r in records) / n, 1),
        }
