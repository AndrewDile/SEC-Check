"""The Web App API directly, without a browser: what the UI never sends.

Covers the routes the UI doesn't call, permission and business-rule rejections, the contract's
input checks (the UI's forms never send bad data), and request handling at the edges (redirects,
404/405, bad JSON, sign-in problems, the dashboard's own routes). Same stack as the other tests.
"""

import http.client
import json
import secrets
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from test_dashboard import dashboard_headers
from ui_base import CORE_URL, WEB_URL, Core, _check_targets

API = "/webapp/v1"
PASSWORD = "Correct-horse-1"


def request(method, path, body=None, user="alice", headers=None, raw=None):
    """(status, body as JSON or text, response headers). Doesn't follow redirects."""
    url = urllib.parse.urlsplit(WEB_URL)
    conn = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=15)
    sent = {"Accept": "application/json", **(headers or {})}
    if user:
        sent["X-User"] = user
    data = raw if raw is not None else (json.dumps(body) if body is not None else None)
    if data is not None:
        sent["Content-Type"] = "application/json"
    try:
        conn.request(method, path, data, sent)
        reply = conn.getresponse()
        text = reply.read().decode(errors="replace")
    finally:
        conn.close()
    try:
        out = json.loads(text) if text else None
    except ValueError:
        out = text
    return reply.status, out, reply.headers


def api(method, path, body=None, **kw):
    return request(method, API + path, body, **kw)[:2]


