# Web App browser tests

Automated tests that use the Web App the way a person does: they open it in a
real browser (Playwright), pick a user, fill in forms and click buttons, then
check both what the page shows and what the Core API stored.

They run against the Docker stack and **wipe its database before every test**
(through the Core API's `/reset`). A reset leaves no teams, so each test then
creates LEGAL, CYBER1 and CYBER2 and their members (`TEAM_FIXTURE` in `ui_base.py`).

## Set up once

```powershell
pip install -r ui_tests/requirements.txt
python -m playwright install chromium
```

Only the tests need this; the Web App and its container stay dependency-free.

## Run

Test mode must be on (it is after every restart; see the switch at `/dashboard/`), because the
tests use dev mode and `/system`. They stop with a message if it's off.

```powershell
docker compose up -d --build                       # from the repo root
python -m unittest discover -s ui_tests -v         # all tests, headless
python -m unittest discover -s ui_tests -p "test_tickets.py" -v   # one file
```

To watch the browser while the tests run (PowerShell):

```powershell
$env:HEADED = "1"; $env:SLOWMO = "300"
python -m unittest discover -s ui_tests -v
Remove-Item Env:HEADED, Env:SLOWMO
```

When a test fails, a screenshot and a Playwright trace are saved in
`ui_tests/artifacts/` (ignored by git). Open a trace to see every step, the
page at that moment and the network calls:

```powershell
python -m playwright show-trace ui_tests/artifacts/<test name>.zip
```

## Code coverage

After the results, a run prints the web app's code coverage, e.g.

```
Web app code coverage: 340/1188 lines (28.6%) of the code inside its functions.
```

It counts the lines inside the web app's functions that ran while the tests did. The web app
measures them itself (`web_app/secheck_web/line_coverage.py`). `webapp_coverage.py` opens a Core
API test session when the first test starts, which no request joins, the same way `test.sh` does
for CI's total, and reads its `/test/report` when the run ends. That means:

- **It needs `WEBAPP_INBOUND_TOKEN` in `.env`.** Copy it from `.env.example` and rebuild
  (`docker compose up -d --build api web_app`). Without it the line says "not measured (HTTP 401
  …)" with that fix.
- **Everything the web app answers in that time counts,** including you clicking around in a
  browser during the run.
- **Running one file gives that file's coverage.** Run the whole suite for the full figure.
- **`UI_COVERAGE=off`** turns it off.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `WEB_URL` | `http://localhost` | Web App (through Caddy) |
| `CORE_URL` | `http://localhost/system` | Core API (used to reset the database and check results) |
| `HEADED` | off | `1` shows the browser window |
| `SLOWMO` | `0` | Milliseconds to pause between browser actions |
| `BROWSER` | `chromium` | `firefox` or `webkit` also work (install them with `playwright install`) |
| `UI_TIMEOUT_MS` | `10000` | How long to wait for an element |
| `LOGS_USER`, `LOGS_PASSWORD` | unset | The `/logs` login (the plain password, not the hash). Through Caddy, `test_dashboard.py` needs them to open `/dashboard`, and skips its dashboard tests without them |
| `UI_COVERAGE` | on | `off` stops printing the web app's code coverage after the run (see [Code coverage](#code-coverage)) |
| `UI_ALLOW_REMOTE` | off | The tests refuse non-localhost URLs, because they wipe the database. `1` allows them. |

## What's covered

