# Deployment and operations

## Where it runs

There's one EC2 instance running Amazon Linux, with about 1 GB of RAM and 2 GB of swap. The
whole `docker-compose.yml` stack runs on it. Only port 22 needs to be open, for deploys: web
traffic arrives through the Cloudflare Tunnel.

## Public address

The site is at `https://sec-check.andrew-dile.net`, through a Cloudflare Tunnel. Cloudflare holds
the certificate, and the `tunnel` container (`cloudflared`) forwards requests to `caddy:80` over
an outbound connection, so no web port is open on the instance.

The container is in the `tunnel` compose profile, so only the server, whose `.env` sets
`COMPOSE_PROFILES=tunnel` and `TUNNEL_TOKEN`, starts it. CI and local stacks skip it.

Caddy trusts `X-Forwarded-For` from private addresses (`trusted_proxies` in `Caddyfile`), so the
Core API sees each client's real IP for its per-IP test session limit, not the tunnel's.

## Deployment

`deploy.sh` deploys the current checkout. CI runs it after tests pass on `main`, and you can
also run it from your machine with `DEPLOY_HOST` and `DEPLOY_KEY` set. It goes like this:

1. **Set up the host** over SSH. After the first run, this does nothing.
    - Installs Docker.
    - Installs pinned `docker-compose` and `docker-buildx` plugins.
    - Creates the swap file.
2. **Check disk space:** stops unless `/var/lib/docker` has at least 1500 MB free
   (`MIN_FREE_MB` in `deploy.sh`). That is enough to rebuild every image. Nothing has been
   copied or stopped yet, so the running site isn't affected. The failed deploy prints what is
   using the disk; `sudo docker builder prune` on the server clears old build cache, which
   deploys never remove.
3. **Copy the files:** `rsync --delete` of the repo to `~/sec-check/`. It skips `.env`, `.git`,
   `node_modules`, `dist`, `.venv` and caches.
4. **Check `.env`:** stops if `~/sec-check/.env` is missing.
5. **Restart:** `docker compose down`, then `up -d --build`, then `docker image prune -f`.

GitHub Actions needs two repo secrets:

- `DEPLOY_HOST`, as `user@host`
- `DEPLOY_SSH_KEY`, the private key's contents

Deploys queue rather than run at the same time.

**The server's `.env`** is installed by hand and never copied. Besides the database credentials
and tokens, set:

- `WEB_APP_URL` to `https://sec-check.andrew-dile.net`, for the claim links in notifications
- `TUNNEL_TOKEN`, and `COMPOSE_PROFILES=tunnel` to start the tunnel
- `SEC_USER_AGENT`
- both `LOGS_*` variables

Make it readable only by its owner: `chmod 600 ~/sec-check/.env`.

Every deploy recreates every container. That causes:

- a short outage
- in-memory state in the worker, notifier and tester is reset
- container logs from before the deploy are lost

The database volume is kept.

**Schema changes** are applied by the Core API when it starts: it runs each
`db/migrations/*.sql` not yet in `schema_migrations`, in name order. A database made before the
runner existed is taken to have `001_initial.sql` already. MySQL runs with `--disable-log-bin`,
because with binary logging only `SUPER` can create the migrations' triggers. A migration that
fails partway stops the Core API from starting, and MySQL can't roll back schema changes, so fix
the database by hand before restarting.

## Test mode

After a deploy, test mode is on: `/system` and dev mode are open to anyone. When nobody is
testing, turn it off at `/dashboard/` (the `/logs` login). Turn it back on before other teams run
their testers, or before running the UI tests against the server. See
[Web App](services/web-app.md#test-mode).

**Reset database**, at the top right of the same page, wipes the real data even with test mode
off. There's no backup, so only use it on data you don't need (see
[Web App](services/web-app.md#resetting-the-database)).

## Log viewer

`/logs/` runs [Dozzle](https://dozzle.dev): live, searchable logs for every container. It has
read-only access to the Docker socket and stores nothing itself.

Caddy protects it with `basic_auth`, using `LOGS_USER` and `LOGS_PASSWORD_HASH`:

```bash
docker run --rm -it caddy:2.10 caddy hash-password      # prompts for the password
```

Put the hash in `.env` **in single quotes**, because it contains `$`. **Set both variables or
neither:**

| `.env` | Result |
|---|---|
| Both set | Login works |
| Both empty | `/logs/` returns 401 for everyone; the rest of the site works |
| Only one set | Caddy refuses its config, and **the whole site goes down** |

After changing them, run `sudo docker compose up -d caddy`.

## Low memory or disk

The [monitor](services/monitor.md) checks the host every 30 seconds. When memory or the disk under
`/var/lib/docker` has been at 95% or more for three samples in a row, it dumps the database if
there's room, then stops every container but Caddy, the tunnel and itself, the database last.
The site then answers `503` with a short explanation.

To start again, free the space (`sudo docker builder prune`, `docker image prune`, or add disk),
then:

```bash
docker compose up -d
```

The monitor re-arms itself once usage is under the limit. Dumps are in the `monitor-data` volume;
see [Monitor](services/monitor.md#database-dump).

## What each service logs

| Service | Logs |
|---|---|
| Core API | Startup and migrations; one JSON line per request (operation, status, time, session, user); unexpected errors (with stack); outbound calls that failed 5 times; purged test sessions |
| Web app | One line per request (`log_requests`); startup summary |
| Ingestion worker | Events per poll, new incidents, failures (Python `logging`, timestamped) |
| Notification service | Every message sent through the `log` channel, retries, delivery summary |
| Tester | Session start and finish, crashes |
| Monitor | One line per sample (memory and disk %), and the whole shutdown if it happens |
| Caddy | Startup and errors only. Access logging is off |

## Docs

This site is built by the `docs` container (`docs/Dockerfile`):

1. A build stage installs MkDocs Material and `mkdocs-swagger-ui-tag` from
   `docs/requirements.txt`.
2. `docs/hooks.py` copies each service's OpenAPI files in, so the specs aren't duplicated.
3. It runs `mkdocs build --strict`, which fails on broken links.
4. A Caddy stage serves the result.

Locally, `./docs.sh` serves the site with live reload.

Swagger UI is bundled with the site. The Mermaid diagrams load their script from a CDN, so they
need internet access to render.

To add a page, put a Markdown file under `docs/pages/` and list it under `nav` in
`docs/mkdocs.yml`. To show a spec, add it to `SPECS` in `docs/hooks.py` and its `COPY` line in
`docs/Dockerfile`, then embed it with `<swagger-ui src="..."/>`.
