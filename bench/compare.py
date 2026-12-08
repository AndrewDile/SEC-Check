"""Verdicts and the report. No I/O, so the rules can be tested without Docker."""

from statistics import median
from typing import Any, Dict, List, Optional

# Rows examined must change by more than both of these to count
ROWS_RATIO = 0.10
ROWS_MINIMUM = 10
# An operation is slower when it passes all three, and does so again when timed a second time
SLOWER_RATIO = 1.20  # median over the rounds of head's time / base's
SLOWER_MS = 2.0  # and by this much, so quick requests aren't judged on jitter
ROUND_RATIO = 1.10  # and this far over in all rounds but ROUNDS_ALLOWED_OUT
ROUNDS_ALLOWED_OUT = 1
# The control request must be this close on both sides for any timing to be trusted
CONTROL_RATIO = 1.15
CONTROL_MS = 0.3

FAILING = ("REGRESSED", "FAILED")
ORDER = ("REGRESSED", "FAILED", "ERROR", "ACCEPTED", "NO BASELINE", "IMPROVED", "UNCHANGED")
MARKER = "<!-- sec-check-bench -->"  # how CI finds its comment to update it
LOCAL = "LOCAL RUN - NOT CITABLE"


def _rows_changed(low: float, high: float) -> bool:
    return high - low > ROWS_MINIMUM and high > low * (1 + ROWS_RATIO)


def new_acceptances(head: List[Dict], base: List[Dict]) -> List[Dict]:
    """Only entries this change adds count, so an old one can't hide a later regression."""
    return [entry for entry in head if entry not in base]


def compare(
    base: Dict[str, Dict], head: Dict[str, Dict], accepted: List[Dict]
) -> List[Dict[str, Any]]:
    results = []
    for name, after in head.items():
        before = base.get(name, {"ok": False, "error": "not measured"})
        row = {"operation": name, "base": before, "head": after, "note": ""}
        results.append(row)
        if not after["ok"]:
            row["verdict"] = "FAILED" if before["ok"] else "ERROR"
            row["note"] = after["error"]
        elif not before["ok"]:
            row["verdict"] = "NO BASELINE"
            row["note"] = before["error"]
        else:
            row["verdict"], row["note"] = _judge(name, before, after, accepted)
    return results


def _acceptance(accepted: List[Dict], name: str, metric: str, value: float) -> Optional[str]:
    for entry in accepted:
        if entry["operation"] == name and entry["metric"] == metric and value <= entry["max"]:
            return entry["reason"]
    return None


def _judge(name: str, before: Dict, after: Dict, accepted: List[Dict]):
    worse = []
    if after["statements"] > before["statements"]:
        worse.append("statements")
    if _rows_changed(before["rows"], after["rows"]):
        worse.append("rows")
    if worse:
        reasons = [_acceptance(accepted, name, metric, after[metric]) for metric in worse]
        if all(reasons):
            return "ACCEPTED", "; ".join(reasons)
        return "REGRESSED", "more " + " and ".join(worse)
    if after["statements"] < before["statements"] or _rows_changed(after["rows"], before["rows"]):
        return "IMPROVED", ""
    return "UNCHANGED", ""


def judge_latency(base: List[float], head: List[float]) -> Dict[str, Any]:
    """Compare two operations' per-round medians. Rounds are paired: they ran side by side."""
    ratios = [h / b for b, h in zip(base, head)]
    ratio = median(ratios)
    difference = median(h - b for b, h in zip(base, head))
    needed = len(ratios) - ROUNDS_ALLOWED_OUT
    change = "SAME"
    if (
        ratio > SLOWER_RATIO
        and difference > SLOWER_MS
        and sum(r > ROUND_RATIO for r in ratios) >= needed
    ):
        change = "SLOWER"
    elif (
        ratio < 1 / SLOWER_RATIO
        and difference < -SLOWER_MS
        and sum(r < 1 / ROUND_RATIO for r in ratios) >= needed
    ):
        change = "FASTER"
    return {"base_ms": median(base), "head_ms": median(head), "ratio": ratio, "change": change}


