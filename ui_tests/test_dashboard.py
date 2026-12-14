"""The latency dashboard (/dashboard) and the timing behind it (web_app/secheck_web/timing.py).

Through Caddy (WEB_URL=http://localhost, the default) the dashboard needs the /logs login: set
LOGS_USER and LOGS_PASSWORD (the plain password, not LOGS_PASSWORD_HASH), or the tests that open
it skip. Straight to the web app (e.g. WEB_URL=http://localhost:8000) they send the
X-Dashboard-User header that Caddy would add.
"""

import base64
import json
import os
import re
import secrets
import time
import unittest
import urllib.error
import urllib.request

import test_accessibility as a11y
from playwright.sync_api import expect
from ui_base import CORE_URL, TEAM_FIXTURE, WEB_URL, Core, UITestCase, _check_targets

LOGS_USER, LOGS_PASSWORD = os.environ.get("LOGS_USER"), os.environ.get("LOGS_PASSWORD")
PARTS = ("Browser_ms", "Network_ms", "WebApp_ms", "Core_ms")


def dashboard_headers() -> dict:
    headers = {"X-Dashboard-User": "ui-tests"}  # what Caddy adds (it replaces any sent through it)
    if LOGS_USER and LOGS_PASSWORD:
        token = base64.b64encode(("%s:%s" % (LOGS_USER, LOGS_PASSWORD)).encode()).decode()
        headers["Authorization"] = "Basic " + token
    return headers


