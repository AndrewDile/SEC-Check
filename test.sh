#!/usr/bin/env bash
# Run every test suite against a throwaway stack, as CI does. CI runs `./test.sh` before deploying.
#
# Hermetic: the stack is its own compose project (sec-check-test) with a fresh database, built from
# .env.example, never .env. It publishes on other ports (18080, 13306, 18025), so it doesn't touch a dev
# stack or its data, and it's torn down after every run, passed or failed, volumes included.
set -euo pipefail
cd "$(dirname "$0")"

export COMPOSE_PROJECT_NAME=sec-check-test
export HTTP_PORT=18080 DB_HOST_PORT=13306 MAILPIT_PORT=18025
SYSTEM=http://localhost:$HTTP_PORT/system
LOG_FILE=${TMPDIR:-/tmp}/sec-check-test-compose.log

# Throwaway secrets for a throwaway stack. The API tests need its DB credentials and tokens too.
set -a; . ./.env.example; set +a
# A throwaway login for /logs and /dashboard, so the UI tests can open the dashboard. .env.example
# leaves it empty, which locks both. The hash is of the password below (caddy hash-password).
export LOGS_USER=ci LOGS_PASSWORD=ci-logs-password
export LOGS_PASSWORD_HASH='$2a$14$A6Tt7rwOdErFUJcltuxx5.PyrkAeMm67OR0v4XFyv8tJM9QrDthMO'
DC="docker compose --env-file .env.example -f docker-compose.yml -f docker-compose.e2e.yml"
E2E_SERVICES="ingestion-worker notification-service feed-mock mailpit monitor"

if [ -n "$($DC ps -aq)" ]; then
  echo "A sec-check-test stack already exists: another ./test.sh is running, or one was killed." >&2
  echo "If none is running, remove it with: docker compose -p sec-check-test down -v" >&2
  exit 1
fi

cleanup() {
  local status=$?
  trap - EXIT INT TERM
  if [ "$status" -ne 0 ]; then
    $DC logs --no-color >"$LOG_FILE" 2>&1 || true
    if [ "$status" -eq 130 ]; then echo "Interrupted." >&2; else echo "Tests failed." >&2; fi
    echo "Container logs: $LOG_FILE" >&2
    if [ -n "${CI:-}" ]; then cat "$LOG_FILE"; fi
  fi
  $DC down -v --remove-orphans >/dev/null 2>&1 || echo "Couldn't remove the sec-check-test stack." >&2
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# Only what the tests use: the ingestion worker would poll the real SEC and CISA feeds
$DC up -d --build --wait db api tester caddy
for _ in {1..30}; do curl -sf "$SYSTEM/health" >/dev/null && break; sleep 1; done

# A coverage window over every suite that calls the stack, for the run's total. It's a test session
# no request joins: coverage counts all traffic between its /test/setup and /test/report.
curl -sf -X POST "$SYSTEM/test/setup" -H 'content-type: application/json' \
  -d '{"session_id": "ci-total"}' >/dev/null

(cd tester && python3 -m unittest discover -s tests)
(cd monitor && python3 -m unittest discover -s tests)
uv run python -m unittest discover -s ingestion_worker/tests -t .
uv run python -m unittest discover -s notification_service/tests -t .
(cd api && API_URL=$SYSTEM DB_HOST=127.0.0.1 DB_PORT=$DB_HOST_PORT npm test)

# The web app's browser and API tests, through Caddy. They wipe the real data before each test, so
# they run here, before the worker and notifier start. Chromium is installed on first use (CI also
# needs its system libraries).
UI="uv run --no-project --with-requirements ui_tests/requirements.txt"
$UI python -m playwright install ${CI:+--with-deps} chromium
WEB_URL=http://localhost:$HTTP_PORT CORE_URL=$SYSTEM $UI python -m unittest discover -s ui_tests -v

# The worker and notifier would report incidents into the real data the tests above use. The
# cross-team suite runs in its own test session, so they can be up for it. --no-deps, so the api
# isn't rebuilt and recreated, which would end the ci-total session.
$DC up -d --build --wait --no-deps $E2E_SERVICES
# The tester calls the system from inside the compose network, where Caddy is "caddy"
python3 tester/run_tests.py http://caddy/system --tester "http://localhost:$HTTP_PORT/tester"

# Each end-to-end test resets the real data first
E2E_SYSTEM_URL=$SYSTEM E2E_MAILPIT_URL=http://localhost:$MAILPIT_PORT \
  uv run python -m unittest ingestion_worker.tests.test_e2e -v

# The monitor, in dry run, through Caddy's login
E2E_MONITOR_URL=http://localhost:$HTTP_PORT/monitor \
  python3 -m unittest monitor.tests.test_e2e -v

# Close the coverage window: print the run's total, and add it to the CI job summary
python3 - "$SYSTEM" <<'EOF'
import json, os, sys, urllib.request

coverage = json.load(urllib.request.urlopen(sys.argv[1] + "/test/report?session_id=ci-total"))["coverage"]
rows = []
for key in ("component", "code"):
    m = coverage[key]
    shown = "null" if m["covered"] is None else "%d/%d" % (m["covered"], m["total"])
    print("Total coverage %-11s %s   %s" % (key + ":", shown, m["basis"]))
    rows.append("| %s | %s | %s |" % (key, shown, m["basis"].replace("|", "\\|")))
if os.environ.get("GITHUB_STEP_SUMMARY"):
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
        head = "## Coverage of the whole run\n\n| Coverage | Covered | Basis |\n|---|---|---|\n"
        f.write(head + "\n".join(rows) + "\n")
EOF

# Last, because it breaks the site: with the web app stopped Caddy has nothing to proxy to, and
# should answer with the monitor's maintenance page, not a bare 502. The monitor keeps answering.
$DC stop web_app >/dev/null
code=$(curl -s -o /tmp/sec-check-503.txt -w '%{http_code}' "http://localhost:$HTTP_PORT/")
if [ "$code" != 503 ] || ! grep -q "SEC-Check is stopped" /tmp/sec-check-503.txt; then
  echo "Expected Caddy's 503 maintenance page with the web app stopped, got $code" >&2
  exit 1
fi
curl -sf -u e2e:e2e-password "http://localhost:$HTTP_PORT/monitor/healthz" >/dev/null
echo "Monitor e2e: maintenance page 503 with the web app stopped"