def noisy(base: List[float], head: List[float]) -> bool:
    """Whether the control request differs too much between the sides."""
    ratio = median(h / b for b, h in zip(base, head))
    difference = median(h - b for b, h in zip(base, head))
    return max(ratio, 1 / ratio) > CONTROL_RATIO and abs(difference) > CONTROL_MS


def add_latency(results: List[Dict], latency: Dict[str, Dict], accepted: List[Dict]) -> None:
    """Fold each operation's timing into its verdict."""
    for row in results:
        timing = latency.get(row["operation"])
        if not timing:
            continue
        if "error" in timing:
            row["verdict"], row["note"] = "FAILED", timing["error"]
            continue
        row["latency"] = timing
        if timing["change"] == "FASTER" and row["verdict"] == "UNCHANGED":
            row["verdict"], row["note"] = "IMPROVED", "faster"
        if timing["change"] != "SLOWER":
            continue
        slower = "slower (%.2fx)" % timing["ratio"]
        reason = _acceptance(accepted, row["operation"], "latency", timing["ratio"])
        if row["verdict"] == "REGRESSED":
            row["note"] += " and " + slower
        elif reason:
            notes = [row["note"]] if row["verdict"] == "ACCEPTED" else []
            row["verdict"], row["note"] = "ACCEPTED", "; ".join(notes + [reason])
        else:
            row["verdict"], row["note"] = "REGRESSED", slower


def overall(results: List[Dict], inconclusive: bool = False) -> str:
    verdicts = {r["verdict"] for r in results}
    if verdicts & set(FAILING):
        return "FAIL"
    if "ERROR" in verdicts or not results:
        return "ERROR"
    return "INCONCLUSIVE" if inconclusive else "PASS"


def _number(side: Dict, metric: str) -> str:
    return "%g" % side[metric] if side["ok"] else "-"


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def report(
    verdict: str,
    results: List[Dict],
    base_sha: str,
    head_sha: str,
    run_url: Optional[str],
    message: str = "",
    changes_benchmark: bool = False,
) -> str:
    """Markdown. With a run URL it leads with the line to cite; without one it says it can't be."""
    head_line = "Benchmark: %s | head %s vs base %s" % (verdict, head_sha[:12], base_sha[:12])
    lines = [MARKER]
    lines.append(
        "**%s | %s**" % (head_line, run_url) if run_url else "**%s**\n\n%s" % (LOCAL, head_line)
    )
    if message:
        lines += ["", message]
    if changes_benchmark:
        lines += ["", "**Warning:** this change edits the benchmark itself. Review that first."]
    if results:
        counts = ["%d %s" % (sum(r["verdict"] == v for r in results), v.lower()) for v in ORDER]
        lines += ["", ", ".join(c for c in counts if not c.startswith("0 ")), ""]
        timed = any("latency" in r for r in results)
        columns = ["Operation", "SQL per request", "Rows examined per request"]
        columns += ["Median ms"] if timed else []
        columns += ["Verdict"]
        lines += ["| %s |" % " | ".join(columns), "|---" * len(columns) + "|"]
        for r in sorted(results, key=lambda r: ORDER.index(r["verdict"])):
            note = ": " + _cell(r["note"]) if r["note"] else ""
            cells = [r["operation"]]
            for metric in ("statements", "rows"):
                cells.append("%s → %s" % (_number(r["base"], metric), _number(r["head"], metric)))
            if timed:
                timing = r.get("latency")
                cells.append(
                    "%.1f → %.1f" % (timing["base_ms"], timing["head_ms"]) if timing else "-"
                )
            cells.append(r["verdict"] + note)
            lines.append("| %s |" % " | ".join(cells))
    if not run_url:
        lines += ["", "**%s**" % LOCAL]
    return "\n".join(lines) + "\n"
