"""Login mode: log in, create an account and log out, through the Core API's /users.

Proof of concept. The Core API records who is authenticated (/users AUTH, LOGOUT and the
Authenticated field, with a timeout that restarts on each request). The browser then names
the user (X-User) and says it is in login mode (X-Sign-In: password); app.py checks that user
is still authenticated on every request. Dev mode (pick a user, no password) skips all of this.
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

from ..errors import invalid
from . import Context, Request, User, can_decide, extension


def _credentials(body: Any) -> Tuple[str, str]:
    name = body.get("Username") if isinstance(body, dict) else None
    password = body.get("Password") if isinstance(body, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise invalid("Username is required.")
    if not isinstance(password, str) or not password:
        raise invalid("Password is required.")
    return name.strip(), password


def _signed_in(ctx: Context, user: Dict[str, Any]) -> Dict[str, Any]:
    name, teams = str(user["Username"]), list(user.get("Teams") or [])
    return {"User": name, "Teams": teams, "Can_Decide": can_decide(ctx, User(name, teams))}


@extension("POST", "/login", auth=False, note="Log in with a password (Core /users AUTH)")
def login(ctx: Context, req: Request) -> Dict[str, Any]:
    name, password = _credentials(req.json)
    return _signed_in(ctx, ctx.core.user_authenticate(None, name, password))


@extension("POST", "/register", auth=False, note="Create an account (Core /users NEW), then log in")
def register(ctx: Context, req: Request):
    name, password = _credentials(req.json)
    ctx.core.user_new(None, name, password)
    return 201, _signed_in(ctx, ctx.core.user_authenticate(None, name, password))


@extension("POST", "/logout", auth=False, note="Log out the X-User user (Core /users LOGOUT)")
def logout(ctx: Context, req: Request) -> Dict[str, Any]:
    name = req.headers.get("X-User") if req.headers else None
    if not name:
        raise invalid("X-User is required.")
    ctx.core.user_logout(None, name)
    return {"Status": "Logged out"}
