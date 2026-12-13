# Known limitations

These are the known limitations of SEC-Check as delivered, grouped by area.

## Security

- **The login is a proof of concept** (gap G-6).
    - **Dev mode skips it while test mode is on.** Anyone can switch the sign-in page to dev
      mode and act as any user, on the deployed site too, until test mode is turned off on the
      dashboard.
    - **Nothing ties a request to a login.** In login mode the web app only checks that the
      `X-User` user is authenticated in the Core API, so anyone who knows a logged-in user's name
      can act as them.
    - **`LOGOUT` takes only a username**, so anyone can log anyone out.
    - **Any request naming an authenticated user keeps them logged in**, since `X-User` restarts
      the countdown.
    - No password rules, lockout or rate limit on `AUTH`.
- **The Core API's pod endpoints take no credentials.**
    - While test mode is on, anyone who can reach `/system/` can read and change every incident.
    - `/system/reset` without a test session **wipes the real data**, and anyone can call it.
      (`/test/setup` no longer does: it makes a separate copy for the session.)
    - **`X-User` is taken on trust.** Any caller can name any existing user, so the audit log's
      `actor` is only as reliable as the caller.
- **No authorization for decisions in the Core API.** Anyone can mark an incident material or
  reverse it (with a note). Only the web app checks `decision_teams`.
- **No permission levels.** Every user can do everything, including creating and removing teams
  and calling `/reset`. Adding roles would change `/system`'s behavior, so it needs the pod's
  agreement; it's left as future work.
- **Test session limits are per IP.** `/test/setup` is capped at `MAX_TEST_SESSIONS` active
  sessions and `SETUPS_PER_MINUTE` per client IP, which slows abuse but doesn't stop someone
  from filling the active sessions.
- **HTTPS ends at Cloudflare.** Cloudflare decrypts every request before forwarding it through
  the tunnel, so it can read all traffic, including the `/logs/` login. Inside the server,
  traffic is plain HTTP.
- **Static tokens.** The service-to-service bearer tokens never rotate.
- **Anyone can send timing records.** `POST /webapp/v1/timings` needs no sign-in, so made-up
  numbers can skew the latency dashboard. The web app only rejects impossible ones, and its cap of
  600 records a minute is shared, so a flood also stops real records being kept.

## Monitoring

- **The monitor has root on the host.** It needs the Docker socket read-write to stop containers,
  and anyone who controls it controls every container. Its only route in is `/monitor/` behind
  basic auth, and that route is read-only.
- **One level, no warning.** It acts at 95% memory or disk and never warns earlier. Per-container
  memory is reported but never triggers a stop.
- **The dump is best effort.** It's skipped on a nearly full disk, is on the same disk as the data,
  and old dumps are never pruned.
- **No automatic restart.** After a shutdown an operator has to run `docker compose up -d`.
- **It can't see a shared disk.** It reads the filesystem under `/var/lib/docker` only, so a full
  `/` on a separate volume goes unnoticed.
- **The dev stack too.** `docker compose up` starts the monitor on a developer's machine, where it
  can stop that machine's stack if the laptop's disk is 95% full. Set `MONITOR_DRY_RUN=true` to
  avoid that.

## Data and the audit trail

- **The audit chain isn't verified through any API.** `/logs` returns an incident's audit
  entries, but `verifyAuditChain()` has no endpoint, and entries not tied to an incident (teams,
  users, dependencies, `LIST` calls) can't be read through the API.
- **`/reset` erases the audit history** of the data it wipes.
- **The append-only triggers trust the database account.** The Core API uses one MySQL account,
  which can add itself to `purge_tokens` or drop the triggers, so anyone with its password can
  change the history. Enforcing it would need a separate account that can't delete or alter those
  tables, with purges done by one that can.
- **Only one company.** Every dependency belongs to `company_id: "default"`.
- **The web app's teams and users come from its settings.** The Core API stores teams, users and
  members, but the web app on `main` still reads its own `settings.json`, so a user added only in
  the web app is rejected as `X-User`.
- **Dependencies are bare names.** They have no version, CPE, PURL or CIK, so the worker can
  match only on names, and EDGAR's CIK match never fires.
- **Holidays end with 2027.** `business_calendar` has to be extended for later years.
- **Partial writes.** The web app's multi-step operations aren't atomic; a failure partway leaves
  the earlier steps in place, and reports them in `Completed_Steps`.
- **Failed migrations need a hand.** MySQL can't roll back schema changes, so a migration that
  fails partway has to be repaired by hand.

## Ingestion and notifications

