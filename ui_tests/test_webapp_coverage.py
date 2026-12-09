"""The coverage line printed after a run (webapp_coverage.py). Needs no running stack."""

import unittest

from webapp_coverage import summarize

BASIS = "Lines inside functions that ran between /test/setup and /test/report: "


class CoverageLine(unittest.TestCase):
    def test_measured(self):
        code = {"basis": BASIS + "api 900/2000, web app 340/1188, notification service 0/400."}
        self.assertEqual(
            summarize(code),
            "Web app code coverage: 340/1188 lines (28.6%) of the code inside its functions.",
        )

    def test_not_measured_says_how_to_fix_it(self):
        code = {"basis": BASIS + "api 1/2. Not measured: web app (HTTP 401 at /test/setup)."}
        line = summarize(code)
        self.assertIn("not measured (HTTP 401 at /test/setup)", line)
        self.assertIn("WEBAPP_INBOUND_TOKEN", line)

    def test_missing_from_the_report(self):
        self.assertIn("not measured (not in the report)", summarize({"basis": BASIS + "api 1/2."}))


if __name__ == "__main__":
    unittest.main()
