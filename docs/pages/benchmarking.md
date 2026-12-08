# Benchmarking

The benchmark compares the Core API on your change with the base commit: how much database work each
operation does, and how long it takes. It passes when no operation got more expensive. There are no
fixed budgets.

## Database work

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

## Timings

Both stacks run at once on the same machine, so the times are compared with each other and never with
a stored number.

- **Rounds:** one to warm up, then 9 measured, each from freshly seeded data.
- **Samples:** in each round, 20 requests per side per operation, one at a time. The sides take turns
  in blocks of 5, so anything that slows the machine hits both.
- **Ratio:** each round gives head's median time divided by base's.

An operation is **slower** when all of these hold, and still do when it's timed a second time:

- the median ratio over the rounds is above 1.20,
- the median difference is above 2 ms,
- at least 8 of the 9 ratios are above 1.10.

**Faster** is the mirror of the first three. Anything else counts as the same speed.

`/health`, which touches no database, is timed as a control. If it differs between the sides by more
than 1.15 times and 0.3 ms, the machine was too noisy: no timing is judged and the run is
`INCONCLUSIVE`. Run it again. Database work is still compared, and a regression there still fails.

The times are for comparison only. They come from a CI runner or your machine, not production.

## Verdicts

| Verdict | Meaning |
|---|---|
| `UNCHANGED` | The same work and speed as the base |
| `IMPROVED` | Less work, or faster, and nothing worse |
| `REGRESSED` | More work, or slower |
| `FAILED` | The base answers this request and your change doesn't |
| `ACCEPTED` | A regression this change declares (below) |
| `NO BASELINE` | Your change answers this request and the base doesn't, so there's nothing to compare |
| `ERROR` | Neither side answers it |

The run's result is `FAIL` with any `REGRESSED` or `FAILED`, else `ERROR` with any `ERROR`, else
`INCONCLUSIVE` if the timings couldn't be trusted, else `PASS`. It's `SKIPPED` when nothing under `api/`, `db/`, `docker-compose.yml`, `.env.example` or the
benchmark changed. The command exits 0 for `PASS`
and `SKIPPED`, 1 for `FAIL`, and 2 for `ERROR` and `INCONCLUSIVE`.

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
./bench.sh --counts-only   # database work only, much quicker
```

It needs Docker, Python and git. Once the images are cached it takes about 3 minutes, or 1 with
`--counts-only`; confirming a slowdown adds a little. It builds two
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

`metric` is `statements`, `rows` or `latency`. `max` is the highest value that's accepted: the new
number per request for `statements` and `rows`, and head's time divided by base's for `latency`.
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
