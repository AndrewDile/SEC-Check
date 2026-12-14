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
DC="docker compose --env-file .env.example -f docker-compose.yml -f docker-compose.e2e.yml"
E2E_SERVICES="ingestion-worker notification-service feed-mock mailpit monitor"
COV=.coverage-ci   # unit test coverage reports, removed at the end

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
  rm -rf "$COV"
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

# The worker's and notifier's unit tests import their code, so their coverage is measured here, not
# in the stack. The Core API's tests reach it mostly over HTTP, so the run's total covers it.
PYCOV="uv run --with coverage==7.6.10 python -m coverage"
pycov() {  # name, package
  $PYCOV run --data-file="$COV/$1" --source="$2" --omit="*/tests/*,*/line_coverage.py" \
    -m unittest discover -s "$2/tests" -t .
  $PYCOV json -q --data-file="$COV/$1" -o "$COV/$1.json"
}
mkdir -p "$COV"
(cd tester && python3 -m unittest discover -s tests)
(cd monitor && python3 -m unittest discover -s tests)
pycov worker ingestion_worker
pycov notifier notification_service
(cd api && API_URL=$SYSTEM DB_HOST=127.0.0.1 DB_PORT=$DB_HOST_PORT npm test)

# The web app's browser and API tests, through Caddy. They wipe the real data before each test, so
# they run here, before the worker and notifier start. Chromium is installed on first use (CI also
# needs its system libraries).
UI="uv run --no-project --with-requirements ui_tests/requirements.txt"
$UI python -m playwright install ${CI:+--with-deps} chromium
# LOGS_USER and LOGS_PASSWORD are the test login in docker-compose.e2e.yml, which lets the dashboard tests in
WEB_URL=http://localhost:$HTTP_PORT CORE_URL=$SYSTEM LOGS_USER=e2e LOGS_PASSWORD=e2e-password $UI python -m unittest discover -s ui_tests -v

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

# Close the coverage window: print the run's total and the unit tests', and add them to the CI job summary
python3 - "$SYSTEM" "$COV" <<'EOF'
import json, os, re, sys, urllib.request

coverage = json.load(urllib.request.urlopen(sys.argv[1] + "/test/report?session_id=ci-total"))["coverage"]
# code counts only the Core API; basis lists every service measured, so sum them for the run's total
names = "Core API|web app|ingestion worker|notification service"
found = [(int(c), int(t)) for c, t in re.findall(r"\b(?:%s) (\d+)/(\d+)" % names, coverage["code"]["basis"])]
coverage["services"] = {
    "covered": sum(c for c, _ in found) if found else None,
    "total": sum(t for _, t in found) if found else None,
    "basis": "Lines of every service measured, summed from code's basis",
}
rows = []
for key in ("component", "code", "services"):
    m = coverage[key]
    shown = "null" if m["covered"] is None else "%d/%d" % (m["covered"], m["total"])
    print("Total coverage %-11s %s   %s" % (key + ":", shown, m["basis"]))
    rows.append("| %s | %s | %s |" % (key, shown, m["basis"].replace("|", "\\|")))

# Separate from the total: coverage.py counts statements, and these ran outside the stack
cov = sys.argv[2]
unit = []
for name, f in (("ingestion worker", "worker"), ("notification service", "notifier")):
    t = json.load(open("%s/%s.json" % (cov, f)))["totals"]
    unit.append((name, t["covered_lines"], t["num_statements"], "coverage.py, statements"))
for name, covered, total, basis in unit:
    print("Unit test coverage %-21s %d/%d   %s" % (name + ":", covered, total, basis))
if os.environ.get("GITHUB_STEP_SUMMARY"):
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
        head = "## Coverage of the whole run\n\n| Coverage | Covered | Basis |\n|---|---|---|\n"
        f.write(head + "\n".join(rows) + "\n")
        f.write("\n## Unit test coverage\n\n| Service | Covered | Basis |\n|---|---|---|\n")
        f.write("\n".join("| %s | %d/%d | %s |" % u for u in unit) + "\n")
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
