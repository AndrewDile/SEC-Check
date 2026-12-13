"""Settings, all from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Settings:
    host: str = "0.0.0.0"
    port: int = 8200
    threshold_percent: float = 95.0  # host memory or disk at or above this starts the shutdown
    interval_seconds: float = 30.0
    sustained_samples: int = 3  # consecutive samples over the threshold, so a spike doesn't stop it
    host_proc: str = "/host/proc"  # the host's /proc, mounted read-only
    disk_path: str = "/host/docker"  # the host's /var/lib/docker, mounted read-only
    docker_socket: str = "/var/run/docker.sock"
    dump_dir: str = "/data"
    dump_min_free_mb: int = 300  # skip the database dump when less than this is free
    dry_run: bool = False  # log what it would stop, stop nothing
    # Containers that keep running: Caddy serves the "stopped" page, the tunnel feeds Caddy
    keep_services: tuple = ("caddy", "tunnel", "monitor")
    database_service: str = "db"  # stopped last

    @classmethod
    def from_env(cls, env=None) -> Settings:
        env = os.environ if env is None else env
        d = cls()
        return cls(
            host=env.get("MONITOR_HOST", d.host),
            port=int(env.get("MONITOR_PORT", d.port)),
            threshold_percent=float(env.get("MONITOR_THRESHOLD_PERCENT", d.threshold_percent)),
            interval_seconds=float(env.get("MONITOR_INTERVAL_SECONDS", d.interval_seconds)),
            sustained_samples=int(env.get("MONITOR_SUSTAINED_SAMPLES", d.sustained_samples)),
            host_proc=env.get("MONITOR_HOST_PROC", d.host_proc),
            disk_path=env.get("MONITOR_DISK_PATH", d.disk_path),
            docker_socket=env.get("MONITOR_DOCKER_SOCKET", d.docker_socket),
            dump_dir=env.get("MONITOR_DUMP_DIR", d.dump_dir),
            dump_min_free_mb=int(env.get("MONITOR_DUMP_MIN_FREE_MB", d.dump_min_free_mb)),
            dry_run=env.get("MONITOR_DRY_RUN", "").lower() in ("1", "true", "yes"),
        )
