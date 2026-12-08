"""The data the benchmark seeds and the requests it measures.

Everything goes through the Core API, with fixed names and counts, so both sides do the same work.
"""

import statistics
import sys
import uuid
from typing import Any, Callable, Dict, List, NamedTuple

TIMESTAMP = "2026-01-01T00:00:00Z"
TEAMS = ["team-%d" % n for n in range(5)]
USERS = ["user-%d" % n for n in range(20)]
DEPENDENCIES = ["dependency-%d" % n for n in range(20)]
INCIDENTS = 200
TICKETS = 250
MATERIAL = "bench-material"
MATERIAL_TICKETS = 10
SAMPLES = 5  # requests per operation; counts are averaged over them
# Timing: base and head take turns in short blocks, so anything slowing the machine hits both
BLOCK = 5
BLOCKS = 4  # per side in a round, so 20 timed requests
ROUNDS = 9
CONTROL = "health"  # touches no database; if it differs between the sides, the machine is to blame


class SeedError(Exception):
    pass


class Operation(NamedTuple):
    name: str
    path: str
    body: Callable[[int], Dict[str, Any]]  # from the sample number, up to BLOCK * BLOCKS


def incident(n: int) -> str:
    return "bench-%d" % n


def ticket_of(n: int) -> str:
    """The incident the nth ordinary ticket is on; each has one, so it's ticket 1 there."""
    return incident(n % INCIDENTS)


def _incident(method: str, incident_id: str, **fields: Any) -> Dict[str, Any]:
    return {"Method": method, "Incident_ID": incident_id, "Timestamp": TIMESTAMP, **fields}


def _ticket(method: str, incident_id: str, number: int, **fields: Any) -> Dict[str, Any]:
    ref = "%s_%d" % (incident_id, number)
    return _incident(method, incident_id, Ticket_number=ref, **fields)


def _notifier(method: str, n: int) -> Dict[str, Any]:
    return {"Method": method, "Team_Names": [TEAMS[0]], "Ticket_Number": ticket_of(n) + "_1"}


OPERATIONS: List[Operation] = [
    # Reads first: writes would change how much data they see
    Operation("incidents LIST", "/incidents", lambda i: {"Method": "LIST"}),
    Operation("incidents GET", "/incidents", lambda i: _incident("GET", incident(i))),
    Operation("incidents FORM_8K", "/incidents", lambda i: _incident("FORM_8K", MATERIAL)),
    Operation("tickets LIST", "/tickets", lambda i: {"Method": "LIST"}),
    Operation("tickets GET", "/tickets", lambda i: _ticket("GET", ticket_of(i), 1)),
    Operation("logs", "/logs", lambda i: _incident("GET", MATERIAL)),
    Operation("teams LIST", "/teams", lambda i: {"Method": "LIST"}),
    Operation(
        "teams GET", "/teams", lambda i: {"Method": "GET", "Team_Name": TEAMS[i % len(TEAMS)]}
    ),
    Operation("users LIST", "/users", lambda i: {"Method": "LIST"}),
    Operation("users GET", "/users", lambda i: {"Method": "GET", "Username": USERS[i]}),
    Operation("dependencies LIST", "/dependencies", lambda i: {"method": "LIST"}),
    Operation(
        "dependencies MATCH",
        "/dependencies",
        lambda i: {"method": "MATCH", "dp_name": DEPENDENCIES[i]},
    ),
    Operation(
        "incidents NEW",
        "/incidents",
        lambda i: _incident("NEW", "new-%d" % i, Description="added"),
    ),
    Operation(
        "incidents EDIT",
        "/incidents",
        lambda i: _incident("EDIT", incident(i), Description="edited", Severity="LOW"),
    ),
    Operation(
        "tickets NEW",
        "/tickets",
        lambda i: _incident("NEW", incident(i), Description="added", Team_list=[TEAMS[0]]),
    ),
    Operation(
        "tickets EDIT",
        "/tickets",
        lambda i: _ticket("EDIT", ticket_of(i), 1, Description="edited"),
    ),
    Operation("notifier NOTIFY", "/notifier", lambda i: _notifier("NOTIFY", i)),
    # A different unclaimed ticket each time, so every sample does the full claim
    Operation("notifier CLAIM", "/notifier", lambda i: _notifier("CLAIM", 100 + i)),
    Operation(
        "users NEW",
        "/users",
        lambda i: {"Method": "NEW", "Username": "new-%d" % i, "Auth_Hash": "bench"},
    ),
    Operation(
        "users EDIT",
        "/users",
        lambda i: {"Method": "EDIT", "Username": USERS[i], "Display_Name": "edited"},
    ),
    Operation(
        "dependencies NEW",
        "/dependencies",
        lambda i: {"method": "NEW", "dp_name": "new-%d" % i},
    ),
]


def start_session(stack) -> Dict[str, str]:
    """A fresh scope of the database, and the headers that put a request in it."""
    session = "bench-" + uuid.uuid4().hex
    status, text = stack.request("POST", "/test/setup", {"session_id": session})
    if status != 201:
        raise SeedError("/test/setup answered %d: %s" % (status, text[:300]))
    return {"x-session-id": session, "x-user": "alice"}