def http(method, path, body=None, headers=None):
    """(status, response headers, body: parsed JSON, or text)"""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(WEB_URL + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            status, out_headers, raw = r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        status, out_headers, raw = e.code, e.headers, e.read()
    try:
        return status, out_headers, json.loads(raw or b"null")
    except ValueError:
        return status, out_headers, raw.decode(errors="replace")


def summary() -> dict:
    status, _, body = http("GET", "/dashboard/summary", headers=dashboard_headers())
    if status == 401:
        raise unittest.SkipTest(
            "The dashboard is behind Caddy's /logs login: set LOGS_USER and LOGS_PASSWORD."
        )
    assert status == 200, (status, body)
    return body


def action_row(name: str):
    return next((a for a in summary()["Actions"] if a["Action"] == name), None)


def record(action: str, total: float, **overrides) -> dict:
    """A plausible record: total split 40/30/10/20 between the parts."""
    body = {
        "Action": action,
        "Total_ms": total,
        "Browser_ms": total * 0.4,
        "Network_ms": total * 0.3,
        "WebApp_ms": total * 0.1,
        "Core_ms": total * 0.2,
        "Requests": 1,
        "Core_Calls": 2,
    }
    body.update(overrides)
    return body


def post_record(body) -> tuple:
    status, _, out = http("POST", "/webapp/v1/timings", body)
    return status, out


class TimingApi(unittest.TestCase):
    """The Server-Timing header, recording, validation and the summary (no browser)."""

    @classmethod
    def setUpClass(cls):
        _check_targets()

    def test_api_responses_carry_server_timing(self):
        status, headers, _ = http("GET", "/webapp/v1/health")
        self.assertEqual(status, 200)
        value = headers.get("Server-Timing") or ""
        webapp = re.search(r"webapp;dur=([\d.]+)", value)
        core = re.search(r"core;dur=([\d.]+)", value)
        calls = re.search(r'corecalls;desc="(\d+)"', value)
        self.assertTrue(webapp and core and calls, value)
        self.assertGreaterEqual(int(calls.group(1)), 1)  # the health check asks the Core API
        self.assertLessEqual(float(core.group(1)), float(webapp.group(1)))

    def test_records_are_summarized_per_action(self):
        name = "test-%s" % secrets.token_hex(4)
        for total in (100, 300, 200):
            self.assertEqual(post_record(record(name, total)), (202, {"Status": "Recorded"}))
        row = action_row(name)
        self.assertIsNotNone(row, "the action isn't on the dashboard")
        self.assertEqual(row["Count"], 3)
        self.assertEqual((row["Median_ms"], row["P95_ms"], row["Max_ms"]), (200, 300, 300))
        self.assertEqual(
            row["Average"],
            {"Browser_ms": 80, "Network_ms": 60, "WebApp_ms": 20, "Core_ms": 40},
        )
        self.assertEqual(row["Slowest_Component"], "Browser")
        self.assertEqual((row["Average_Requests"], row["Average_Core_Calls"]), (1, 2))
        overall = summary()["Overall"]
        self.assertGreaterEqual(overall["Count"], 3)

    def test_impossible_records_are_rejected(self):
        name = "test-%s" % secrets.token_hex(4)
        bad = [
            record(name, 100, Browser_ms=90),  # the parts add up to more than the total
            record(name, 100, Core_ms=-20, Browser_ms=80),  # negative
            record(name, 10**9),  # longer than 10 minutes
            record(name, 100, Requests=0),
            record(name, 100, Core_ms="20"),
            record("<script>", 100),
            {k: v for k, v in record(name, 100).items() if k != "Network_ms"},
            [record(name, 100)],
        ]
        for body in bad:
            status, out = post_record(body)
            self.assertEqual((status, out.get("Error")), (400, "INVALID_DATA"), body)
        self.assertIsNone(action_row(name), "a rejected record was kept")

    def test_dashboard_is_not_open_without_the_login(self):
        status, _, _ = http("GET", "/dashboard/summary")  # no password, no X-Dashboard-User
        # 401 from Caddy's login, or 404 from the web app when reached without Caddy
        self.assertIn(status, (401, 404))
        if LOGS_USER:
            bad = base64.b64encode(("%s:wrong-password" % LOGS_USER).encode()).decode()
            status, _, _ = http(
                "GET", "/dashboard/summary", headers={"Authorization": "Basic " + bad}
            )
            self.assertIn(status, (401, 404))


class DashboardContext(UITestCase):
    """The app signed in as alice (self.page), and the dashboard in its own browser (self.dash)."""

    def setUp(self):
        super().setUp()
        summary()  # skips here, before opening anything, when the login isn't configured
        options = {"base_url": WEB_URL, "extra_http_headers": {"X-Dashboard-User": "ui-tests"}}
        if LOGS_USER and LOGS_PASSWORD:
            options["http_credentials"] = {"username": LOGS_USER, "password": LOGS_PASSWORD}
        self.dash_context = self._browser.new_context(**options)
        self.dash = self.dash_context.new_page()

    def tearDown(self):
        self.dash_context.close()
        super().tearDown()


class DashboardPage(DashboardContext):
    """Timing real actions in the app, and the dashboard page."""

    def wait_for_count(self, action: str, above: int) -> dict:
        """The action's row once it has more than `above` records (they arrive after the redraw)."""
        deadline = time.time() + 10
        while time.time() < deadline:
            row = action_row(action)
            if row and row["Count"] > above:
                return row
            time.sleep(0.25)
        self.fail("No new timing record for %r reached the dashboard." % action)

    def test_an_action_in_the_app_is_timed(self):
        before = (action_row("nav-teams") or {}).get("Count", 0)
        self.tid("nav-teams").click()
        expect(self.tid("team-card").first).to_be_visible()
        row = self.wait_for_count("nav-teams", before)
        average = row["Average"]
        self.assertTrue(all(average[k] >= 0 for k in PARTS), average)
        self.assertGreater(average["Core_ms"], 0)  # the Teams page reads teams and users
        self.assertGreaterEqual(row["Average_Core_Calls"], 1)

        self.dash.goto("/dashboard/")
        expect(self.dash).to_have_title("Dashboard – SEC-Check")
        expect(
            self.dash.locator('[data-testid="dash-action"][data-action="nav-teams"]')
        ).to_be_visible()
        expect(self.dash.get_by_test_id("dash-coverage")).to_contain_text("since")
        expect(self.dash.get_by_test_id("dash-median")).to_be_visible()

    def test_refresh_shows_new_records(self):
        self.dash.goto("/dashboard/")
        name = "test-%s" % secrets.token_hex(4)
        row = self.dash.locator('[data-testid="dash-action"][data-action="%s"]' % name)
        expect(row).to_have_count(0)
        self.assertEqual(post_record(record(name, 250))[0], 202)
        self.dash.get_by_test_id("dash-refresh").click()
        expect(row).to_be_visible()
        expect(row).to_contain_text("250 ms")
        expect(row).to_contain_text("Browser 100 ms")  # the parts are written out, not just drawn

    def test_dashboard_page_is_accessible(self):
        post_record(record("test-%s" % secrets.token_hex(4), 120))
        self.dash.goto("/dashboard/")
        expect(self.dash.get_by_test_id("dash-actions")).to_be_visible()
        expect(self.dash.locator("main h1")).to_have_count(1)
        self.dash.add_script_tag(content=a11y.JS_HELPERS)
        for check in ("unnamedControls", "textContrast", "fieldBorders"):
            self.assertEqual(self.dash.evaluate("window.__a11y.%s()" % check), [], check)
        expect(self.dash.get_by_test_id("test-mode-toggle")).to_be_visible()
        for testid in ("brand", "reset-db", "test-mode-toggle", "dash-refresh"):  # tab order
            self.dash.keyboard.press("Tab")
            expect(self.dash.get_by_test_id(testid)).to_be_focused()
        self.dash.keyboard.press("Enter")  # refresh works from the keyboard
        expect(self.dash.get_by_test_id("dash-coverage")).to_contain_text("Updated")
        expect(self.dash.get_by_test_id("dash-refresh")).to_be_focused()  # focus isn't lost
        self.dash.keyboard.press("Tab")  # the table's region can be scrolled by keyboard
        expect(self.dash.get_by_test_id("dash-table-region")).to_be_focused()
        self.dash.add_script_tag(content=a11y.JS_HELPERS)
        for _ in range(5):  # every tab stop shows a focus ring with enough contrast
            ring = self.dash.evaluate("window.__a11y.focusRing()")
            self.assertTrue(ring and ring["ok"], ring)
            self.dash.keyboard.press("Shift+Tab")


# ====================================================================== test mode
def set_test_mode(on: bool) -> dict:
    status, _, body = http(
        "PUT", "/dashboard/test-mode", {"Test_Mode": on}, headers=dashboard_headers()
    )
    if status == 401:
        raise unittest.SkipTest(
            "The dashboard is behind Caddy's /logs login: set LOGS_USER and LOGS_PASSWORD."
        )
    assert status == 200, (status, body)
    return body


def through_caddy() -> bool:
    """Whether CORE_URL is the Core API behind this site's Caddy (/system), as by default."""
    return CORE_URL.startswith(WEB_URL + "/system")


class TestModeSwitch(unittest.TestCase):
    """Switching test mode off closes /system and dev mode; on reopens them."""

    @classmethod
    def setUpClass(cls):
        _check_targets()

    def setUp(self):
        self.assertTrue(set_test_mode(True)["Test_Mode"])
        self.addCleanup(set_test_mode, True)  # the other tests need it on, whatever happens

    def test_anyone_can_read_it_but_only_the_dashboard_can_change_it(self):
        status, _, body = http("GET", "/webapp/v1/test-mode")
        self.assertEqual((status, body), (200, {"Test_Mode": True}))
        status, _, _ = http("PUT", "/dashboard/test-mode", {"Test_Mode": False})  # no login
        self.assertIn(status, (401, 404))
        self.assertEqual(http("GET", "/webapp/v1/test-mode")[2]["Test_Mode"], True)
        status, _, body = http(
            "PUT", "/dashboard/test-mode", {"Test_Mode": "off"}, headers=dashboard_headers()
        )
        self.assertEqual((status, body["Error"]), (400, "INVALID_DATA"))

    def test_off_closes_dev_mode_and_system_and_on_reopens_them(self):
        changed = set_test_mode(False)
        self.assertEqual(changed["Test_Mode"], False)
        self.assertTrue(changed["Changed_By"])
        status, _, body = http("GET", "/webapp/v1/test-mode/gate")
        self.assertEqual((status, body["Error"]), (403, "TESTING_DISABLED"))
        self.assertEqual(http("GET", "/webapp/v1/dev/users")[0], 404)
        status, _, body = http("GET", "/webapp/v1/session", headers={"X-User": "alice"})
        self.assertEqual((status, body["Error"]), (401, "UNAUTHORIZED"))
        self.assertIn("Dev mode is switched off", body["Message"])
        if through_caddy():
            status, _, body = http("POST", "/system/users", {"Method": "LIST"})
            self.assertEqual((status, body["Error"]), (403, "TESTING_DISABLED"), body)

        set_test_mode(True)
        self.assertEqual(http("GET", "/webapp/v1/test-mode/gate")[0], 200)
        self.assertEqual(http("GET", "/webapp/v1/dev/users")[0], 200)
        self.assertEqual(http("GET", "/webapp/v1/session", headers={"X-User": "alice"})[0], 200)
        if through_caddy():
            self.assertEqual(http("POST", "/system/users", {"Method": "LIST"})[0], 200)

    def test_password_login_still_works_with_test_mode_off(self):
        name = "tm-" + secrets.token_hex(3)
        Core(CORE_URL).ok("/users", {"Username": name, "Method": "NEW", "Auth_Hash": "Pw-123456"})
        set_test_mode(False)
        status, _, body = http(
            "POST", "/webapp/v1/login", {"Username": name, "Password": "Pw-123456"}
        )
        self.assertEqual((status, body.get("User")), (200, name), body)
        status, _, _ = http(
            "GET", "/webapp/v1/session", headers={"X-User": name, "X-Sign-In": "password"}
        )
        self.assertEqual(status, 200)


class TestModeOnTheDashboard(DashboardContext):
    """The switch on the page, and what a signed-in dev-mode user sees when it goes off."""

    def setUp(self):
        super().setUp()
        set_test_mode(True)
        self.addCleanup(set_test_mode, True)

    def test_switching_off_and_on(self):
        self.dash.goto("/dashboard/")
        status = self.dash.get_by_test_id("test-mode-status")
        toggle = self.dash.get_by_test_id("test-mode-toggle")
        expect(status).to_contain_text("Test mode is on")
        expect(toggle).to_have_text("Turn test mode off")
        toggle.focus()
        self.dash.keyboard.press("Enter")
        expect(status).to_contain_text("Test mode is off")
        expect(status).to_contain_text("Turned off by")
        expect(toggle).to_have_text("Turn test mode on")
        expect(toggle).to_be_focused()  # focus stays on the switch

        # alice was signed in with dev mode: her next action sends her to the sign-in page,
        # which no longer offers dev mode
        self.tid("nav-teams").click()
        expect(self.tid("login-form")).to_be_visible()
        expect(self.tid("auth-mode")).to_have_count(0)
        self.expect_notice("Dev mode is switched off", kind="error")

        self.dash.keyboard.press("Enter")
        expect(status).to_contain_text("Test mode is on")
        self.page.reload()
        expect(self.tid("auth-mode")).to_be_visible()  # offered again


# ====================================================================== reset database
def reset_from_dashboard(body):
    status, _, out = http("POST", "/dashboard/reset", body, headers=dashboard_headers())
    if status == 401:
        raise unittest.SkipTest(
            "The dashboard is behind Caddy's /logs login: set LOGS_USER and LOGS_PASSWORD."
        )
    return status, out


class ResetDatabase(unittest.TestCase):
    """The dashboard's Reset database button: wipes the real data, even with test mode off."""

    core = Core(CORE_URL)

    @classmethod
    def setUpClass(cls):
        _check_targets()

    def setUp(self):
        set_test_mode(True)
        self.addCleanup(set_test_mode, True)

    def test_needs_the_login_and_a_confirmation(self):
        status, _, _ = http("POST", "/dashboard/reset", {"Confirm": "RESET"})  # no login
        self.assertIn(status, (401, 404))
        self.assertEqual(reset_from_dashboard({})[0], 400)
        self.assertEqual(reset_from_dashboard({"Confirm": "yes"})[0], 400)
        self.assertEqual(reset_from_dashboard({"Confirm": "RESET", "Sample_Teams": "yes"})[0], 400)
        status, _, _ = http("GET", "/dashboard/reset", headers=dashboard_headers())
        self.assertEqual(status, 405)

    def test_wipes_the_data_even_with_test_mode_off(self):
        self.core.reset()
        name = "reset-" + secrets.token_hex(3)
        self.core.ok("/users", {"Username": name, "Method": "NEW", "Auth_Hash": "Pw-123456"})
        self.core.ok("/teams", {"Team_Name": "Reset team", "Method": "NEW"})
        set_test_mode(False)
        status, out = reset_from_dashboard({"Confirm": "RESET"})
        self.assertEqual((status, out.get("Status")), (200, "Database reset"), out)
        self.assertTrue(out["Reset_By"])
        set_test_mode(True)  # to look through /system again
        users = [u["Username"] for u in self.core.ok("/users", {"Method": "LIST"})["Users"]]
        self.assertNotIn(name, users)
        self.assertIn("alice", users)  # the default users come back
        self.assertEqual(self.core.ok("/teams", {"Method": "LIST"})["Team_List"], [])
        self.assertEqual(out["Sample_Teams"], [])  # not asked for

    def test_can_recreate_the_sample_teams(self):
        self.core.ok("/teams", {"Team_Name": "Old team", "Method": "NEW"})
        status, out = reset_from_dashboard({"Confirm": "RESET", "Sample_Teams": True})
        self.assertEqual((status, out["Sample_Teams"]), (200, list(TEAM_FIXTURE)), out)
        teams = self.core.ok("/teams", {"Method": "LIST"})["Team_List"]
        self.assertEqual(sorted(teams), sorted(TEAM_FIXTURE))  # and not the old one
        for team, members in TEAM_FIXTURE.items():
            got = self.core.ok("/teams", {"Method": "GET", "Team_Name": team})["Members"]
            self.assertEqual(sorted(got), sorted(members), team)


class ResetDatabaseButton(DashboardContext):
    def test_confirm_then_reset(self):
        self.core.ok("/teams", {"Team_Name": "Doomed team", "Method": "NEW"})
        self.dash.goto("/dashboard/")
        button = self.dash.get_by_test_id("reset-db")
        confirm = self.dash.get_by_test_id("reset-confirm")
        expect(confirm).to_be_hidden()

        button.click()  # Cancel leaves everything as it was
        expect(confirm).to_be_visible()
        expect(button).to_have_attribute("aria-expanded", "true")
        expect(self.dash.locator("#reset-heading")).to_be_focused()
        self.dash.get_by_test_id("reset-confirm-cancel").click()
        expect(confirm).to_be_hidden()
        expect(button).to_be_focused()
        self.assertIn("Doomed team", self.core.ok("/teams", {"Method": "LIST"})["Team_List"])

        button.click()  # Escape closes it too
        self.dash.keyboard.press("Escape")
        expect(confirm).to_be_hidden()

        button.click()
        expect(self.dash.get_by_test_id("reset-teams")).to_be_checked()  # ticked by default
        self.dash.get_by_test_id("reset-confirm-yes").click()
        status = self.dash.get_by_test_id("reset-status")
        expect(status).to_contain_text("Database reset by")
        expect(status).to_contain_text("Sample teams recreated: LEGAL, CYBER1, CYBER2")
        expect(confirm).to_be_hidden()
        teams = self.core.ok("/teams", {"Method": "LIST"})["Team_List"]
        self.assertEqual(sorted(teams), sorted(TEAM_FIXTURE))  # "Doomed team" is gone

        button.click()  # unticked: no teams at all
        self.dash.get_by_test_id("reset-teams").uncheck()
        self.dash.get_by_test_id("reset-confirm-yes").click()
        # Opening the box clears the status, so wait for the new result before reading the teams
        expect(status).to_contain_text("Database reset by")
        expect(status).not_to_contain_text("Sample teams")
        self.assertEqual(self.core.ok("/teams", {"Method": "LIST"})["Team_List"], [])
