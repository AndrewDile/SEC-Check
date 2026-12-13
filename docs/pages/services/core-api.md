# Core API

**Folder:** `api/`. **Stack:** Express 5 on Node 24, TypeScript, MySQL through `mysql2`.
**Port:** 3001 inside the stack, `/system/` through Caddy.

The Core API owns the data and implements the pod's Core API contract (v1.0.2, which added `/teams` and
`/users`). It also adds:

- `LIST` methods the web app needs
- the cross-team testing endpoints, with a separate copy of the data per test session
- private endpoints for the ingestion worker and notification service

| File | What's in it |
|---|---|
| `src/coreapi.ts` | Express app, scope and actor middleware, validation, the pod contract endpoints, error handler |
| `src/context.ts` | The request's scope and actor (`AsyncLocalStorage`), which every database method reads |
| `src/db/api.ts` | The `Database` interface and domain types. Each method notes the errors it can throw |
| `src/db/mysql.ts` | `MySqlDb`, the MySQL implementation, with the audit chain and transactions |
| `src/db/migrate.ts` | Applies `db/migrations/*.sql` at startup, each once |
| `src/calendar.ts` | Business days for the Form 8-K filing deadline |
| `src/services.ts` | `/ingest/*` and `/notif/*`, and the outbound calls to the worker and notifier |
| `src/testing.ts` | `/test/setup` and `/test/report` for the cross-team tester, and test session limits |
| `src/coverage.ts` | Per-session code coverage: its own from V8, plus the Python services' |
| `src/metrics.ts` | Request log lines and per-session request timings |