def seed(stack, headers: Dict[str, str]) -> None:
    def post(path: str, body: Dict[str, Any]) -> None:
        status, text = stack.request("POST", path, body, headers)
        if status >= 300:
            raise SeedError("seeding %s %r answered %d: %s" % (path, body, status, text[:300]))

    for n, team in enumerate(TEAMS):
        post("/teams", {"Method": "NEW", "Team_Name": team})
        contact = {"Contact_Channel": "email", "Contact": "team-%d@example.com" % n}
        post("/teams", {"Method": "ADD_CONTACT", "Team_Name": team, **contact})
    for n, user in enumerate(USERS):
        post("/users", {"Method": "NEW", "Username": user, "Auth_Hash": "bench"})
        post("/teams", {"Method": "ADD_USER", "Team_Name": TEAMS[n % 5], "Username": user})
    for name in DEPENDENCIES:
        post("/dependencies", {"method": "NEW", "dp_name": name})
    for n in range(INCIDENTS - 1):
        post("/incidents", _incident("NEW", incident(n), Description="seeded"))
    post("/incidents", _incident("NEW", MATERIAL, Description="seeded", Materiality="MATERIAL"))
    for n in range(MATERIAL_TICKETS):
        teams = [TEAMS[n % 5]]
        post("/tickets", _incident("NEW", MATERIAL, Description="seeded", Team_list=teams))
        post("/tickets", _ticket("EDIT", MATERIAL, n + 1, Description="seeded again"))
    # One ticket on each of the first 199 incidents, then second tickets up to the total
    for n in range(TICKETS - MATERIAL_TICKETS):
        target = incident(n % (INCIDENTS - 1))
        post("/tickets", _incident("NEW", target, Description="seeded", Team_list=[TEAMS[n % 5]]))
    for n in range(0, 40, 2):
        post("/notifier", _notifier("NOTIFY", n))
        post("/notifier", _notifier("CLAIM", n))


def measure(stack, headers: Dict[str, str]) -> Dict[str, Dict[str, Any]]:
    """Statements and rows examined per request, for each operation."""
    results = {}
    stack.take_counters()  # drop what seeding did
    for operation in OPERATIONS:
        failure = None
        for i in range(SAMPLES):
            status, text = stack.request("POST", operation.path, operation.body(i), headers)
            if status >= 300:
                failure = failure or "%d: %s" % (status, text[:200])
        statements, rows = stack.take_counters()
        results[operation.name] = (
            {"ok": False, "error": failure}
            if failure
            else {"ok": True, "statements": statements / SAMPLES, "rows": rows / SAMPLES}
        )
    return results


def end_session(stack, headers: Dict[str, str]) -> None:
    stack.request("GET", "/test/report?session_id=" + headers["x-session-id"])


def _time_operation(stacks, headers, operation, order) -> Dict[str, Dict[str, Any]]:
    """One round of one operation: its median milliseconds on each side."""
    samples: Dict[str, List[float]] = {stack.side: [] for stack in stacks}
    errors: Dict[str, str] = {}
    sent = {stack.side: 0 for stack in stacks}
    for block in range(BLOCKS):
        # base head, head base, base head, ...: neither side always goes first
        for stack in order if block % 2 == 0 else order[::-1]:
            stack.connect()
            for _ in range(BLOCK):
                i = sent[stack.side]
                sent[stack.side] += 1
                if operation is None:
                    status, text, ms = stack.timed("GET", "/health", None, {})
                else:
                    status, text, ms = stack.timed(
                        "POST", operation.path, operation.body(i), headers[stack.side]
                    )
                if status >= 300:
                    errors.setdefault(stack.side, "%d: %s" % (status, text[:200]))
                samples[stack.side].append(ms)
    return {
        side: {"error": errors[side]} if side in errors else {"ms": statistics.median(times)}
        for side, times in samples.items()
    }


def time_operations(
    stacks, names: List[str], rounds: int = ROUNDS, warmup: int = 1
) -> Dict[str, Dict[str, Any]]:
    """For each named operation and the control, each side's median in every round.

    Each round starts from freshly seeded data, because many reads add audit entries.
    """
    operations = [None] + [op for op in OPERATIONS if op.name in names]
    results: Dict[str, Dict[str, Any]] = {
        (op.name if op else CONTROL): {stack.side: [] for stack in stacks} for op in operations
    }
    for n in range(warmup + rounds):
        order = stacks if n % 2 == 0 else stacks[::-1]
        headers = {}
        for stack in order:
            headers[stack.side] = start_session(stack)
            seed(stack, headers[stack.side])
            stack.analyze()
        for operation in operations:
            result = results[operation.name if operation else CONTROL]
            for side, outcome in _time_operation(stacks, headers, operation, order).items():
                if "error" in outcome:
                    result.setdefault("errors", {})[side] = outcome["error"]
                elif n >= warmup:
                    result[side].append(outcome["ms"])
        for stack in order:
            end_session(stack, headers[stack.side])
        print("timed round %d of %d" % (n + 1, warmup + rounds), file=sys.stderr)
    return results