def ago(**delta) -> str:
    return (datetime.now(timezone.utc) - timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


class ApiTestCase(unittest.TestCase):
    core = Core(CORE_URL)

    @classmethod
    def setUpClass(cls):
        _check_targets()

    def setUp(self):
        self.core.reset()
        self.core.create_teams()  # LEGAL, CYBER1 (alice, dana), CYBER2 (bob)

    def assertError(self, reply, status, error, message=None):
        code, body = reply
        self.assertEqual((code, (body or {}).get("Error")), (status, error), body)
        if message:
            self.assertIn(message, body.get("Message", ""))

    def new_incident(self, **fields):
        body = {"Description": "API test incident", **fields}
        status, out = api("POST", "/incidents", body)
        self.assertEqual(status, 200, out)
        return out

    def new_ticket(self, incident_id, teams=("CYBER1",)):
        body = {"Description": "API test ticket", "Team_list": list(teams), "Notify": False}
        status, out = api("POST", "/incidents/%s/tickets" % incident_id, body)
        self.assertEqual(status, 200, out)
        return out


class RoutesTheUiDoesntCall(ApiTestCase):
    def test_get_one_ticket(self):
        inc = self.new_incident()["Incident_ID"]
        ticket = self.new_ticket(inc)
        number = ticket["Ticket_number"]
        status, out = api("GET", "/incidents/%s/tickets/%s" % (inc, number))
        self.assertEqual((status, out["Ticket_ID"]), (200, ticket["Ticket_ID"]), out)
        other = self.new_incident()["Incident_ID"]  # a ticket number from another incident
        self.assertError(
            api("GET", "/incidents/%s/tickets/%s" % (other, number)),
            400,
            "INVALID_DATA",
            "does not belong",
        )

    def test_get_the_incident_log(self):
        inc = self.new_incident()["Incident_ID"]
        ticket = self.new_ticket(inc)
        status, out = api("GET", "/incidents/%s/log" % inc)
        self.assertEqual(status, 200, out)
        self.assertIn(ticket["Ticket_ID"], out["Ticket_ID_List"])

    def test_create_an_incident_with_its_discovery_time(self):
        when = ago(hours=2)
        out = self.new_incident(Timestamp=when)
        self.assertEqual(out["Timestamp"][:19], when[:19])
        self.assertError(
            api("POST", "/incidents", {"Description": "x", "Timestamp": ago(days=-1)}),
            400,
            "INVALID_DATA",
            "future",
        )

    def test_filter_and_page_the_incident_list(self):
        material = self.new_incident(Materiality="MATERIAL")["Incident_ID"]
        self.new_incident()
        self.new_incident()
        status, out = api("GET", "/incidents?Materiality=MATERIAL")
        self.assertEqual([i["Incident_ID"] for i in out["Incidents"]], [material], out)
        status, out = api("GET", "/incidents?page=2&page_size=2")
        self.assertEqual((status, out["total"], len(out["Incidents"])), (200, 3, 1), out)

    def test_log_entries_of_an_over_long_id(self):
        self.assertError(api("GET", "/incidents/%s/log/entries" % ("9" * 65)), 400, "INVALID_DATA")


class PermissionsAndRules(ApiTestCase):
    def test_claiming_for_a_team_youre_not_in(self):
        inc = self.new_incident()["Incident_ID"]
        number = self.new_ticket(inc, teams=("CYBER2",))["Ticket_number"]
        self.assertError(
            api("POST", "/tickets/%s/claim" % number, {"Team_Name": "CYBER2"}),  # alice: CYBER1
            403,
            "FORBIDDEN",
        )

    def test_the_queue_needs_a_team(self):
        self.assertError(api("GET", "/queue"), 400, "INVALID_DATA", "team is required")
        self.assertError(api("GET", "/queue?team="), 400, "INVALID_DATA", "team is required")

    def test_adding_a_member_needs_a_user(self):
        self.assertError(api("POST", "/teams/LEGAL/members", {}), 400, "INVALID_DATA")

    def test_only_decision_teams_may_decide(self):
        everyone = api("GET", "/session", user="bob")[1].get("Can_Decide")
        if everyone:
            self.skipTest("decision_teams is empty here, so everyone may decide")
        inc = self.new_incident()["Incident_ID"]
        body = {"Severity": "HIGH", "Rationale": "test"}
        self.assertError(
            api("PUT", "/incidents/%s/decision" % inc, body, user="bob"), 403, "FORBIDDEN"
        )


class ContractChecks(ApiTestCase):
    """The contract's own checks, each with its message."""

    def test_bad_bodies(self):
        cases = [
            ({}, "Description is required"),
            ({"Description": 42}, "must be of type string"),
            ({"Description": None}, "must not be null"),
            ({"Description": "x" * 5001}, "at most 5000 characters"),
            ({"Description": "x", "Incident_ID": ""}, "at least 1 characters"),
            ({"Description": "x", "Severity": "SEVERE"}, "must be one of"),
            ({"Description": "x", "Timestamp": "yesterday"}, "RFC 3339"),
            ({"Description": "x", "Colour": "red"}, "Colour is not an allowed field"),
        ]
        for body, message in cases:
            self.assertError(api("POST", "/incidents", body), 400, "INVALID_DATA", message)

    def test_bad_query_parameters(self):
        for query, message in [
            ("page=0", "page must be >= 1"),
            ("page_size=101", "page_size must be <= 100"),
            ("page=two", "page must be of type integer"),
            ("Urgency=SOON", "must be one of"),
        ]:
            self.assertError(api("GET", "/incidents?" + query), 400, "INVALID_DATA", message)

    def test_too_few_fields(self):
        inc = self.new_incident()["Incident_ID"]
        self.assertError(
            api("PATCH", "/incidents/" + inc, {}), 400, "INVALID_DATA", "at least 1 field"
        )
        self.assertError(
            api("PUT", "/incidents/%s/decision" % inc, {"Rationale": "why"}),
            400,
            "INVALID_DATA",
            "at least 2 field",
        )
        status, out, _ = request("PATCH", API + "/incidents/" + inc)  # no body at all
        self.assertEqual((status, out["Error"]), (400, "INVALID_DATA"), out)
        self.assertIn("JSON request body is required", out["Message"])


class RequestHandling(ApiTestCase):
    def test_redirects_to_the_app(self):
        for path in ("/", "/app"):
            status, _, headers = request("GET", path, user=None)
            self.assertEqual((status, headers.get("Location")), (302, "/app/"), path)

    def test_missing_pages_and_routes(self):
        self.assertEqual(request("GET", "/app/no-such-file.js", user=None)[0], 404)
        self.assertError(api("GET", "/no-such-route"), 404, "NOT_FOUND")
        self.assertError(api("PUT", "/teams"), 405, "METHOD_NOT_ALLOWED")

    def test_body_that_isnt_json(self):
        status, out, _ = request("POST", API + "/incidents", raw="{not json")
        self.assertEqual((status, out["Error"]), (400, "INVALID_DATA"), out)
        self.assertIn("not valid JSON", out["Message"])

    def test_who_is_signed_in(self):
        self.assertError(api("GET", "/session", user=None), 401, "UNAUTHORIZED", "Sign in")
        self.assertError(api("GET", "/session", user="nobody-here"), 401, "UNAUTHORIZED", "Unknown")
        # The API docs' "Try it out" signs in with the secheck_session cookie instead
        status, out, _ = request(
            "GET", API + "/session", user=None, headers={"Cookie": "a=1; secheck_session=bob"}
        )
        self.assertEqual((status, out["User"]), (200, "bob"), out)

    def test_login_mode_after_the_user_was_removed(self):
        name = "api-" + secrets.token_hex(3)
        self.core.ok("/users", {"Username": name, "Method": "NEW", "Auth_Hash": PASSWORD})
        self.assertEqual(api("POST", "/login", {"Username": name, "Password": PASSWORD})[0], 200)
        self.core.ok("/users", {"Username": name, "Method": "REMOVE"})
        self.assertError(
            api("GET", "/session", user=name, headers={"X-Sign-In": "password"}),
            401,
            "UNAUTHORIZED",
            "Log in to continue",
        )

    def test_sign_in_routes_need_their_fields(self):
        for body, message in [
            ({"Password": PASSWORD}, "Username is required"),
            ({"Username": "alice"}, "Password is required"),
            ({"Username": "  ", "Password": PASSWORD}, "Username is required"),
        ]:
            for route in ("/login", "/register"):
                self.assertError(api("POST", route, body, user=None), 400, "INVALID_DATA", message)
        self.assertError(api("POST", "/logout", {}, user=None), 400, "INVALID_DATA", "X-User")

    def test_dashboard_routes(self):
        auth = dashboard_headers()
        status, _, headers = request("GET", "/dashboard", user=None, headers=auth)
        if status == 401:
            self.skipTest(
                "The dashboard is behind Caddy's /logs login: set LOGS_USER and LOGS_PASSWORD."
            )
        self.assertEqual((status, headers.get("Location")), (302, "/dashboard/"))
        self.assertEqual(request("POST", "/dashboard/summary", {}, user=None, headers=auth)[0], 405)
        self.assertEqual(request("GET", "/dashboard/no-such-file", user=None, headers=auth)[0], 404)
        self.assertEqual(request("GET", "/dashboardx", user=None, headers=auth)[0], 404)
