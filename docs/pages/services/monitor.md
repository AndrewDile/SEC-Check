# Monitor

**Folder:** `monitor/`. **Stack:** Python 3.12, standard library only. **Port:** 8200, inside the
stack, `/monitor/` through Caddy behind the `/logs` login.

The monitor watches the host's memory and disk, and stops the stack cleanly before either runs
out, so MySQL isn't killed mid-write by the kernel's OOM killer or a full disk. It doesn't call
the Core API or any other service, and nothing but Caddy calls it.

## What it watches

| Reading | From | Counts toward the limit? |
|---|---|---|
| Host memory | the host's `/proc/meminfo` (mounted at `/host/proc`): total minus `MemAvailable`, so the page cache counts as free | Yes |
| Host disk | the filesystem under `/var/lib/docker` (mounted at `/host/docker`), used as `df` counts it | Yes |
| Host swap | `/proc/meminfo` | No, reported only |
| Each container's memory | Docker's stats for the containers of its own compose project, without the page cache | No, reported only |

## When it acts

There is one level. When memory **or** disk is at or above `MONITOR_THRESHOLD_PERCENT` (95) for
`MONITOR_SUSTAINED_SAMPLES` samples in a row (3, taken `MONITOR_INTERVAL_SECONDS` = 30 apart), it
shuts the stack down, automatically. A dip under the limit resets the count.

1. **Dump the database**, if the disk under `/data` has at least `MONITOR_DUMP_MIN_FREE_MB` (300)
   free. Otherwise the dump is skipped and the log says why.
2. **Stop** every container of the compose project except `caddy`, `tunnel` and `monitor`, in
   service-name order, then `db` last, with Docker's 30 second grace period each. A container that
   won't stop is logged and doesn't hold up the others.
3. **Stay up.** Caddy answers `503` with an explanation (`handle_errors` in `Caddyfile`).

It does this once. It never restarts anything: an operator frees the space and runs
`docker compose up -d` (see [Operations](../operations.md#low-memory-or-disk)). Once usage is under
the limit again the monitor re-arms.

It only touches containers with its own compose project label, so another stack on the same host
is left alone.

## Database dump

`mysqldump --single-transaction` of `seccheck`, run inside the `db` container, gzipped to
`/data/seccheck-<UTC time>.sql.gz` in the `monitor-data` volume. A failed dump leaves no partial
file. Nothing prunes old dumps, and they're on the same disk as everything else.

## Status

`GET /monitor/status` returns the state (`ok` or `shutdown`), the latest sample, how many samples
in a row were over the limit, and what the last shutdown did (dump result, stopped services,
errors). `GET /monitor/healthz` answers `{"ok": true}`.

## Settings

All environment variables of the `monitor` service in `docker-compose.yml`.

| Variable | Default | Meaning |
|---|---|---|
| `MONITOR_THRESHOLD_PERCENT` | `95` | Memory or disk at or over this starts the shutdown |
| `MONITOR_INTERVAL_SECONDS` | `30` | Time between samples |
| `MONITOR_SUSTAINED_SAMPLES` | `3` | Samples in a row over the limit |
| `MONITOR_DUMP_MIN_FREE_MB` | `300` | Least free space for a dump |
| `MONITOR_DRY_RUN` | off | `true` logs what it would stop and stops nothing |
| `MONITOR_HOST_PROC`, `MONITOR_DISK_PATH`, `MONITOR_DOCKER_SOCKET`, `MONITOR_DUMP_DIR` | see `config.py` | Where it reads |

## Files

| File | What's in it |
|---|---|
| `secheck_monitor/watchdog.py` | Samples, counts, and decides |
| `secheck_monitor/shutdown.py` | The plan, the dump and the stops |
| `secheck_monitor/metrics.py` | Reading memory, disk and container stats |
| `secheck_monitor/docker.py` | A small Docker Engine API client over the socket |
| `secheck_monitor/server.py` | `/status` and `/healthz` |
