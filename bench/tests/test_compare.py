import unittest

from bench import compare


def side(statements=3.0, rows=100.0):
    return {"ok": True, "statements": statements, "rows": rows}


FAILED = {"ok": False, "error": "500: boom"}


def verdict(base, head, accepted=()):
    return compare.compare({"op": base}, {"op": head}, list(accepted))[0]["verdict"]


class Verdicts(unittest.TestCase):
    def test_same_work_is_unchanged(self):
        self.assertEqual(verdict(side(), side()), "UNCHANGED")

    def test_any_extra_statement_regresses(self):
        self.assertEqual(verdict(side(3), side(3.2)), "REGRESSED")

    def test_rows_need_both_a_ratio_and_a_minimum(self):
        self.assertEqual(verdict(side(rows=1), side(rows=11)), "UNCHANGED")
        self.assertEqual(verdict(side(rows=1000), side(rows=1050)), "UNCHANGED")
        self.assertEqual(verdict(side(rows=100), side(rows=120)), "REGRESSED")

    def test_less_work_is_improved(self):
        self.assertEqual(verdict(side(3), side(2)), "IMPROVED")
        self.assertEqual(verdict(side(rows=200), side(rows=100)), "IMPROVED")

    def test_a_regression_outweighs_an_improvement(self):
        self.assertEqual(verdict(side(3, 500), side(4, 100)), "REGRESSED")

    def test_failures(self):
        self.assertEqual(verdict(side(), FAILED), "FAILED")
        self.assertEqual(verdict(FAILED, side()), "NO BASELINE")
        self.assertEqual(verdict(FAILED, FAILED), "ERROR")


class Acceptances(unittest.TestCase):
    ENTRY = {"operation": "op", "metric": "statements", "max": 4, "reason": "new check"}

    def test_covers_up_to_its_maximum(self):
        self.assertEqual(verdict(side(3), side(4), [self.ENTRY]), "ACCEPTED")
        self.assertEqual(verdict(side(3), side(5), [self.ENTRY]), "REGRESSED")

    def test_covers_only_its_metric(self):
        self.assertEqual(verdict(side(3, 100), side(4, 200), [self.ENTRY]), "REGRESSED")

    def test_expires_once_in_base(self):
        self.assertEqual(compare.new_acceptances([self.ENTRY], []), [self.ENTRY])
        self.assertEqual(compare.new_acceptances([self.ENTRY], [self.ENTRY]), [])


class Report(unittest.TestCase):
    def results(self, head):
        return compare.compare({"op": side()}, {"op": head}, [])

    def test_overall(self):
        self.assertEqual(compare.overall(self.results(side())), "PASS")
        self.assertEqual(compare.overall(self.results(FAILED)), "FAIL")
        self.assertEqual(compare.overall([]), "ERROR")

    def test_only_a_ci_run_gets_a_line_to_cite(self):
        url = "https://example.com/runs/1"
        cited = compare.report("PASS", self.results(side()), "a" * 40, "b" * 40, url)
        self.assertIn(
            "Benchmark: PASS | head %s vs base %s | %s" % ("b" * 12, "a" * 12, url), cited
        )
        self.assertNotIn(compare.LOCAL, cited)
        local = compare.report("PASS", self.results(side()), "a" * 40, "b" * 40, None)
        self.assertEqual(local.count(compare.LOCAL), 2)


if __name__ == "__main__":
    unittest.main()
