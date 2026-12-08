---
name: benchmark
description: Check a Core API or migration change for performance regressions, and cite the CI benchmark result in its PR. Use when a PR touches api/ or db/, when asked to show that performance holds or improved, or when the Benchmark check fails.
---

# Benchmarking a change

The rules are in `docs/pages/benchmarking.md`. It compares SQL statements and rows examined per
request with the base commit. It doesn't measure latency, so don't claim anything about speed in
time.

## While working

Ask the user, then run `./bench.sh` (or `./bench.sh --base HEAD` for uncommitted changes only).
This output is not citable.

For a `REGRESSED` operation, find the query in `api/src/db/mysql.ts` and fix it. If the extra work is
intended, ask the user before adding an entry to `bench/accepted.json`.

## Citing in the PR

After the PR's Benchmark check finishes:

1. Get the latest commit and the bot's comment:
   `gh pr view <number> --json headRefOid,comments`
2. In the comment starting `<!-- sec-check-bench -->` by `github-actions`, check the head SHA matches
   `headRefOid`. If it doesn't, the run isn't finished: wait for it.
3. Put its `Benchmark: ...` line, unchanged, in the PR description. If you claim an improvement,
   name the operations marked `IMPROVED`.

Report `FAIL`, `ERROR`, `ACCEPTED` and `NO BASELINE` results as they are. `SKIPPED` means nothing
was measured, so it isn't evidence of performance. Update the line after every push.
