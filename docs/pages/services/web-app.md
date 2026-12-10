# Web app

**Folder:** `web_app/`. **Stack:** Python 3.12, standard library only, so there's nothing to
install. **Port:** 8000 inside the stack, `/` through Caddy.

The web app is the browser UI (`/app/`) plus a small backend, the **Web App API** at
`/webapp/v1`, which the UI calls. The backend keeps no state of its own: every operation becomes
one or more Core API calls.

## How it's built

| File | What's in it |
|---|---|
| `secheck_web/__main__.py` | Entry point: `python -m secheck_web [--core-url URL] [--host H] [--port P] [--settings FILE] [--quiet]` |
| `secheck_web/app.py` | Builds the routes **from the contract**, checks who's signed in, validates requests against the spec, maps errors |
| `secheck_web/handlers/` | One function per `operationId` (`@operation("...")`), plus a few routes the spec doesn't have (`@extension(...)`) |
| `secheck_web/core_client.py` | The **only** module that knows Core API paths and field names |
| `secheck_web/audit.py` | The wording of the intake, edit and decision audit tickets |
| `secheck_web/timing.py` | Latency timing: the `Server-Timing` header, and the browser's timing records with their summary |
| `secheck_web/dashboard.py`, `secheck_web/dashboard_static/` | The latency dashboard at `/dashboard` |
| `secheck_web/line_coverage.py` | Line coverage for the Core API's `/test/report`. The worker's and notifier's copies are generated from it |
| `secheck_web/validation.py` | A JSON Schema subset validator that runs on the contract |
| `secheck_web/web.py` | A small threaded HTTP server on `http.server` |
| `contracts/webapp_api.{yaml,json}` | The Web App OpenAPI contract the server runs on. **Generated, so don't edit it** (see below) |
| `config/settings.json` | Ports, Core URL, teams, development users, who may decide |
| `secheck_web/static/` | The UI: HTML, CSS and JS, with no build step |

The server routes requests from the contract:

- Each spec operation goes to the handler registered under its `operationId`.
- An operation with no handler answers `501 NOT_IMPLEMENTED`, and is listed at startup.
- Enums, lengths, patterns and required fields come from the contract. A spec change to one of
  those needs no code change.

## Functionality

- **Incidents:** manual intake, list, view, and edit the description or dependency. Each write
  adds an audit ticket.
- **Decisions:** record Materiality, Severity and Urgency with a rationale.
    - Only `decision_teams` may decide; any signed-in user can when that list is empty.
    - The first change to `MATERIAL` notifies every team (Core `/teams LIST`) through Core `/notifier`.
- **Tickets:** list them for an incident, create, view, edit (which adds a version), claim for
  one team, and notify teams.
- **Queue:** the tickets visible to a team, filtered by claim state.
- **Log:** the incident's ticket history. `/incidents/{id}/log/entries` (extension) gives each
  version in full.
- **Form 8-K view** (`MATERIAL` incidents only) shows the Core API's Item 1.05 export
  (`/incidents FORM_8K`): nature, scope, timing, material impact and the filing deadline.
