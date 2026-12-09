"""Login mode: creating an account, logging in and out, and being sent back to the login page.

Proof of concept. The Core API records who is authenticated (/users AUTH and LOGOUT); the web
app checks it on every request made in login mode. Dev mode (the other UI tests) skips it.
"""

import http.client
import json
import secrets
import unittest
import urllib.error
import urllib.parse
import urllib.request

import test_accessibility as a11y
from playwright.sync_api import expect
from ui_base import WEB_URL, Core, UITestCase

PASSWORD = "Correct-horse-1"


def new_name() -> str:
    return "user-" + secrets.token_hex(3)


def web(method, path, body=None, user=None, login_mode=True):
    """Call the Web App API directly; return (status, body)."""
    headers = {"Content-Type": "application/json"}
    if user:
        headers["X-User"] = user
    if login_mode:
        headers["X-Sign-In"] = "password"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        WEB_URL + "/webapp/v1" + path, data=data, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def core_user(core: Core, name: str) -> dict:
    return core.ok("/users", {"Username": name, "Method": "GET"})


class LoginPage(UITestCase):
    user = None  # signed out: every test starts on the login page

    def setUp(self):
        super().setUp()
        self.page.goto("/app/")
        expect(self.tid("login-form")).to_be_visible()

    def create_user(self, name: str) -> None:
        self.core.ok("/users", {"Username": name, "Method": "NEW", "Auth_Hash": PASSWORD})

    def register(self, name: str, password: str = PASSWORD, confirm: str = None) -> None:
        self.tid("register-username").fill(name)
        self.tid("register-password").fill(password)
        self.tid("register-confirm").fill(password if confirm is None else confirm)
        self.tid("register-submit").click()

    def log_in(self, name: str, password: str = PASSWORD) -> None:
        self.tid("login-username").fill(name)
        self.tid("login-password").fill(password)
        self.tid("login-submit").click()

    def test_starts_on_the_login_page(self):
        self.assertEqual(self.page.title(), "Sign in – SEC-Check")
        expect(self.page.locator("main h1")).to_have_text("Sign in")
        expect(self.tid("auth-mode")).to_have_value("password")
        expect(self.tid("register-form")).to_be_visible()
        expect(self.tid("user-select")).to_be_hidden()  # no picker in login mode
        expect(self.tid("logout")).to_be_hidden()
        expect(self.tid("new-incident")).to_have_count(0)

    def test_create_an_account(self):
        name = new_name()
        self.register(name)
        self.expect_notice("Account created. Signed in as %s." % name)
        expect(self.tid("signed-in-user")).to_have_text(name)
        expect(self.tid("new-incident")).to_be_visible()
        self.assertTrue(core_user(self.core, name)["Authenticated"])

    def test_passwords_must_match(self):
        self.register(new_name(), confirm="Something-else-1")
        self.expect_notice("The two passwords don't match.", kind="error")

    def test_log_in_stay_logged_in_and_log_out(self):
        name = new_name()
        self.create_user(name)
        self.log_in(name)
        self.expect_notice("Signed in as %s." % name)
        self.page.reload()
        expect(self.tid("signed-in-user")).to_have_text(name)  # still logged in after a reload
        expect(self.tid("new-incident")).to_be_visible()
        self.tid("logout").click()
        self.expect_notice("Signed out.")
        expect(self.tid("login-form")).to_be_visible()
        self.assertFalse(core_user(self.core, name)["Authenticated"])  # LOGOUT reached the Core API
        self.page.reload()
        expect(self.tid("login-form")).to_be_visible()

    def test_wrong_password_and_default_users_are_refused(self):
        name = new_name()
        self.create_user(name)
        self.log_in(name, "Wrong-password-1")
        self.expect_notice("Invalid username or password", kind="error")
        expect(self.tid("login-form")).to_be_visible()
        self.log_in("alice", PASSWORD)  # default users have no password: dev mode only
        self.expect_notice("Invalid username or password", kind="error")
        self.assertFalse(core_user(self.core, name)["Authenticated"])

    def test_logged_out_elsewhere_returns_to_login_on_the_next_action(self):
        name = new_name()
        self.create_user(name)
        self.log_in(name)
        expect(self.tid("new-incident")).to_be_visible()
        self.core.ok("/users", {"Username": name, "Method": "LOGOUT"})  # e.g. timed out
        expect(self.tid("new-incident")).to_be_visible()  # nothing happens until they act
        self.tid("nav-dependencies").click()
        expect(self.tid("login-form")).to_be_visible()
        self.expect_notice("You have been logged out. Log in again.", kind="error")

    def test_logged_out_elsewhere_returns_to_login_on_refresh(self):
        name = new_name()
        self.create_user(name)
        self.log_in(name)
        expect(self.tid("new-incident")).to_be_visible()
        self.core.ok("/users", {"Username": name, "Method": "LOGOUT"})
        self.page.reload()
        expect(self.tid("login-form")).to_be_visible()
        expect(self.tid("signed-in-user")).to_be_hidden()

    def test_dev_mode_is_still_offered(self):
        self.tid("auth-mode").select_option("dev")
        expect(self.tid("dev-mode-help")).to_be_visible()
        expect(self.tid("login-form")).to_have_count(0)
        self.tid("user-select").select_option("bob")
        expect(self.tid("new-incident")).to_be_visible()
        self.tid("logout").click()
        expect(self.tid("signin-prompt")).to_be_visible()
        expect(self.tid("auth-mode")).to_have_value("dev")  # the choice is remembered

    def test_new_accounts_can_join_teams_and_be_picked_in_dev_mode(self):
        name = new_name()
        self.register(name)
        expect(self.tid("new-incident")).to_be_visible()
        self.tid("nav-teams").click()
        card = self.page.locator('[data-testid="team-card"][data-team="CYBER2"]')
        self.tid("team-add-user", card).select_option(name)
        self.tid("team-add-submit", card).click()
        self.expect_notice("Added %s to CYBER2." % name)
        expect(card.locator('[data-testid="team-member"][data-user="%s"]' % name)).to_be_visible()
        self.tid("logout").click()
        self.tid("auth-mode").select_option("dev")
        self.tid("user-select").select_option(name)
        expect(self.tid("signed-in-user")).to_have_text(name)
        self.assertEqual(
            web("GET", "/session", user=name, login_mode=False)[1]["Teams"], ["CYBER2"]
        )

    def test_login_page_is_accessible(self):
        for mode in ("password", "dev"):
            self.tid("auth-mode").select_option(mode)
            self.page.add_script_tag(content=a11y.JS_HELPERS)
            self.assertEqual(self.page.evaluate("window.__a11y.unnamedControls()"), [], mode)
            self.assertEqual(self.page.evaluate("window.__a11y.textContrast()"), [], mode)
            self.assertEqual(self.page.evaluate("window.__a11y.fieldBorders()"), [], mode)


