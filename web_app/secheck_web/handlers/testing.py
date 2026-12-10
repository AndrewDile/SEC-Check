"""Test mode, read by the sign-in page and by Caddy (see test_mode.py). Changed at /dashboard."""

from __future__ import annotations

from typing import Any, Dict

from ..errors import WebAppError
from ..test_mode import OFF_MESSAGE
from . import Context, Request, extension


@extension("GET", "/test-mode", auth=False, note="Whether test mode is on (dev mode and /system)")
def read_test_mode(ctx: Context, req: Request) -> Dict[str, Any]:
    return {"Test_Mode": ctx.test_mode.on}


@extension(
    "GET",
    "/test-mode/gate",
    auth=False,
    note="Caddy asks before each /system request (forward_auth): 200 with test mode on, else 403",
)
def gate(ctx: Context, req: Request) -> Dict[str, Any]:
    if not ctx.test_mode.on:
        raise WebAppError("TESTING_DISABLED", OFF_MESSAGE)
    return {"Test_Mode": True}
