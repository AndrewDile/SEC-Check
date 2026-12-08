"""One throwaway compose stack (db and api) built from a copy of the repo."""

import http.client
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

OVERRIDE = Path(__file__).resolve().parent / "docker-compose.bench.yml"

# One row per statement. MySQL's summary tables are cheaper but not updated atomically, so they lose
# counts when queries run concurrently. test_sessions is left out: the API's expiry timer queries it
# whenever it likes.
COUNTERS = """
SELECT COUNT(*), COALESCE(SUM(ROWS_EXAMINED), 0)
  FROM performance_schema.events_statements_history_long
 WHERE CURRENT_SCHEMA = 'seccheck' AND SQL_TEXT NOT LIKE '%test_sessions%';
TRUNCATE TABLE performance_schema.events_statements_history_long;
"""


class StackError(Exception):
    pass


def compose_env(tree: Path, **extra: str) -> Dict[str, str]:
    """The environment for compose: .env.example decides every setting it names.

    A variable already set in the shell would win over --env-file, so those are removed.
    """
    names = set()
    for line in (tree / ".env.example").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            names.add(line.split("=", 1)[0].strip())
    env = {k: v for k, v in os.environ.items() if k not in names and not k.startswith("COMPOSE_")}
    env.update(extra)
    return env


class Stack:
    def __init__(self, side: str, tree: Path, api_port: int, db_port: int):
        self.side = side
        self.project = "sec-check-bench-" + side
        self.api_port = api_port
        self.url = "http://127.0.0.1:%d" % api_port
        self.connection: Optional[http.client.HTTPConnection] = None
        self.env = compose_env(tree, BENCH_API_PORT=str(api_port), DB_HOST_PORT=str(db_port))
        self.command = [
            "docker",
            "compose",
            "-p",
            self.project,
            "--project-directory",
            str(tree),
            "--env-file",
            str(tree / ".env.example"),  # never .env
            "-f",
            str(tree / "docker-compose.yml"),
            "-f",
            str(OVERRIDE),
        ]

    def compose(self, *args: str, stdin: Optional[str] = None) -> str:
        done = subprocess.run(
            self.command + list(args), env=self.env, input=stdin, capture_output=True, text=True
        )
        if done.returncode:
            raise StackError(
                "%s: docker compose %s failed:\n%s"
                % (self.side, " ".join(args[:2]), done.stderr[-4000:])
            )
        return done.stdout

    def exists(self) -> bool:
        return bool(self.compose("ps", "-aq").strip())

    def up(self) -> None:
        self.compose("up", "-d", "--build", "--wait", "db", "api")
        for _ in range(60):
            try:
                if self.request("GET", "/health")[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(1)
        logs = self.compose("logs", "--no-color", "--tail", "40", "api")
        raise StackError("%s: the Core API never answered /health:\n%s" % (self.side, logs))

    def down(self) -> None:
        self.compose("down", "-v", "--remove-orphans")

    def request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, str]:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.url + path,
            data=data,
            method=method,
            headers={"content-type": "application/json", **(headers or {})},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def connect(self) -> None:
        """A fresh keep-alive connection for timed requests, so connecting isn't timed.

        Call it before each short run of them: the API closes a connection left idle.
        """
        if self.connection:
            self.connection.close()
        self.connection = http.client.HTTPConnection("127.0.0.1", self.api_port, timeout=30)
        self.connection.connect()

    def timed(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]],
        headers: Dict[str, str],
    ) -> Tuple[int, str, float]:
        """Status, body and milliseconds, over the connection from connect()."""
        data = None if body is None else json.dumps(body).encode()
        started = time.perf_counter()
        self.connection.request(method, path, data, {"content-type": "application/json", **headers})
        response = self.connection.getresponse()
        text = response.read().decode()
        return response.status, text, (time.perf_counter() - started) * 1000

    def sql(self, statements: str) -> str:
        """Run SQL as MySQL's root, inside the db container."""
        client = 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -uroot -N -B'
        return self.compose("exec", "-T", "db", "sh", "-c", client, stdin=statements)

    def analyze(self) -> None:
        tables = self.sql("SHOW TABLES FROM seccheck;").split()
        self.sql("ANALYZE TABLE %s;" % ", ".join("seccheck." + t for t in tables))

    def take_counters(self) -> Tuple[int, int]:
        """Statements run and rows examined since the last call."""
        statements, rows = self.sql(COUNTERS).split()
        return int(statements), int(rows)
