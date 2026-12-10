"""The Web App: spec-driven routing, auth, validation and error handling.

Routes come from contracts/webapp_api.json. For every spec operation the app:
  1. checks the signed-in user (unless the route is marked public),
  2. validates path parameters, query parameters and the JSON body against the
     spec (any failure -> 400 INVALID_DATA),
  3. calls the handler registered under the operation's operationId.
"""

from __future__ import annotations

import json
import sys
import time
import traceback
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlsplit

from .config import Settings
from .core_client import CURRENT_USER, CoreClient
from .dashboard import DASHBOARD, Dashboard
from .errors import WebAppError, invalid
from .handlers import EXTENSIONS, OPERATIONS, Context, Request, User
from .membership import Memberships
from .test_mode import DEV_MODE_OFF
from .timing import CORE_TIME, CoreTime, server_timing
from .validation import Spec, coerce_query
from .web import Response, Router, json_response, parse_cookies, redirect, static_file

SESSION_COOKIE = "secheck_session"  # matches securitySchemes.sessionCookie in the spec
SIGN_IN_HEADER = "X-Sign-In"  # "password" in login mode; otherwise dev mode


class WebApp:
    def __init__(
        self,
        settings: Settings,
        core: Optional[CoreClient] = None,
        context: Optional[Context] = None,
    ):
        self.settings = settings
        self.log_requests = settings.log_requests
        self.spec = Spec.load(settings.webapp_contract)
        self.base = self.spec.base_path() or "/webapp/v1"
        self.core = core or CoreClient(
            settings.core_api_url, settings.core_timeout_seconds, settings.core_use_system_proxy
        )
        self.ctx = context or Context(settings=settings, core=self.core)
        if self.ctx.memberships is None:
            self.ctx.memberships = Memberships(self.ctx.core)
        # Browser timing records, test mode and the database reset, at /dashboard
        self.dashboard = Dashboard(self.ctx.timings, self.ctx.test_mode, self.ctx.core)
        self.router = Router()
        self.missing_handlers: List[str] = []
        self.unused_handlers: List[str] = []
        self._build_routes()

    # ------------------------------------------------------------------ routing
    def _build_routes(self) -> None:
        used = set()
        for path, method, op, item in self.spec.operations():
            op_id = op.get("operationId") or f"{method.upper()} {path}"
            handler = OPERATIONS.get(op_id)
            if handler is None:
                self.missing_handlers.append(op_id)
                handler = _not_implemented(op_id)
            else:
                used.add(op_id)
            self.router.add(
                method, self.base + path, handler, op=op, path_item=item, auth=True, spec=True
            )
        for ext in EXTENSIONS:
            self.router.add(
                ext["method"], self.base + ext["path"], ext["handler"], auth=ext["auth"], spec=False
            )
        self.unused_handlers = sorted(set(OPERATIONS) - used)

    # ------------------------------------------------------------------ entry point
    def handle(self, method: str, target: str, headers: Any, body: bytes) -> Response:
        """Answer one request. Web App API responses carry a Server-Timing header with this
        request's time here and how much of it was spent waiting on the Core API."""
        # One server thread can answer many requests on a kept-alive connection, and Caddy reuses
        # its connections for different visitors: start every request with nobody signed in, so
        # an earlier request's user is never sent to the Core API as X-User.
        CURRENT_USER.set("")
        path = urlsplit(target).path
        if path.startswith(DASHBOARD):
            return self.dashboard.handle(method, path, headers, body)
        if not path.startswith(self.base + "/"):
            return self._handle(method, target, headers, body)
        core = CoreTime()
        CORE_TIME.set(core)
        started = time.perf_counter()
        status, out_headers, payload = self._handle(method, target, headers, body)
        total_ms = (time.perf_counter() - started) * 1000
        out_headers["Server-Timing"] = server_timing(total_ms, core)
        return status, out_headers, payload

    def _handle(self, method: str, target: str, headers: Any, body: bytes) -> Response:
        url = urlsplit(target)
        path = url.path
        if method == "GET" and path in ("", "/"):
            return redirect("/app/")
        if method in ("GET", "HEAD") and (path == "/app" or path.startswith("/app/")):
            if path == "/app":
                return redirect("/app/")
            found = static_file(self.settings.static_dir, path[len("/app/") :] or "index.html")
            return found or json_response(
                404, {"Error": "NOT_FOUND", "Message": f"No file at {path}."}
            )
        if method == "GET" and path == "/openapi.json":
            return json_response(200, self.spec.doc)
        try:
            route, params, path_exists = self.router.match(method, path)
            if route is None:
                if path_exists:
                    raise WebAppError("METHOD_NOT_ALLOWED", f"{method} is not supported on {path}.")
                raise WebAppError("NOT_FOUND", f"No endpoint at {path}.")
            req = Request(method=method, path=path, path_params=params, headers=headers)
            if route.meta.get("auth", True):
                req.user = self._authenticate(headers)
                CURRENT_USER.set(req.user.name)
            req.json = self._parse_body(body)
            if route.meta.get("spec"):
                self._validate(route.meta["op"], route.meta["path_item"], req, url.query)
            else:
                req.query = {k: v[-1] for k, v in parse_qs(url.query).items()}
            result = route.handler(self.ctx, req)
            status, payload = result if isinstance(result, tuple) else (200, result)
            return json_response(status, payload)
        except WebAppError as exc:
            return json_response(exc.status, exc.to_body())
        except Exception:
            traceback.print_exc(file=sys.stderr)
            return json_response(
                500,
                {
                    "Error": "INTERNAL_ERROR",
                    "Message": "Unexpected server error; see the server log.",
                },
            )

    # ------------------------------------------------------------------ helpers
    def _authenticate(self, headers: Any) -> User:
        """The X-User header or secheck_session cookie names the user (gap G-6). In login mode
        (X-Sign-In: password) they must still be authenticated in the Core API; in dev mode any
        Core API user is accepted (or a settings.json user while the Core API is down), but only
        while test mode is on (test_mode.py)."""
        name = (headers.get("X-User") if headers else None) or parse_cookies(
            headers.get("Cookie") if headers else None
        ).get(SESSION_COOKIE)
        if not name:
            raise WebAppError("UNAUTHORIZED", "Sign in to continue.")
        if (headers.get(SIGN_IN_HEADER) or "").lower() == "password":
            return self._logged_in(name)
        if not self.ctx.test_mode.on:
            raise WebAppError("UNAUTHORIZED", DEV_MODE_OFF)
        try:
            teams = list(self.ctx.core.user_get(None, name).get("Teams") or [])
        except WebAppError as exc:
            if exc.error == "USER_DNE":
                raise WebAppError("UNAUTHORIZED", f"Unknown user {name}.")
            if name not in self.settings.users:
                raise
            teams = []  # Core API unreachable: the request itself reports that if it needs Core
        return User(name=name, teams=teams)

    def _logged_in(self, name: str) -> User:
        """Login mode: any Core API user who is still authenticated. Asking as that user (X-User)
        also restarts their timeout in the Core API."""
        CURRENT_USER.set(name)
        try:
            user = self.ctx.core.user_get(None, name)
        except WebAppError as exc:
            if exc.error in ("UPSTREAM_UNAVAILABLE", "TIMEOUT"):
                raise
            raise WebAppError("UNAUTHORIZED", "Log in to continue.")  # no such user any more
        if not user.get("Authenticated"):
            raise WebAppError("UNAUTHORIZED", "You have been logged out. Log in again.")
        return User(name=name, teams=list(user.get("Teams") or []))

    @staticmethod
    def _parse_body(body: bytes) -> Any:
        if not body or not body.strip():
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise invalid("Request body is not valid JSON.")

    def _validate(
        self, op: Dict[str, Any], path_item: Dict[str, Any], req: Request, raw_query: str
    ) -> None:
        errors: List[str] = []
        query = parse_qs(raw_query, keep_blank_values=False)
        for param in self.spec.parameters(op, path_item):
            name, where = param["name"], param["in"]
            schema = self.spec.resolve(param.get("schema") or {})
            if where == "path":
                errors += self.spec.validate(req.path_params.get(name), schema, name)
            elif where == "query":
                if name in query:
                    value = coerce_query(query[name][-1], schema)
                    errors += self.spec.validate(value, schema, name)
                    req.query[name] = value
                elif param.get("required"):
                    errors.append(f"{name} is required")
                elif "default" in schema:
                    req.query[name] = schema["default"]
        schema = self.spec.request_schema(op)
        if schema is not None:
            if req.json is None:
                if self.spec.request_body_required(op):
                    errors.append("A JSON request body is required")
            else:
                errors += self.spec.validate(req.json, schema)
        if errors:
            raise invalid("; ".join(errors[:5]) + ".")


def _not_implemented(op_id: str):
    def handler(ctx: Context, req: Request):
        raise WebAppError(
            "NOT_IMPLEMENTED", f"Operation {op_id} is in the spec but has no handler yet."
        )

    return handler
