"""Through Caddy, against the test stack's monitor (dry run, 1% limit). Needs E2E_MONITOR_URL, as
./test.sh sets it: the monitor behind Caddy's login, e.g. http://localhost:18080/monitor."""

import base64
import json
import os
import time
import unittest
import urllib.error
import urllib.request

URL = os.environ.get("E2E_MONITOR_URL", "").rstrip("/")
LOGIN = "Basic " + base64.b64encode(b"e2e:e2e-password").decode()


def get(path, login=True):
    req = urllib.request.Request(URL + path)
    if login:
        req.add_header("Authorization", LOGIN)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


@unittest.skipUnless(URL, "E2E_MONITOR_URL not set")
class MonitorThroughCaddy(unittest.TestCase):
    def status_after_shutdown(self):
        for _ in range(30):
            code, body = get("/status")
            status = json.loads(body)
            if code == 200 and status["last_shutdown"]:
                return status
            time.sleep(1)
        self.fail("the monitor never reached its (dry run) shutdown: %s" % status)

    def test_status_needs_the_login(self):
        self.assertEqual(get("/status", login=False)[0], 401)
        self.assertEqual(get("/healthz", login=False)[0], 401)

    def test_healthz(self):
        self.assertEqual(get("/healthz"), (200, b'{\n  "ok": true\n}'))

    def test_dry_run_plans_the_stop_order_and_stops_nothing(self):
        s = self.status_after_shutdown()
        last = s["last_shutdown"]
        self.assertEqual((s["state"], s["dry_run"], last["dry_run"]), ("shutdown", True, True))
        self.assertEqual(last["stopped"], [])
        planned = last["would_stop"]
        self.assertEqual(planned[-1], "db")  # the database last
        for kept in ("caddy", "monitor", "tunnel"):
            self.assertNotIn(kept, planned)
        for service in ("api", "web_app", "tester"):
            self.assertIn(service, planned)

    def test_reports_the_stacks_containers_and_host_readings(self):
        latest = self.status_after_shutdown()["latest"]
        self.assertTrue(0 < latest["memory"]["percent"] <= 100)
        self.assertTrue(0 < latest["disk"]["percent"] <= 100)
        services = {c["service"] for c in latest["containers"]}
        self.assertTrue({"api", "db", "caddy", "monitor"} <= services)
        api = next(c for c in latest["containers"] if c["service"] == "api")
        self.assertGreater(api["memory"]["used_bytes"], 0)

    def test_dry_run_leaves_the_site_up(self):
        self.status_after_shutdown()
        with urllib.request.urlopen(
            URL.rsplit("/monitor", 1)[0] + "/system/health", timeout=10
        ) as r:
            self.assertEqual(r.status, 200)


if __name__ == "__main__":
    unittest.main()