- **With no teams, nobody is notified.** A reset leaves no teams, so a notice sent before any are
  created has no recipients and isn't sent again later.
- **Email needs an SMTP account.** Until `SMTP_HOST` and `SMTP_FROM` are set, email notices are
  reported as `failed`. A team without contacts still only gets a line in the notifier's log.
- **The mail server's certificate isn't checked.** Email is encrypted, but `smtplib` doesn't verify the server by
  default, so someone intercepting the connection could read `SMTP_PASSWORD`.
- **Teams' webhook hosts are assumed.** The Core API and notifier accept Workflows webhooks on
  `*.logic.azure.com` and `*.api.powerplatform.com`. Check a real Workflows URL against these.
- **Slack's and Teams' rate limits aren't respected.** A `429` is retried on the usual schedule
  (2 s, 4 s, ...), not after the `Retry-After` the service asks for.
- **Team contacts can only be set through the API** (`/teams ADD_CONTACT`). The web app has no
  screen for them yet.
- **MATERIAL decisions don't go through the notification service.** The web app's notice for a
  `MATERIAL` decision is only a database record, made through `/notifier NOTIFY`.
- **Failed calls are eventually dropped.**
    - The Core API's calls to the worker and notifier are retried 5 times, then dropped with one
      error line.
    - The retry queue is in memory, so a restart loses it.
    - If the notifier can't report its delivery results to the Core API, they're lost: it doesn't
      retry, and the audit log never records them.
- **State that a restart loses:**
    - **Notifier:** the record of which notifications it already accepted, so a retry after a
      restart may send twice.
    - **Worker:** its dependency cache (it reloads it).
    - **Tester:** its reports.
- **Matching is name-based and ignores versions.** False positives are expected; the team that
  claims an incident checks whether its version is affected.
- **EDGAR's search API is undocumented.** It can change without notice.
- **Limited lookback for new dependencies.** A new dependency is checked against all of KEV, but
  EDGAR only as far back as `LOOKBACK_DAYS` (30). Older low-confidence KEV matches are skipped.
- **Backfilled incidents are silent.** Older KEV matches appear as incidents without a notification.
- **Low-confidence matches carry the source's priority.** A vendor-only or product-only match can
  still be labelled `[CRITICAL]` in its notification.
- **Later matches are only partly visible.** A dependency added to an existing incident appears in
  the notification and the audit log. The web app still shows only the first dependency.

## Testing

- **Missing tests.** The worker's feed parsers and the notifier's `log` channel and result report have none.
  Slack and Teams are only tested against fakes in unit tests. Email is also tested end to end, against Mailpit
  without encryption. Nothing tests the real services. The web app's tests aren't in this repo.
- **Coverage is shared with other traffic.** Neither V8 nor `line_coverage.py` can tell one
  client's requests from another's, so overlapping sessions and real users count too (`basis`
  names the sessions).
- **The Core API's total grows with its uptime.** V8 only reports a function once it's compiled,
  and Node compiles lazily, so a function nothing has called yet may be missing from the total.
  The same build and suite reported 928 lines in its first run and 953 in its second. Compare
  `covered` across runs; the percentage overstates coverage, most on a freshly started process.
- **The Core API's coverage is by file.** It leaves out `coverage.js` and `testing.js`, but V8
  counts the rest of the process: the retry timers and the session code in `mysql.ts`
  (`createSession`) count when they run, and code that only runs at startup (migrations, the
  pool) is in the total but can never be covered. The Python services leave out their
  `/coverage` answers, health checks and the worker's polling.
- **Sessions don't reach the worker.** Test sessions never send it dependencies, and its polling
  doesn't count, so a cross-team run shows it at or near zero.
- **The run's total leaves out some tests.** The unit, database and tester self-tests import the
  code instead of calling the stack, so they don't count, and nothing in CI uses the web app.
  No request joins its `ci-total` session either, so a run longer than `SESSION_IDLE_MINUTES`
  would end it early as idle.
- **Coverage costs speed.** Precise block coverage runs for the whole Core API process.
  `CODE_COVERAGE=off` turns it off. The Python services pay once per line per session, plus
  every line of a health check or the worker's polling, which is left switched on.
- **A restart ends every open test session**, and their timings so far are lost.
- **Testers must send `X-Session-ID`.** A tester that names its session another way works on the
  real data until its header is added to `SESSION_HEADERS`.

## Benchmarking

- **No timings.** Only SQL statements and rows examined are compared, so a change that is slower in
  the Core API's own code passes.
