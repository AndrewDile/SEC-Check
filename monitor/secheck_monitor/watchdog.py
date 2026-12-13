"""Samples memory and disk every interval and starts the shutdown once, when a limit is reached."""

from __future__ import annotations

import logging
import threading
import time

from . import metrics, shutdown
from .docker import DockerError

log = logging.getLogger("monitor")


def breaches(sample: dict, threshold: float) -> list:
    """What's at or over the threshold, as messages."""
    out = []
    for name in ("memory", "disk"):
        if sample[name]["percent"] >= threshold:
            out.append(
                "host %s at %.1f%% (limit %.0f%%)" % (name, sample[name]["percent"], threshold)
            )
    return out


class Watchdog:
    def __init__(self, settings, docker, project: str | None, read_memory=None, read_disk=None):
        self.settings = settings
        self.docker = docker
        self.project = project
        self._read_memory = read_memory or (lambda: metrics.read_memory(settings.host_proc))
        self._read_disk = read_disk or (lambda: metrics.disk_usage(settings.disk_path))
        self.lock = threading.Lock()
        self.streak = 0
        self.state = "ok"  # "ok", "shutdown"; back to "ok" once usage is under the limit again
        self.last_sample: dict | None = None
        self.last_shutdown: dict | None = None

    def sample(self) -> dict:
        s = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "memory": self._read_memory(),
            "disk": self._read_disk(),
            "containers": self._containers(),
        }
        return s

    def _containers(self) -> list:
        out = []
        try:
            for c in self.docker.containers():
                labels = c.get("Labels") or {}
                if labels.get("com.docker.compose.project") != self.project:
                    continue
                entry = {
                    "service": labels.get("com.docker.compose.service"),
                    "state": c.get("State"),
                }
                try:
                    entry["memory"] = metrics.container_memory(self.docker.stats(c["Id"]))
                except DockerError:
                    entry["memory"] = None
                out.append(entry)
        except DockerError as e:
            log.warning("could not list containers: %s", e)
        return sorted(out, key=lambda e: e["service"] or "")

    def tick(self) -> None:
        """One sample and decision."""
        try:
            sample = self.sample()
        except OSError as e:
            log.error("could not read host usage: %s", e)
            return
        over = breaches(sample, self.settings.threshold_percent)
        with self.lock:
            self.last_sample = sample
            log.info(
                "memory %.1f%% disk %.1f%%%s",
                sample["memory"]["percent"],
                sample["disk"]["percent"],
                " OVER: " + "; ".join(over) if over else "",
            )
            if not over:
                self.streak = 0
                self.state = "ok"  # re-armed: an operator started the stack again, or usage fell
                return
            self.streak += 1
            if self.state == "shutdown" or self.streak < self.settings.sustained_samples:
                return
            self.state = "shutdown"
        # Outside the lock, so /status still answers while containers are stopping
        result = shutdown.run(self.docker, self.settings, self.project, over)
        with self.lock:
            self.last_shutdown = result

    def status(self) -> dict:
        with self.lock:
            return {
                "state": self.state,
                "threshold_percent": self.settings.threshold_percent,
                "dry_run": self.settings.dry_run,
                "over_limit_samples": self.streak,
                "samples_needed": self.settings.sustained_samples,
                "latest": self.last_sample,
                "last_shutdown": self.last_shutdown,
            }

    def loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.tick()
            except Exception:  # a bad sample must not end the watchdog
                log.exception("sample failed")
            stop.wait(self.settings.interval_seconds)
