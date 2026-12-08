"""./bench.sh: compare the working tree's Core API with a base commit.

Exit code 0: no regression. 1: regression. 2: the benchmark could not run.
"""

import argparse
import http.client
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Tuple

from . import compare, workload
from .stack import Stack, StackError

ROOT = Path(__file__).resolve().parent.parent
ACCEPTED = "bench/accepted.json"
# A change outside these can't change what the Core API does with the database
RELEVANT = ["api", "db", "docker-compose.yml", ".env.example"]
HARNESS = ["bench", "bench.sh", ".github/workflows/bench.yml"]
EXIT_CODES = {"PASS": 0, "SKIPPED": 0, "FAIL": 1, "ERROR": 2, "INCONCLUSIVE": 2}


def git(*args: str) -> str:
    done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    if done.returncode:
        raise StackError("git %s failed: %s" % (" ".join(args), done.stderr.strip()))
    return done.stdout.strip()


def changed(base: str, paths: List[str]) -> bool:
    """Whether the working tree differs from base in any of these, untracked files included."""
    return bool(
        git("diff", "--name-only", base, "--", *paths)
        or git("ls-files", "--others", "--exclude-standard", "--", *paths)
    )


def export(ref: str, into: Path) -> None:
    archive = subprocess.Popen(["git", "-C", str(ROOT), "archive", ref], stdout=subprocess.PIPE)
    unpacked = subprocess.run(["tar", "-x", "-C", str(into)], stdin=archive.stdout)
    if archive.wait() or unpacked.returncode:
        raise StackError("could not export %s" % ref)


def accepted_in(tree: Path) -> List[Dict]:
    path = tree / ACCEPTED
    if not path.exists():
        return []
    entries = json.loads(path.read_text(encoding="utf-8"))
    for entry in entries:
        missing = {"operation", "metric", "max", "reason"} - set(entry)
        if missing or entry["metric"] not in ("statements", "rows", "latency"):
            raise StackError("bad entry in %s: %s" % (ACCEPTED, json.dumps(entry)))
    return entries


def timings(stacks: List[Stack], names: List[str]) -> Tuple[Dict[str, Dict], bool]:
    """Each operation's timing verdict, and whether the machine was too noisy to trust them."""

    def once(wanted: List[str]):
        measured = workload.time_operations(stacks, wanted)
        control = measured.pop(workload.CONTROL)
        judged = {}
        for name, result in measured.items():
            errors = result.get("errors", {})
            if "head" in errors:
                judged[name] = {"error": errors["head"]}
            elif not errors:
                judged[name] = compare.judge_latency(result["base"], result["head"])
                judged[name]["rounds"] = {side: result[side] for side in ("base", "head")}
        return judged, compare.noisy(control["base"], control["head"])

    judged, noisy = once(names)
    slower = [name for name, t in judged.items() if t.get("change") == "SLOWER"]
    if slower and not noisy:
        print("timing again to confirm: %s" % ", ".join(slower), file=sys.stderr)
        again, noisy = once(slower)
        for name in slower:
            if again.get(name, {}).get("change") != "SLOWER":
                judged[name]["change"] = "SAME"
    if noisy:
        for timing in judged.values():
            timing["change"] = "SAME"
    return judged, noisy