There is no OpenAPI file for the pod contract in this repo; the pod keeps it. The endpoints the
worker and notifier call are in their `core_api.openapi.yaml` files, shown on the
[ingestion worker](ingestion-worker.md#interfaces) and
[notification service](notification-service.md#interfaces) pages.

## Conventions

- **Requests:** every pod endpoint is a `POST`, with the operation in the body's `Method` field
  (`method` for `/dependencies`).
- **Headers:**
    - `X-Session-ID` runs the request in that test session's data. A session that isn't active
      gives `INVALID_DATA`. Without it, the request uses the real data.
    - `X-User` names who is acting, for the audit log. It must be a user of that data
      (`INVALID_DATA` otherwise). Without it the actor is `Unknown`. It isn't authenticated.
- **Timestamps:** `Timestamp` must be an RFC 3339 date-time **with its offset**, `Z` or
  `±hh:mm` (e.g. `2026-09-25T20:00:00Z` or `2026-09-25T16:00:00-04:00`), a real date and time,
  and at most 5 seconds in the future. Without an offset, or in any other format, it's
  `INVALID_DATA`. It is checked on every method except `LIST`. Any offset is accepted; responses
  always give times in UTC (`...Z`).
- **Errors:** status 400 and `{"Error": "<type>", "Message": "..."}`. The types are
  `INVALID_DATA`, `UUID_EXISTS`, `UUID_DNE`, `DP_EXISTS`, `DP_DNE`, `TEAM_EXISTS`, `TEAM_DNE`,
  `USER_EXISTS` and `USER_DNE`.
    - Body that isn't valid JSON: `INVALID_DATA`.
    - Anything unexpected: 500 `INTERNAL_ERROR`, logged to stderr.
    - Under `/test/` errors use the tester's format instead: `{"message": "...", "source": "system"}`.
- **Validation:**
    - `Incident_ID`: any non-empty string of at most 64 characters, `_` included.
    - Ticket numbers are read from the right, since the ticket number and version are always
      digits. On `/tickets`, `Ticket_number` is read after the request's `Incident_ID`
      (`<Incident_ID>_<n>`, `<Incident_ID>_<n>_<version>`, or just `<n>`). On `/notifier`,
      `Ticket_Number` is split at its last `_`: `A_1_1` is ticket 1 of incident `A_1`.
    - `Description`: at most 5000 characters.
    - `Dependency` (or `Dependency_Name`): optional; if given, a string of at most 255 characters.
    - Team names on `/tickets` (`Team_list`) and `/notifier` (`Team_Names`) must be teams that
      exist, i.e. were created through `/teams`. A reset leaves none. Others: `INVALID_DATA`.
    - Any field too long for its column: `INVALID_DATA`.
- **Transactions:** each database method runs in one transaction, audit entry included, and is
  retried up to 5 times on a deadlock. A response is built from what that one transaction read.

## Pod contract endpoints

### `POST /incidents`

| Method | Needs | Does | `Status` |
|---|---|---|---|
| `NEW` | `Incident_ID`, `Timestamp`, `Description`; optional `Dependency` (or `Dependency_Name`), `Materiality`, `Severity`, `Urgency` | Creates an incident. Missing decision fields default to `UNDECIDED` | `Created` |
| `EDIT` | `Incident_ID`, `Timestamp`, `Description`; optional fields as for `NEW`, and `Note` | Updates the fields it's given. `Dependency: ""` clears the dependency. Changing `Materiality` away from `MATERIAL` needs a `Note` (`INVALID_DATA` without one) | `Edited` |
| `GET` | `Incident_ID`, `Timestamp` | Returns the incident, and audits the read | `Data Fetched` |
| `LIST` | nothing | Every incident (extension for the web app), audited as one `INCIDENTS_LISTED` | `Listed` |
| `FORM_8K` | `Incident_ID`, `Timestamp` | The Form 8-K Item 1.05 export (extension for the web app, below). `INVALID_DATA` unless the incident is `MATERIAL`. Audited as `FORM_8K_READ` | `8-K View Assembled` |

The response has `Incident_ID`, `Description`, `Dependency` (when set), `Materiality`,
`Severity`, `Urgency` and `Timestamp`. While the incident is `MATERIAL` it also has
`Filing_Deadline` (`YYYY-MM-DD`, extension): 4 business days after the first `MATERIAL`
determination, which later changes never restart (see [Data model](../data-model.md)). `LIST`
returns `{"Incidents": [...]}`.

`Note` is an extension: the reason for the edit, stored in the audit entry.

`FORM_8K` arranges the incident's tickets and audit entries by Item 1.05's sections, in one
transaction (`api/src/form8k.ts`). It helps prepare the filing; it doesn't fill it in or file it.

- **`Item_1_05.Nature`:** the incident description, then the latest version of each ticket. The
  web app's tickets recording user actions (`INTAKE`, `EDIT`, `DECISION`) are left out.
- **`Item_1_05.Scope`:** `Severity`, `Dependency_Name`, and `Teams_Involved` (teams on any ticket
  version, and the claiming teams).
- **`Item_1_05.Timing`:** `Discovered_At` (the incident's `Timestamp`), `Determined_At` (the first
  `MATERIAL` determination), and `Events`: every ticket version, oldest first, summarized to 300
  characters.
- **`Item_1_05.Material_Impact`:** the `Note` of every `EDIT` sent with `Materiality: MATERIAL`.
- **`Filing`:** `Determined_At` and `Filing_Deadline` (`YYYY-MM-DD`).
- **`Source_Tickets`:** every ticket version's strong ID.

### `POST /tickets`

| Method | Needs | Does | `Status` |
|---|---|---|---|
| `NEW` | `Incident_ID`, `Timestamp`, `Description`; optional `Ticket_severity`, `Ticket_urgency`, `Team_list` | Creates the next ticket number, at version 1 | `Logged` |
| `EDIT` | `Incident_ID`, `Timestamp`, `Ticket_number`, `Description`; optional fields as for `NEW` | Adds a new version, keeping the fields it isn't sent | `Edited` |
| `GET` | `Incident_ID`, `Timestamp`, `Ticket_number` | A weak ID (`<id>_<n>`) or bare number gives the latest version; a strong ID (`<id>_<n>_<v>`), as `/logs` lists them, gives that version | `Displayed` |
| `LIST` | optional `Team`, `Ticket_Claim` (`CLAIMED` or `UNCLAIMED`) | The latest version of every ticket, filtered (extension for the web app), audited as one `TICKETS_LISTED` | `Listed` |

The response has:

- **IDs:** `Ticket_ID` (strong) and `Ticket_number` (weak).
- **Incident fields:** `UUID_Description`, `Materiality_type`, `uuid_severity`, `uuid_urgency`.
- **Ticket fields:** `Ticket_Description`, `ticket_severity`, `ticket_urgency`, `Team_List`.
- **Claim:** `Ticket_Claim`, plus `Claimed_By` when the ticket is claimed.
- `Timestamp`.

### `POST /notifier`

| Method | Needs | Does | `Status` |
|---|---|---|---|
| `NOTIFY` | `Ticket_Number` (weak), `Team_Names` (non-empty) | Records one notification per team, in the database only | `Notified team` |
| `CLAIM` | `Ticket_Number`, `Team_Names` with exactly one team | Claims the ticket. Fails with `INVALID_DATA` if another team holds it. Of two teams claiming at once, one wins | `Claimed ticket` |

It returns `{"UUID", "Ticket_Number", "Status"}`. `UUID` is a number when the incident ID is
all digits (at most 15), so that it matches the contract's examples.

### `POST /logs`

It needs `Incident_ID` and `Timestamp`. It returns the incident's description, its decision
fields, and:

- `Ticket_ID_List`: every ticket version's strong ID, in the order they were created.
- `Audit_Entries` (extension): the incident's audit entries, oldest first, as `{"Seq", "Timestamp",
  "Event", "Actor", "Details"}`. The read itself is audited as `LOG_READ`, after the entries are
  read.

### `POST /teams`

| `Method` | Needs | Does | `Status` |
|---|---|---|---|
| `NEW` | `Team_Name` | Creates the team (`TEAM_EXISTS` if it's already there) | `Created` |
| `DELETE` | `Team_Name` | Removes it, its memberships and its contacts (`TEAM_DNE` if it isn't there). A team that tickets, notifications or claims refer to stays: `INVALID_DATA` | `Removed` |
| `GET` | `Team_Name` | Checks it exists (`TEAM_DNE` if not), and returns its `Members` and `Contacts` (extensions) | `Team Received` |
| `LIST` | nothing | Every team name, oldest first, as `Team_List` | `Teams Listed` |
| `ADD_USER` | `Team_Name`, `Username` | Adds the user to the team. `TEAM_DNE`, `USER_DNE` if the user doesn't exist, `USER_EXISTS` if they're already a member | `User added` |
| `REMOVE_USER` | `Team_Name`, `Username` | Takes the user off the team. `TEAM_DNE`, `USER_DNE` if they aren't a member | `User removed` |
| `ADD_CONTACT` | `Team_Name`, `Contact_Channel`, `Contact` | Adds a place the team's notices go, extension. `TEAM_DNE`; `INVALID_DATA` if the contact is invalid or the team already has it | `Contact added` |
| `REMOVE_CONTACT` | `Team_Name`, `Contact_ID` | Removes one of the team's contacts, extension. `TEAM_DNE`; `INVALID_DATA` if the team has no such contact | `Contact removed` |

`Team_Name` is 1-64 characters with no leading or trailing spaces, and required for every
method except `LIST`. The response has `Status`, plus `Team_Name` (every method except `LIST`),
`Team_List` (`LIST`), `Members` (`GET`) and `Username` (`ADD_USER`/`REMOVE_USER`).

**Team contacts.** Notices about new incidents go to teams, at their contacts, never to individual
users. A team can have any number of contacts, several on one channel included:

| `Contact_Channel` | `Contact` must be |
|---|---|
| `email` | An email address, at most 255 characters |
| `slack` | An `https://` Slack incoming webhook URL on exactly `hooks.slack.com` |
| `ms_teams` | An `https://` Teams Workflows webhook URL on a `*.logic.azure.com` or `*.api.powerplatform.com` host |

- **Host checks:** the URL is parsed and its host compared exactly. Look-alike hosts and internal
  addresses (such as `http://api:3001`) are rejected, so a contact can't point the notification
  service at the stack itself.
- **Masking:** a webhook URL works like a password, so it's returned and audited only masked, as
  `https://<host>/…<last 4 characters>`. Email addresses are shown in full.
- **Responses:** `ADD_CONTACT` returns `Contact_ID`, `Contact_Channel` and the masked `Contact`.
  `GET` returns them for each contact, as `Contacts`. Remove a contact by its `Contact_ID`.

### `POST /users`

| `Method` | Needs | Does | `Status` |
|---|---|---|---|
| `NEW` | `Username`, `Auth_Hash`; optional `Contact` | Creates the user (`USER_EXISTS` if it's already there). `Unknown`, `ingestion-worker` and `notification-service` are reserved | `Created` |
| `EDIT` | `Username`; optional `Auth_Hash` (replaces the stored credential), `Contact` | Updates them (`USER_DNE`) | `Edited` |
| `REMOVE` (or `DELETE`) | `Username` | Removes the user and their memberships (`USER_DNE`) | `Removed` |
| `GET` | `Username` | The user (`USER_DNE`), extension | `User Received` |
| `LIST` | nothing | Every user, as `Users`, extension | `Users Listed` |
| `AUTH` | `Username`, `Auth_Hash` | Checks the password. If it matches, marks the user authenticated for `AUTH_TIMEOUT_MINUTES`. Any failure (unknown user, wrong or missing password, a user with no password) is `INVALID_DATA` "Invalid username or password", and doesn't change whether the user is signed in. Proof of concept, extension | `Authenticated` |
| `LOGOUT` | `Username` | Marks the user not authenticated (`USER_DNE`). Logging out twice succeeds. Proof of concept, extension | `Logged out` |

`Contact` is profile information only: notices go to teams (see team contacts above), not to
users. Two optional extensions go with it: `Contact_Channel` (default `log`) and `Display_Name`. The response is `{"Username", "Status"}` plus, except for
`REMOVE`, `Contact`, `Contact_Channel`, `Display_Name` and `Teams`. `GET`, `LIST`, `NEW`, `EDIT`
and `AUTH` also return `Authenticated` (true or false) and, while it's true, `Authenticated_Until`.
`LOGOUT` returns only `{"Username", "Status": "Logged out"}`.

**The countdown restarts on use.** Any request whose `X-User` names a user who is still
authenticated moves their `Authenticated_Until` to `AUTH_TIMEOUT_MINUTES` from now. Once it
passes, the user reads as not authenticated until the next `AUTH`. `AUTH`, failed `AUTH` and
`LOGOUT` are in the audit log (`USER_AUTHENTICATED`, `USER_AUTH_FAILED`, `USER_LOGGED_OUT`).

`Auth_Hash` is never returned. It's stored salted and hashed again with scrypt, since whatever
the client sends works like a password. Only `AUTH` checks it.

### `POST /dependencies` (also `/dependancies`)

The contract spells the path both ways, so both work. It uses lowercase `method` and `dp_name`.

| `method` | Does | `status` |
|---|---|---|
| `NEW` | Adds the dependency (`DP_EXISTS` if it's already there) and, for the real data, tells the worker | `Added` |
| `MATCH` | Checks that it exists (`DP_DNE` if it isn't there) | `Exists` |
| `REMOVE` | Removes it (`DP_DNE` if it isn't there) and, for the real data, tells the worker | `Removed` |
| `LIST` | Every dependency name (extension) | `Listed` |

A test session's dependencies never reach the worker, so tests can't make it match real feeds.

### `POST /reset`

Send `{"method": "RESET"}`. It deletes the request's data, teams included, and restores its
default users (in no teams) and audit genesis:

- **With `X-Session-ID`:** only that test session's data.
- **Without:** the real data, and it tells the worker to delete every dependency.

It returns `{"status": "DB Wiped"}`. **It takes no authentication**, so anyone can wipe the real
data; this is on the list for the pod (see [Known limitations](../limitations.md#for-the-pod)).

### `GET /health`

`{"status": "ok"}` once `SELECT 1` answers. When the database can't be reached, it and every
other route but `/test/*` answer 503 `{"Error": "TIMEOUT", "Message": "The database is
unavailable; try again shortly."}`.

## Cross-team testing endpoints

These follow the course's cross-team testing interface (`src/testing.ts`). Each session gets its
own copy of the data (a scope), so sessions run in parallel and never touch the real data.

- **`POST /test/setup`:** send `{"session_id": "...", "setup": {...}?}`.
    - Creates the session's data with the default users and no teams, and starts measuring it.
    - Returns 201 `{"session_id"}`.
    - Session IDs are single use: an active or earlier session's ID gives 409.
    - Limits: at most `MAX_TEST_SESSIONS` active sessions and `SETUPS_PER_MINUTE` setups per
      client IP; past either, 429.
- **Requests in the session** send `X-Session-ID: <session_id>`.
- **`GET /test/report?session_id=...`:** ends the session and returns its report:
    - `coverage.code`: `covered` and `total` lines inside functions that ran between setup and
      report, counting only the Core API: it serves the project API, and a session reaches the
      others only behind it (the web app through the test-mode gate, the worker and notifier not
      at all). `basis` still gives every service's lines, under "Also measured, not counted";
      `./test.sh` sums them for the run's total. The Core API's come from V8's precise coverage
      of its compiled build (`dist/`), leaving out its own measuring (`coverage.js`, and
      `testing.js`: `/test/*` and session expiry). The web app's, worker's and notifier's come from their
      `line_coverage.py`, through `POST /coverage/snapshot` at setup and `GET /coverage` at
      report. It counts only lines that requests run: answering `/coverage`, the Docker health
      checks and the worker's polling add none, but the catch-ups the Core API asks the worker
      for do. A service that didn't answer at setup counts from when it started, if that was
      after setup. `basis` gives each service's lines, and names the services not measured and
      why: the error and the step, e.g. `HTTP 401 at /test/setup`, `ENOTFOUND at /test/report`,
      or `HTTP 409 at /test/report` when the service restarted during the session (also logged),
      `CODE_COVERAGE=off`, or the Core API not running its compiled build. It's `null` when no
      service was measured.
    - `coverage.component`: of the services measured, how many ran at least one line. `basis`
      names the ones reached and not reached.
    - Neither can tell one client's requests from another's, so sessions running at the same
      time, and real users, count too; `basis` names the overlapping sessions.
    - `metrics.requests`: per operation (path and `Method`), `count`, `errors` (status 400 or
      more), and `p50_ms`, `p95_ms` and `max_ms`.

    Asking again returns the stored report. An ID that was never set up gives 404.

A session idle for `SESSION_IDLE_MINUTES` ends by itself, with `metrics.ended: "idle"`. An ended
session's data is deleted `SESSION_IDLE_MINUTES` after it ends; its row in `test_sessions` and its
report stay. A restart ends every open session.

## Private endpoints for our services

| Endpoint | Token | Does |
|---|---|---|
| `GET /ingest/dependencies` | `INGEST_CORE_API_TOKEN` | Every dependency, as the worker's `Dependency` |
| `POST /ingest/incidents` | `INGEST_CORE_API_TOKEN` | See below |
| `POST /notif/notifications/{id}/results` | `NOTIF_CORE_API_TOKEN` | Stores the delivery results as a `NOTIFICATION_RESULTS` audit entry. An update notice's ID is `<incident>:deps:<hash>`. 404 if the incident isn't an ingested one |

The token also sets the audit log's actor: `ingestion-worker` or `notification-service`.

`POST /ingest/incidents` works like this:

1. It checks that `source`, `external_id`, `title`, `summary`, `source_url` and `detected_at`
   are strings.
2. A repeat `(source, external_id)` returns 200 with the stored payload, after adding any
   dependencies it doesn't list yet (`INCIDENT_MATCHES_ADDED`) and notifying the teams of them
   unless `backfill` is set. The rest of the payload stays as first reported, and nothing else
   happens.
3. Otherwise it creates an incident with a random 12-digit ID. A collision is retried up to 5
   times.
    - **Description:** `title`, `summary` and the source URL, cut to 5000 characters.
    - **Dependency:** the first matched dependency.
4. It returns 201 with the payload plus `id` and `created_at`.
5. It then notifies the teams:
    - It sends the notification service one `Recipient` per team contact, with the id
      `team:<team>:<contact id>`. A team with no contacts gets one recipient with
      `channel: "log"`, the team name as the address and the id `team:<team>:log`.
    - Teams that share a contact (the same channel and address) share one recipient, so a
      Slack channel or mailbox gets each notice once. Its `team_name` lists them, comma-separated.
    - Recipient ids never contain the address, since they're stored in the audit log.
    - `claim_url` is `${WEB_APP_URL}/app/#/incidents/<id>`.
    - It writes a `NOTIFICATION_SENT` audit entry.

## Observability

Every request writes one JSON line to stdout (see the log viewer at `/logs/`):
`{"at", "operation", "status", "ms", "db_queries", "db_ms", "audit_lock_ms", "session"?, "user"?}`.
`operation` is the route and `Method`, e.g. `/incidents NEW`. `db_queries` and `db_ms` count the
statements the request ran in MySQL (transaction begin and commit included) and their time.
`audit_lock_ms`, part of `db_ms`, is the wait for the audit chain's head (`audit_head ... FOR
UPDATE`): one at a time per scope, so under load it shows how long requests queue for the chain.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `3001` | Listen port |
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | `localhost`, `3306`, `seccheck` | MySQL |
| `DB_POOL_SIZE` | `10` | MySQL connections |
| `MIGRATIONS_DIR` | `../db/migrations` from the API (Compose mounts it at `/migrations`) | Migrations applied at startup |
| `WORKER_URL`, `NOTIFIER_URL` | unset | Where to send dependency events and notifications. Unset means skip |
| `WEB_APP_URL` | `http://localhost:8000` (Compose sets `http://localhost`) | Base of claim links |
| `WEB_APP_INTERNAL_URL` | unset (Compose sets `http://web_app:8000`) | Where to read the web app's code coverage. Unset means skip |
| `INGEST_*_TOKEN`, `NOTIF_*_TOKEN`, `WEBAPP_INBOUND_TOKEN` | none | See [Architecture](../architecture.md#service-to-service-authentication) |
| `SESSION_HEADERS` | `x-session-id` | Comma-separated headers a request may name its test session in |
| `MAX_TEST_SESSIONS` | `10` | Active test sessions at once |
| `SESSION_IDLE_MINUTES` | `30` | When an idle session ends, and how long after ending its data is deleted |
| `SETUPS_PER_MINUTE` | `20` | `/test/setup` calls per client IP per minute |
| `CODE_COVERAGE` | on | `off` stops measuring code coverage |
| `AUTH_TIMEOUT_MINUTES` | `30` | How long a user stays authenticated after `AUTH` or their last request |

## Tests

`api/test/` holds 87 vitest tests:

- **`calendar.test.ts`:** 2 unit tests of the filing deadline's business days. They always run.
- **`form8k.test.ts`, `coverage.test.ts`:** 2 unit tests each, of the Form 8-K export and the
  coverage report. They always run.
- **`db.test.ts`:** 31 tests of `MySqlDb` against a real MySQL. They skip unless `DB_USER` is set.
- **`api.test.ts`:** 50 HTTP tests against a running API. They skip unless `API_URL` is set.

The last two wipe the real data. `./test.sh` sets the variables and runs them all. See
[Testing](../testing.md).
