# Benchmarking

The benchmark compares how much database work the Core API does on your change with what it did on
the base commit. It passes when no operation got more expensive. There are no fixed budgets.

It measures work, not time: **latency isn't measured yet.**

## What's measured

For each operation, averaged over 5 requests:

| Measure | Regression when |
|---|---|
| SQL statements per request | any increase |
| Rows examined per request | more than 10% **and** more than 10 rows higher |

Rows examined catches lost indexes and full scans that leave the statement count unchanged. Both
numbers come from MySQL's statement history, so the API needs no instrumentation, and the same code
gives the same numbers on any machine.

The operations are listed in `bench/workload.py`: reading, creating and editing incidents and
tickets, Form 8-K, logs, teams, users, dependencies and the notifier.

## Verdicts

| Verdict | Meaning |
|---|---|
| `UNCHANGED`, `IMPROVED` | No more work than the base |
| `REGRESSED` | More work than the base |
| `FAILED` | The base answers this request and your change doesn't |
| `ACCEPTED` | A regression this change declares (below) |
| `NO BASELINE` | Your change answers this request and the base doesn't, so there's nothing to compare |
| `ERROR` | Neither side answers it |

The run's result is `FAIL` with any `REGRESSED` or `FAILED`, else `ERROR` with any `ERROR`, else
`PASS`. It's `SKIPPED` when nothing under `api/`, `db/`, `docker-compose.yml`, `.env.example` or the
benchmark changed. The command exits 0 for `PASS` and `SKIPPED`, 1 for `FAIL` and 2 for `ERROR`.

## In CI, and citing a result

`.github/workflows/bench.yml` runs on every PR. The base is the branch the PR merges into. The result
goes to the job summary, a `benchmark` artifact and one PR comment, which each new run replaces. A PR
from a fork gets no comment.

To cite a result in a PR, quote its first line, which names both commits and links the run:

```
Benchmark: PASS | head <sha> vs base <sha> | <run URL>
```

- **Check the head SHA is the PR's latest commit.** A result for an older commit says nothing about
  the newer ones.
- **Only CI's result counts.** A local run is marked `LOCAL RUN - NOT CITABLE` and has no run URL.
- **A warning appears when the PR edits the benchmark.** Review that change first, since a PR runs
  its own version of the benchmark.

## Running it locally

```bash
./bench.sh                 # compare the working tree with where HEAD left origin/main
./bench.sh --base HEAD     # compare only your uncommitted changes
```

It needs Docker, Python and git, and takes about a minute once the images are cached. It builds two
throwaway stacks (database and Core API only), `sec-check-bench-base` and `sec-check-bench-head`, on
ports 28080, 28081, 23306 and 23307, and removes them afterwards. It reads `.env.example`, never
`.env`. If a run is killed outright, remove what's left with
`docker compose -p sec-check-bench-base down -v` (and `-head`).

## Accepting a regression

A change that needs the extra work says so in `bench/accepted.json`:

```json
[
  {
    "operation": "tickets NEW",
    "metric": "statements",
    "max": 17,
    "reason": "checks the team is still active"
  }
]
```

`metric` is `statements` or `rows`, and `max` is the highest new value per request that's accepted.
An entry counts only in the change that adds it. Once merged it's ignored, so it can't hide a later
regression, and old entries can be deleted.

## Changing the workload

Both sides run the head's copy of the benchmark, so a new operation is measured on the base too. If
the base doesn't have that endpoint, it shows `NO BASELINE`. Seeding runs on both sides: a seed step
the base can't do stops the run with `ERROR`. `bench/` uses only the standard library and imports no
system code. Its rules have unit tests:

```bash
python3 -m unittest discover -s bench/tests -t .
```
