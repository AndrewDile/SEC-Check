"""A small Docker Engine API client over the Unix socket."""

from __future__ import annotations

import http.client
import json
import socket


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


class DockerError(Exception):
    pass


class Docker:
    def __init__(self, socket_path: str, timeout: float = 30.0):
        self.socket_path = socket_path
        self.timeout = timeout

    def _request(self, method: str, path: str, body=None, timeout=None):
        conn = _UnixConnection(self.socket_path, timeout or self.timeout)
        payload = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if payload else {}
        try:
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
        except OSError as e:
            raise DockerError("%s %s: %s" % (method, path, e)) from e
        finally:
            conn.close()
        if resp.status >= 400:
            raise DockerError("%s %s: %d %s" % (method, path, resp.status, data[:200]))
        return data

    def _json(self, method: str, path: str, body=None, timeout=None):
        data = self._request(method, path, body, timeout)
        return json.loads(data) if data else None

    def containers(self) -> list:
        return self._json("GET", "/containers/json")

    def inspect(self, container_id: str) -> dict:
        return self._json("GET", "/containers/%s/json" % container_id)

    def stats(self, container_id: str) -> dict:
        return self._json("GET", "/containers/%s/stats?stream=false&one-shot=true" % container_id)

    def stop(self, container_id: str, seconds: int = 30) -> None:
        # Longer HTTP timeout than Docker's own grace period, which the call waits for
        self._request(
            "POST", "/containers/%s/stop?t=%d" % (container_id, seconds), timeout=seconds + 30
        )

    def exec_output(self, container_id: str, cmd: list, sink, timeout: float = 600.0) -> int:
        """Run `cmd` in a container and write its stdout to `sink` (a file object). Returns the exit code.

        No TTY, because one would turn every \\n in a dump into \\r\\n. Without it the output
        comes in frames: an 8-byte header (stream, 3 zero bytes, big-endian length), then the data.
        """
        created = self._json(
            "POST",
            "/containers/%s/exec" % container_id,
            {"Cmd": cmd, "AttachStdout": True, "AttachStderr": False, "Tty": False},
        )
        exec_id = created["Id"]
        conn = _UnixConnection(self.socket_path, timeout)
        try:
            conn.request(
                "POST",
                "/exec/%s/start" % exec_id,
                body=json.dumps({"Detach": False, "Tty": False}),
                headers={"Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            if resp.status >= 400:
                raise DockerError("exec start: %d" % resp.status)
            copy_frames(resp, sink)
        except OSError as e:
            raise DockerError("exec: %s" % e) from e
        finally:
            conn.close()
        return self._json("GET", "/exec/%s/json" % exec_id).get("ExitCode", -1)


def copy_frames(src, sink) -> None:
    """Copy the stdout frames of a Docker attach stream (see `exec_output`) to `sink`."""
    while True:
        header = src.read(8)
        if len(header) < 8:
            return
        size = int.from_bytes(header[4:8], "big")
        data = src.read(size)
        if header[0] == 1:
            sink.write(data)
