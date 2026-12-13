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


def rounds(ms, count=9):
    return [ms] * count


class Latency(unittest.TestCase):
    def change(self, base, head):
        return compare.judge_latency(base, head)["change"]

    def test_slower_needs_ratio_and_milliseconds(self):
        self.assertEqual(self.change(rounds(20), rounds(30)), "SLOWER")
        self.assertEqual(self.change(rounds(20), rounds(23)), "SAME")  # 1.15x
        self.assertEqual(self.change(rounds(3), rounds(4.5)), "SAME")  # 1.5 ms

    def test_slower_needs_almost_every_round(self):
        self.assertEqual(self.change(rounds(20), rounds(30, 8) + [20]), "SLOWER")
        self.assertEqual(self.change(rounds(20), rounds(30, 7) + [20, 20]), "SAME")

    def test_faster(self):
        self.assertEqual(self.change(rounds(30), rounds(20)), "FASTER")

    def test_control(self):
        self.assertFalse(compare.noisy(rounds(0.5), rounds(0.7)))  # a big ratio, but jitter
        self.assertTrue(compare.noisy(rounds(1), rounds(1.5)))
        self.assertTrue(compare.noisy(rounds(1.5), rounds(1)))

    def verdict(self, base, head, base_ms, head_ms, accepted=()):
        results = compare.compare({"op": base}, {"op": head}, list(accepted))
        timing = compare.judge_latency(rounds(base_ms), rounds(head_ms))
        compare.add_latency(results, {"op": timing}, list(accepted))
        return results[0]["verdict"]

    def test_combines_with_counts(self):
        self.assertEqual(self.verdict(side(), side(), 20, 30), "REGRESSED")
        self.assertEqual(self.verdict(side(3), side(2), 20, 30), "REGRESSED")
        self.assertEqual(self.verdict(side(3), side(4), 30, 20), "REGRESSED")
        self.assertEqual(self.verdict(side(), side(), 30, 20), "IMPROVED")

    def test_accepting_a_slowdown(self):
        entry = {"operation": "op", "metric": "latency", "max": 1.6, "reason": "hashes more"}
        self.assertEqual(self.verdict(side(), side(), 20, 30, [entry]), "ACCEPTED")
        self.assertEqual(self.verdict(side(), side(), 20, 40, [entry]), "REGRESSED")
        self.assertEqual(self.verdict(side(3), side(4), 20, 30, [entry]), "REGRESSED")

    def test_a_noisy_run_is_not_a_pass(self):
        results = compare.compare({"op": side()}, {"op": side()}, [])
        self.assertEqual(compare.overall(results, inconclusive=True), "INCONCLUSIVE")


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