- **Dependencies:** add, check and remove. Listing them is an extension.
- **Latency dashboard** (`/dashboard`): how long users wait after each kind of action, and where
  the time goes (see [below](#latency-dashboard)).
- **Teams** (Teams page): create and remove teams, and add or remove members.
    - **Teams** are stored by the Core API (`/teams`). Only existing teams can be used on tickets,
      notifications, claims and the queue. A team that tickets use can't be removed.
    - **Members** are stored in the database too. The web app changes them with `/teams`
      `ADD_USER`/`REMOVE_USER` and reads them with `/teams` `GET` and `/users` `GET`/`LIST`
      (`membership.py`). Removing a team removes its memberships.
    - A user's teams decide what they can claim and which queue opens first.

## Interfaces

**Web App API** (`/webapp/v1`): this is the contract the server runs on. If you're signed in to
the web app on the same host, **Try it out** sends real requests as that user, because the
session cookie is shared.

<swagger-ui src="../openapi/web_app/webapp_api.yaml"/>

**Routes the spec doesn't have** (extensions, all under `/webapp/v1`):

| Route | Auth | What |
|---|---|---|
| `GET /session` | yes | Who's signed in, their teams, and whether they may decide |
| `GET /dev/users` | no | The dev-mode sign-in list: every Core API user except service accounts. Only when `auth_mode` is `dev` |
| `POST /login` | no | `{"Username", "Password"}`: Core `/users AUTH`. Returns the session, like `GET /session` |
| `POST /register` | no | `{"Username", "Password"}`: Core `/users NEW`, then `AUTH`. 201 |
| `POST /logout` | no | Logs out the `X-User` user (Core `/users LOGOUT`) |
| `GET /health` | no | Liveness, and whether the Core API answers. Any Core reply counts, even an error |
| `GET /dependencies` | yes | Every dependency (uses Core `LIST`) |
| `GET /team-members` | yes | Every team with its members, and the users who can join (every Core API user except service accounts) |
| `POST /teams` | yes | Create a team: `{"Team_Name"}` (Core `/teams NEW`) |
| `DELETE /teams/{Team_Name}` | yes | Remove a team (Core `/teams DELETE`) and its memberships |
| `POST /teams/{Team_Name}/members` | yes | Add a user: `{"User"}`. `TEAM_DNE`, `USER_DNE`, or `INVALID_DATA` if already a member |
| `DELETE /teams/{Team_Name}/members/{User}` | yes | Remove a user from a team |
| `GET /incidents/{id}/log/entries` | yes | Every ticket version, with its details |
| `GET /test-mode` | no | `{"Test_Mode": true or false}`: whether test mode is on (see [Test mode](#test-mode)) |
| `GET /test-mode/gate` | no | Caddy asks before each `/system` request: 200 while test mode is on, 403 `TESTING_DISABLED` while it's off |
| `POST /timings` | no | One user action's timing from `app.js` (see [Latency dashboard](#latency-dashboard)). 202 |

**Outside `/webapp/v1`:** `/` redirects to `/app/`; `/app/*` serves the UI; `/openapi.json`
returns the contract. `POST /coverage/snapshot` and `GET /coverage?since=` give the Core API this
service's code coverage, with `Authorization: Bearer $INBOUND_TOKEN`. `line_coverage.py` answers
them in front of the server (`__main__.py`), so they run none of the web app's own lines, and it
doesn't count the Docker health check's `/webapp/v1/health`. Caddy answers 404 for both paths, so
only the Core API reaches them. `/dashboard/` serves the latency dashboard and `/dashboard/summary`
its data, and `GET`/`PUT /dashboard/test-mode` reads and changes [test mode](#test-mode)
(`{"Test_Mode": true or false}`). `POST /dashboard/reset` with `{"Confirm": "RESET"}` (and optionally
`"Sample_Teams": true`) wipes the real data (see [Resetting the database](#resetting-the-database)). All only with the `X-Dashboard-User` header that Caddy adds
after the `/logs` login (404 otherwise).

**Errors:**

- **Format:** the same envelope as the Core API, `{"Error", "Message"}`. Core errors pass through
  unchanged.
- **The web app's own errors:**

    | `Error` | Status |
    |---|---|
    | `UNAUTHORIZED` | 401 |
    | `FORBIDDEN` | 403 |
    | `NOT_FOUND` | 404 |
    | `METHOD_NOT_ALLOWED` | 405 |
    | `RATE_LIMITED` | 429 (`POST /timings` only) |
    | `TESTING_DISABLED` | 403 (`/test-mode/gate`, which Caddy passes on for `/system`, while test mode is off) |
    | `NOT_IMPLEMENTED` | 501 |
    | `UPSTREAM_UNAVAILABLE` | 502 |
    | `TIMEOUT` | 504 |

- **Multi-step operations:** when one fails partway, the error also has `Core_Path` and
  `Completed_Steps`, e.g. `["/incidents NEW"]`, because the steps already done aren't rolled
  back.

**Calls to the Core API:** every one carries `X-SECheck-Origin: webapp`. This lets a Core API
that forwards calls on to the web app ("gateway mode") avoid sending them back in a loop.

## Latency dashboard

`/dashboard` shows how long users wait after each kind of action, and which part of the system
the time went to. Only the web app is involved: the Core API isn't changed.

1. **The browser times each action.** `app.js` notes when the user clicks a button, link or table
   row, submits a form, picks from a list, goes back or forward, or loads the page. The action
   ends once the page has redrawn after its last request (and no request follows for 300 ms).
   Actions that make no request aren't recorded. Each is named after the `data-testid` of what
   was clicked (e.g. `nav-teams`, `intake-form`), `open <page>` for back and forward, or
   `page-load`.
2. **The web app times each request.** Every `/webapp/v1` response has a `Server-Timing` header:
   `webapp;dur=` (the whole request here), `core;dur=` (the part spent waiting on the Core API)
   and `corecalls;desc=` (how many Core API calls that was).
3. **The browser splits the wait** into four parts that add up to the total:

    | Part | How it's worked out |
    |---|---|
    | Browser | Everything outside the requests: loading the page, running code, redrawing |
    | Network | Each request's time in the browser, minus `webapp`: the internet, the Cloudflare tunnel and Caddy |
    | Web app | `webapp` minus `core` |
    | Core API | `core`: the Core API, its database, and the hop between the containers |

    Requests that overlap share the time they were open in proportion, so nothing is counted twice.
4. **The browser sends one record per action** to `POST /webapp/v1/timings`. The web app checks it
   (the parts must add up to the total, each at most 10 minutes) and keeps the last 5,000 in
   memory, accepting at most 600 a minute.
5. **The dashboard** summarizes them per action, slowest first: count, median, 95th percentile,
   slowest, and the average of each part, drawn as a bar with the numbers written out.

The dashboard is behind Caddy's `/logs` login. Without Caddy's `X-Dashboard-User` header, e.g. on
the web app's own port, `/dashboard` answers 404. The records reset whenever the web app restarts.

## Test mode

A switch at the top of `/dashboard` keeps the deployment open for testing. It's **on** when the
web app starts, and stays as set until the next restart (it's kept in memory).

| | On (default) | Off |
|---|---|---|
| `/system` (the Core API, which takes no credentials) | Open: Caddy lets it through | Closed: Caddy answers 403 `TESTING_DISABLED` |
| Dev mode (any user, no password) | Offered on the sign-in page | Gone from the sign-in page, and refused if sent anyway: `/dev/users` answers 404, and a request without `X-Sign-In: password` gets 401 |
| Password login | Works | Works |

Turn it on to let other teams' testers in, or to run the UI tests (they use dev mode and
`/system`, and stop with a message if it's off). Someone signed in with dev mode when it goes off
is sent back to the sign-in page on their next action.

How it works (`test_mode.py`): Caddy's `forward_auth` asks `GET /webapp/v1/test-mode/gate` before
passing on each `/system` request, so the switch takes effect at once with no restart. The
dashboard changes it with `PUT /dashboard/test-mode`, and the web app logs who did.

## Resetting the database

**Reset database**, at the top right of `/dashboard`, wipes the real data: every incident,
ticket, team, user account and dependency, and the audit log. Only the default users come back,
and the ingestion worker is told to forget every dependency. It asks for confirmation on the page
first (Escape or **Cancel** backs out), and the request itself must carry `{"Confirm": "RESET"}`.

The Core API's reset leaves no teams. **Also recreate the sample teams**, ticked by default,
then has the web app create the UI tests' teams with their usual members: LEGAL (carol, dana),
CYBER1 (alice, dana) and CYBER2 (bob), plus the hidden `core-gateway` in each (`SAMPLE_TEAMS` in
`dashboard.py`, the same as `TEAM_FIXTURE` in `ui_tests/ui_base.py`). In the API it's
`"Sample_Teams": true`; left out, no teams are created. If one fails partway, the error says the
data was still reset and lists the steps that worked (`Completed_Steps`).

The web app calls the Core API's `/reset` inside Docker, not through `/system`, so it works with
[test mode](#test-mode) off too. It logs who reset the data.

## Sign-in

The sign-in page has two modes, chosen with the **Sign-in mode** list. The browser remembers
the choice.

- **Log in (default):** a proof-of-concept password login (spec gap G-6).
    - **Log in** with a username and password. It calls the Core API's `/users AUTH`, so any
      user in the Core API with a password can log in. The default users have no password, so
      they can only be used in dev mode.
    - **Create an account** with a username, password and confirmation. It calls `/users NEW`
      and then `AUTH`. There are no password rules.
    - **Requests** carry the name as `X-User` plus the header `X-Sign-In: password`. The web app
      then asks the Core API whether that user is still authenticated. If not, it answers 401
      "You have been logged out. Log in again." and the page goes back to the login screen. This
      happens on the next action or refresh, not on its own. Each request also restarts the
      Core API's countdown (`AUTH_TIMEOUT_MINUTES`, default 30).
    - **Log out** (in the header) calls `/users LOGOUT`.
- **Dev mode:** the old placeholder. You pick any Core API user, with no password, and everyone
  counts as logged in. The `settings.json` users come first, then everyone else (such as
  accounts made on the login page). Service accounts (`core-gateway`, `ingestion-worker`,
  `notification-service`) are hidden.
  It's offered only while [test mode](#test-mode) is on, including on the deployed site.

## Settings

The settings are in `config/settings.json`, and environment variables override them:

| Setting | Env var | Default |
|---|---|---|
| `host` / `port` | `SECHECK_HOST` / `SECHECK_PORT` | `127.0.0.1` / `8000` (the container sets `0.0.0.0`) |
| `core_api_url` | `CORE_API_URL` | `http://127.0.0.1:3001` (Compose sets `http://api:3001`) |
| `core_timeout_seconds` | `CORE_TIMEOUT_SECONDS` | `10` |
| `users` | `SECHECK_USERS` (JSON list) | Listed first in the dev-mode picker, and accepted while the Core API is down. Other Core API users are listed after them |
| `teams` | `SECHECK_TEAMS` | No longer used; teams come from the Core API |
| `decision_teams` | `SECHECK_DECISION_TEAMS` | `[]`, meaning anyone may decide |
| `auth_mode` | `SECHECK_AUTH_MODE` | `dev` |
| `log_requests` | `SECHECK_LOG_REQUESTS` | `true`, which writes one line per request to stderr |
| | `INBOUND_TOKEN` | The Core API's token for `/coverage`; empty turns `/coverage` off. Compose sets `WEBAPP_INBOUND_TOKEN` |
| | `CODE_COVERAGE` | on; `off` stops counting lines |

## Spec gaps

`G-1` … `G-10` in the code refer to the pod's list of ambiguities between the Web App and Core
specs. Each one is handled in `core_client.py`, so handlers see only Web App field names.

| Gap | What the code does |
|---|---|
| G-1 | The Incident_ID format is unclear. It accepts what the Core API does (any 1-64 characters, `_` included) and generates 12-digit numbers |
| G-2 | The spec spells it `/dependencies` and `/dependancies`; it uses `/dependencies` |
| G-3 | Core says `Dependency`, the Web App says `Dependency_Name`; it maps between them |
| G-4 | Core ticket `EDIT` can't say which ticket; it sends `Ticket_number` |
| G-5 | Core has no list operations; it uses `Method: "LIST"`, which our Core API supports |
| G-6 | Authentication is undecided; it uses development sign-in |
| G-7 | Core can only `GET` the latest ticket version; it asks for strong IDs, and our Core API answers them |
| G-8 | The filing deadline is a Core extension (`Filing_Deadline`, `YYYY-MM-DD`); it passes it through |
| G-9 | `Ticket_ID_List` may come as one comma-joined string; it splits it |
| G-10 | Core wants `Description` even on `GET`; it sends one |

## Changing the contract

The source spec and the generator live outside this repo, in the pod's `spec_docs/` and
`Web Dev/` folders:

1. Edit the spec there.
2. Run `python tools/sync_contracts.py` in `Web Dev/`. It regenerates `contracts/webapp_api.*`.
3. Run the web app tests in `Web Dev/` (`python -m unittest`).

A new operation needs an `@operation("<operationId>")` handler. A renamed Core field needs a
change in `core_client.py`.