class LoginApi(unittest.TestCase):
    """The Web App API's login routes and checks, called directly (no browser)."""

    def setUp(self):
        self.core = Core()
        self.core.reset()
        self.name = new_name()
        self.core.ok("/users", {"Username": self.name, "Method": "NEW", "Auth_Hash": PASSWORD})

    def log_in(self, password=PASSWORD):
        return web("POST", "/login", {"Username": self.name, "Password": password})

    def test_login_then_requests_are_checked_until_logout(self):
        self.assertEqual(web("GET", "/session", user=self.name)[0], 401)  # not logged in yet
        status, body = self.log_in()
        self.assertEqual((status, body["User"]), (200, self.name))
        status, body = web("GET", "/session", user=self.name)
        self.assertEqual((status, body["User"]), (200, self.name))
        self.assertEqual(web("POST", "/logout", user=self.name), (200, {"Status": "Logged out"}))
        self.assertEqual(web("GET", "/session", user=self.name)[0], 401)

    def test_failed_logins(self):
        for status, body in (
            self.log_in("Wrong-password-1"),
            web("POST", "/login", {"Username": "nobody-x", "Password": PASSWORD}),
            web("POST", "/login", {"Username": "alice", "Password": PASSWORD}),
        ):
            self.assertEqual((status, body["Error"]), (400, "INVALID_DATA"))
            self.assertEqual(body["Message"], "Invalid username or password")

    def test_register_creates_and_logs_in(self):
        name = new_name()
        status, body = web("POST", "/register", {"Username": name, "Password": PASSWORD})
        self.assertEqual((status, body["User"]), (201, name))
        self.assertTrue(core_user(self.core, name)["Authenticated"])

    def test_a_kept_alive_connection_does_not_carry_the_user_over(self):
        """A server thread answers every request on a kept-alive connection (and Caddy reuses
        connections for different visitors), so a request that signs nobody in mustn't send the
        Core API the user from the one before it."""
        gone, name = new_name(), new_name()
        self.core.ok("/users", {"Username": gone, "Method": "NEW", "Auth_Hash": PASSWORD})
        url = urllib.parse.urlsplit(WEB_URL)
        conn = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=15)
        try:
            conn.request("GET", "/webapp/v1/session", headers={"X-User": gone})
            self.assertEqual(conn.getresponse().read() and 200, 200)
            self.core.ok("/users", {"Username": gone, "Method": "REMOVE"})
            body = json.dumps({"Username": name, "Password": PASSWORD})
            conn.request("POST", "/webapp/v1/register", body, {"Content-Type": "application/json"})
            reply = conn.getresponse()
            out = json.loads(reply.read())
        finally:
            conn.close()
        # Carrying `gone` over, the Core API would refuse: "Unknown user <gone>"
        self.assertEqual((reply.status, out.get("User")), (201, name), out)

    def test_dev_mode_counts_everyone_as_logged_in(self):
        self.assertEqual(web("GET", "/session", user="alice", login_mode=False)[0], 200)
        self.assertEqual(web("GET", "/session", user="alice")[0], 401)  # but not in login mode


if __name__ == "__main__":
    unittest.main()
