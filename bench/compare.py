"""Verdicts and the report. No I/O, so the rules can be tested without Docker."""

from typing import Any, Dict, List, Optional

# Rows examined must change by more than both of these to count
ROWS_RATIO = 0.10
ROWS_MINIMUM = 10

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


def _judge(name: str, before: Dict, after: Dict, accepted: List[Dict]):
    worse = []
    if after["statements"] > before["statements"]:
        worse.append("statements")
    if _rows_changed(before["rows"], after["rows"]):
        worse.append("rows")
    if worse:
        reasons = []
        for metric in worse:
            for entry in accepted:
                if (
                    entry["operation"] == name
                    and entry["metric"] == metric
                    and after[metric] <= entry["max"]
                ):
                    reasons.append(entry["reason"])
                    break
        if len(reasons) == len(worse):
            return "ACCEPTED", "; ".join(reasons)
        return "REGRESSED", "more " + " and ".join(worse)
    if after["statements"] < before["statements"] or _rows_changed(after["rows"], before["rows"]):
        return "IMPROVED", ""
    return "UNCHANGED", ""


def overall(results: List[Dict]) -> str:
    verdicts = {r["verdict"] for r in results}
    if verdicts & set(FAILING):
        return "FAIL"
    if "ERROR" in verdicts or not results:
        return "ERROR"
    return "PASS"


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
        lines += [
            "| Operation | SQL per request | Rows examined per request | Verdict |",
            "|---|---|---|---|",
        ]
        for r in sorted(results, key=lambda r: ORDER.index(r["verdict"])):
            note = ": " + _cell(r["note"]) if r["note"] else ""
            lines.append(
                "| %s | %s → %s | %s → %s | %s%s |"
                % (
                    r["operation"],
                    _number(r["base"], "statements"),
                    _number(r["head"], "statements"),
                    _number(r["base"], "rows"),
                    _number(r["head"], "rows"),
                    r["verdict"],
                    note,
                )
            )
    if not run_url:
        lines += ["", "**%s**" % LOCAL]
    return "\n".join(lines) + "\n"
