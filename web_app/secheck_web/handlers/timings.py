"""Latency records from the browser, for the /dashboard page (see timing.py)."""

from __future__ import annotations

from typing import Any, Dict, Tuple

from . import Context, Request, extension


@extension(
    "POST",
    "/timings",
    auth=False,
    note="One user action's timing from app.js, summarized at /dashboard (timing.py)",
)
def record_timing(ctx: Context, req: Request) -> Tuple[int, Dict[str, Any]]:
    ctx.timings.add(req.json)
    return 202, {"Status": "Recorded"}