def run_stacks(base_tree: Path, counts_only: bool) -> Tuple[List[Dict], str, bool]:
    """The results, anything to say about them, and whether the timings are inconclusive."""
    accepted = compare.new_acceptances(accepted_in(ROOT), accepted_in(base_tree))
    stacks = [Stack("base", base_tree, 28080, 23306), Stack("head", ROOT, 28081, 23307)]
    for stack in stacks:
        if stack.exists():
            raise StackError(
                "A %s stack already exists: another ./bench.sh is running, or one was killed. "
                "If none is running: docker compose -p %s down -v" % (stack.project, stack.project)
            )
    measured = {}
    head_error = ""
    latency: Dict[str, Dict] = {}
    noisy = False
    try:
        for stack in stacks:
            print("%s: starting, seeding and measuring..." % stack.side, file=sys.stderr)
            try:
                stack.up()
                headers = workload.start_session(stack)
                workload.seed(stack, headers)
                stack.analyze()
                measured[stack.side] = workload.measure(stack, headers)
            except (StackError, workload.SeedError, OSError) as e:
                # A head that can't do what base just did is a failure of the change
                if stack.side != "head":
                    raise StackError("base: %s" % e)
                head_error = "Head didn't start or seed:\n\n```\n%s\n```" % str(e)[-2000:]
                failed = {"ok": False, "error": "not measured"}
                measured["head"] = {op.name: failed for op in workload.OPERATIONS}
            else:
                workload.end_session(stack, headers)
        if not counts_only and not head_error:
            both = [
                name
                for name, result in measured["head"].items()
                if result["ok"] and measured["base"][name]["ok"]
            ]
            latency, noisy = timings(stacks, both)
    finally:
        for stack in stacks:
            try:
                stack.down()
            except StackError as e:
                print("Couldn't remove %s: %s" % (stack.project, e), file=sys.stderr)
    results = compare.compare(measured["base"], measured["head"], accepted)
    compare.add_latency(results, latency, accepted)
    note = head_error
    if noisy:
        note = (
            "The machine was too noisy to compare timings: the control request differed between "
            "the sides. Counts are still valid. Run it again."
        )
    return results, note, noisy


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="./bench.sh",
        description="Compare the Core API's database work and speed with a base commit.",
    )
    parser.add_argument("--base", metavar="REF", help="default: where HEAD left origin/main")
    parser.add_argument("--json", metavar="FILE", help="also save the results as JSON")
    parser.add_argument("--markdown", metavar="FILE", help="also save the report as Markdown")
    parser.add_argument("--counts-only", action="store_true", help="skip the timings: much quicker")
    parser.add_argument(
        "--skip-unchanged", action="store_true", help="do nothing if the Core API is unchanged"
    )
    args = parser.parse_args(argv)
    signal.signal(signal.SIGTERM, signal.default_int_handler)  # so stacks are still removed

    # CI sets BENCH_HEAD_SHA to the PR's head; only then is the result citable
    ci_sha = os.environ.get("BENCH_HEAD_SHA") if os.environ.get("GITHUB_ACTIONS") else None
    run_url = None
    if ci_sha:
        run_url = "%s/%s/actions/runs/%s" % tuple(
            os.environ[k] for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")
        )
    else:
        print(compare.LOCAL, file=sys.stderr)

    base_sha = head_sha = "unknown"
    results: List[Dict] = []
    message = ""
    harness_changed = False
    try:
        base = args.base or git("merge-base", "origin/main", "HEAD")
        base_sha = git("rev-parse", "--verify", base + "^{commit}")
        head_sha = ci_sha or git("rev-parse", "HEAD")
        if not ci_sha and git("status", "--porcelain"):
            message = "Head is the working tree, which has uncommitted changes."
        harness_changed = changed(base_sha, HARNESS)
        if args.skip_unchanged and not changed(base_sha, RELEVANT + HARNESS):
            verdict = "SKIPPED"
            message = "No change to the Core API, the schema or the benchmark."
        else:
            with tempfile.TemporaryDirectory(prefix="sec-check-bench-") as temp:
                export(base_sha, Path(temp))
                results, note, noisy = run_stacks(Path(temp), args.counts_only)
            message = "\n\n".join(m for m in (message, note) if m)
            verdict = compare.overall(results, noisy)
    except (StackError, workload.SeedError, http.client.HTTPException, ValueError, OSError) as e:
        verdict, message = "ERROR", "The benchmark could not run:\n\n```\n%s\n```" % e
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130

    markdown = compare.report(
        verdict, results, base_sha, head_sha, run_url, message, harness_changed
    )
    print(markdown)
    if args.markdown:
        Path(args.markdown).write_text(markdown, encoding="utf-8")
    if args.json:
        data = {
            "verdict": verdict,
            "citable": bool(ci_sha),
            "base_sha": base_sha,
            "head_sha": head_sha,
            "run_url": run_url,
            "results": results,
        }
        Path(args.json).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(markdown)
    return EXIT_CODES[verdict]


if __name__ == "__main__":
    sys.exit(main())