- **No concurrency.** Requests are sent one at a time, so lock contention (such as on the audit
  chain's head row) doesn't show.
- **Part of the API.** `/ingest/*`, `/notif/*`, `/reset`, `/test/*` and the delete, remove and
  contact methods aren't measured, nor are the other services.
- **Small steps add up.** With no fixed budgets, rows examined can grow by under 10% a PR unnoticed.
- **A PR runs its own benchmark.** It warns when the benchmark changed; review is the guard.

## Test mode

- **It's on after every restart.** The switch is kept in memory, so a deploy, crash or reboot
  reopens `/system` and dev mode until someone turns it off again.
- **One password guards it**: the `/logs` login. Anyone with it can reopen everything.
- **Off only closes the doors from outside.** The worker, notifier and web app reach the Core
  API inside Docker, and anyone on the server itself can still reach every container.
- **It also stops the service user.** `core-gateway` signs in like dev mode, so it's refused too.
- **`/system` depends on the web app.** Caddy asks the web app before each `/system` request,
  so while the web app is down or restarting, `/system` answers 502.
- **Other teams can't test while it's off.** Their testers get 403 `TESTING_DISABLED`.
- **The dashboard can wipe the real data.** **Reset database** works whether test mode is on or
  off, guarded only by the `/logs` login and a confirmation, and there's no backup to undo it.

## Latency dashboard

- **It resets.** The records are kept in memory, so a restart or deploy empties the dashboard.
- **The Core API's time includes its database.** It's measured from the web app, so slow code
  and slow queries look the same, as does the hop between the containers.
- **Only the web app's own users.** Requests from other clients (the cross-team testers, the API
  docs' **Try it out**) aren't timed.
- **Best effort.** A record is sent after the page redraws, so one in flight is lost if the tab
  closes. Clicking again before an action finishes drops the first one.
- **Page loads count downloads.** On `page-load`, fetching the HTML, scripts and fonts counts as
  browser time.

## Operations

- **The health checks don't look far.**
    - The worker has no health endpoint; its Docker health check only connects to its port.
    - The Core API, Caddy, tester, log viewer and docs have no Docker health checks.
- **Limited observability.**
    - There are no alerts. Request timings are summarized only per test session; for the real
      data there are just the per-request log lines.
    - Container logs are lost on every deploy.
    - Container logs aren't rotated, which risks filling the small disk.
- **Downtime on deploy.** Every deploy restarts every container, with a short outage.
- **Cloudflare cuts off requests after 100 seconds.** A `POST /tester/test/run` against a slow
  target can take up to 240 seconds (`run_budget`), and the caller then gets a 524 error.
- **One server.** A single small EC2 instance with no redundancy and no automated backups of
  the database.

## For the pod

Open questions to settle with Team 18, since they change the shared contract or how each other's
testers behave:

- **`/reset` without a session wipes the real data.** Should it need an admin token, now that test
  sessions have their own data?
- **The session header.** We read `X-Session-ID`; Team 18's tester uses a different one. We need
  one name (or both in `SESSION_HEADERS`).
- **Reversing a materiality decision.** The spec doesn't say whether `MATERIAL` can be changed
  back, who may do it, or whether the filing deadline restarts. We require a `Note`, audit it as
  `MATERIALITY_REVERSED`, and never restart the deadline. A test that reverses a `MATERIAL`
  incident without a `Note` fails against us.
- **Per-person tasks (AC-04).** The plan's independent evaluation assigns a task with a deadline
  to a person. We route work to teams (notify and claim) and keep one filing deadline per
  incident.
- **Extensions to agree on:** `Filing_Deadline` on incidents, `Note` on `EDIT`, `Audit_Entries` on
  `/logs`, `Members` on `/teams GET`, and `GET`, `LIST`, `Contact_Channel` and `Display_Name` on
  `/users`.
- **Gaps in contract v1.0.2:**
    - Its Types list `DELETE` for `/teams` and `/users`, but its OpenAPI says `REMOVE`. `/teams` takes `DELETE`; `/users` takes both.
    - It doesn't name the errors for adding an existing member or removing a non-member. We use
      `USER_EXISTS` and `USER_DNE`.
    - `Contact` is one string with no channel, so we added `Contact_Channel`.
    - `Auth_Hash` has no defined hashing scheme and nothing verifies it yet.
- **Multi-step operations in one request (`/batch`).** Not built. Worth deciding for Phase 5
  whether the pod wants it, and with what limits.
- **Still open from Phase 3:** the `Incident_ID` type (integer, string or UUID), and how to
  handle unknown team names.