| File | Workflows |
|---|---|
| `test_login.py` | Proof-of-concept login: creating an account, mismatched passwords, logging in and staying logged in after a reload, logging out, wrong passwords and default users refused, being sent back to login after a logout elsewhere (on the next action and on refresh), dev mode, accessibility, the `/login`, `/register`, `/logout` routes, and that a kept-alive connection doesn't carry one request's user over to the next |
| `test_webapp_api.py` | The Web App API without a browser, for what the UI never sends: the routes it doesn't call (one ticket, the plain log, a discovery time, filtering and paging incidents), permission and rule rejections, the contract's input checks and their messages, and request handling (redirects, 404/405, bad JSON, signing in by header or cookie, a removed user in login mode, the sign-in routes' required fields, the dashboard's routes) |
| `test_webapp_coverage.py` | The coverage line printed after a run (needs no running stack) |
| `test_dashboard.py` | Latency timing and the dashboard: the `Server-Timing` header, recording and summarizing timing records, rejecting impossible ones, the dashboard closed without the login, a real click showing up on the dashboard, Refresh, and accessibility. Test mode: only the dashboard can switch it; off closes dev mode, `/dev/users` and (through Caddy) `/system`, but password login still works; a dev-mode user is sent back to sign in; on reopens everything. These tests always switch it back on. Reset database: needs the login and a confirmation, wipes the data even with test mode off, recreates the sample teams when asked (ticked by default on the page), and the page's confirm, Cancel and Escape |
| `test_signin_and_navigation.py` | Sign-in prompt, choosing a user, hidden service account, sign-in remembered, navigation, Core API status |
| `test_incidents.py` | Reporting an incident (all fields, chosen ID, required description, cancel), long descriptions with "Show more", the incident list, opening by ID, unknown ID, editing details, unregistered dependency |
| `test_tickets.py` | Logging a ticket, required details, updating (new version), full log of every version, notifying teams, claiming, audit entries |
| `test_decisions.py` | Material and immaterial decisions, required rationale, the 8-K view |
| `test_queue_and_dependencies.py` | Team queue for another user, claiming from the queue, adding, checking and removing dependencies (with confirmation), duplicates, linking an incident to a dependency |
| `test_teams.py` | The Teams page (list, create, duplicates, add and remove members, confirmation, team in use), new teams on tickets, claims, queues and decisions, and the team routes' error rules |
| `test_accessibility.py` | The accessibility checklist (WCAG 2.x): text contrast, visible focus on every element, form-field borders, labels, alt text, one heading and a title per page, focus moving to new content, incidents opened by a real link, announcements, reporting an incident with the keyboard only, and a full axe-core scan |

## Accessibility checks

`test_accessibility.py` follows the project's accessibility checklist
(`Website Accessibility Checklist.pdf`). The contrast, focus, label, heading and
keyboard checks run in the browser with no extra installs.

The axe scan does what the checklist's Axe DevTools step does. It downloads
axe-core from cdnjs when it runs; without internet it's skipped. To use a local
copy, set `AXE_URL` to its location, e.g. `file:///C:/tools/axe.min.js`.

Two checklist items still need a person:

* **Colour alone (item 1):** view the pages in grayscale (Chrome DevTools →
  Rendering → "Emulate vision deficiencies" → Achromatopsia) and check
  everything still makes sense.
* **Screen reader (item 12):** with NVDA (free, Windows), report an incident,
  log and claim a ticket, and record a decision without looking at the screen.

## Writing more tests

* Subclass `UITestCase` from `ui_base.py`. Each test switches the sign-in page to dev mode
  and starts signed in as `alice` (CYBER1) on an empty database with the `TEAM_FIXTURE` teams; set `user = "bob"` on the class, or
  call `self.sign_in("bob")` mid-test. Users come from
  `web_app/config/settings.json`.
* Find elements with `self.tid("<data-testid>")`. The attributes are in
  `web_app/secheck_web/static/index.html` and `app.js`; add one when a test
  needs a new element, and keep them when changing the markup.
* Helpers: `report_incident(...)`, `log_ticket(...)`, `ticket_item(number)`,
  `expect_notice(text, kind="ok"|"error")`, and `self.core` for Core API reads
  (`incident`, `ticket`, `log`, `incidents`, `dependency_exists`).
* `python -m playwright codegen http://localhost/app/` opens a browser and
  writes code as you click, which is a quick way to draft a new test.
