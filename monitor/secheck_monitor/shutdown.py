"""The emergency stop: dump the database if there's room, then stop the stack, the database last."""

from __future__ import annotations

import gzip
import logging
import os
import time

from .docker import Docker, DockerError

log = logging.getLogger("monitor")


def own_project(docker: Docker, hostname: str) -> str | None:
    """The compose project this container belongs to, so the monitor only touches its own stack."""
    for c in docker.containers():
        if c["Id"].startswith(hostname):
            return (c.get("Labels") or {}).get("com.docker.compose.project")
    return None


def plan(containers: list, project: str, keep: tuple, database: str) -> list:
    """Containers to stop, in order: everything but `keep` and the database, then the database.

    Each is (service, container id). Containers of other projects are never in the plan.
    """
    others, db = [], []
    for c in containers:
        labels = c.get("Labels") or {}
        if labels.get("com.docker.compose.project") != project:
            continue
        service = labels.get("com.docker.compose.service", "")
        if service in keep:
            continue
        (db if service == database else others).append((service, c["Id"]))
    return sorted(others) + db


def dump_database(docker: Docker, containers: list, project: str, settings, now=time.time) -> dict:
    """mysqldump into the dump volume, if the disk has the room. Returns what happened."""
    db = next(
        (
            c
            for c in containers
            if (c.get("Labels") or {}).get("com.docker.compose.project") == project
            and (c.get("Labels") or {}).get("com.docker.compose.service")
            == settings.database_service
        ),
        None,
    )
    if db is None:
        return {"status": "skipped", "reason": "no database container is running"}
    st = os.statvfs(settings.dump_dir)
    free_mb = st.f_bavail * st.f_frsize // (1024 * 1024)
    if free_mb < settings.dump_min_free_mb:
        return {
            "status": "skipped",
            "reason": "only %d MB free where the dump goes (needs %d)"
            % (free_mb, settings.dump_min_free_mb),
        }
    path = os.path.join(
        settings.dump_dir, time.strftime("seccheck-%Y%m%dT%H%M%SZ.sql.gz", time.gmtime(now()))
    )
    cmd = [
        "sh",
        "-c",
        'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --databases seccheck',
    ]
    try:
        with gzip.open(path, "wb") as sink:
            code = docker.exec_output(db["Id"], cmd, sink)
    except (DockerError, OSError) as e:
        _remove(path)
        return {"status": "failed", "reason": str(e)}
    if code != 0:
        _remove(path)
        return {"status": "failed", "reason": "mysqldump exited with %s" % code}
    return {"status": "done", "file": path}


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def run(docker: Docker, settings, project: str, reasons: list) -> dict:
    """Dump (if there's room), then stop. A failure to stop one container doesn't stop the rest."""
    log.error("SHUTDOWN: %s", "; ".join(reasons))
    containers = docker.containers()
    to_stop = plan(containers, project, settings.keep_services, settings.database_service)
    result = {"reasons": reasons, "dry_run": settings.dry_run, "stopped": [], "errors": []}
    if settings.dry_run:
        result["dump"] = {"status": "skipped", "reason": "dry run"}
        result["would_stop"] = [s for s, _ in to_stop]
        log.error("dry run: would stop %s", result["would_stop"])
        return result
    result["dump"] = dump_database(docker, containers, project, settings)
    log.error("database dump: %s", result["dump"])
    for service, cid in to_stop:
        try:
            docker.stop(cid)
            result["stopped"].append(service)
            log.error("stopped %s", service)
        except DockerError as e:
            result["errors"].append("%s: %s" % (service, e))
            log.error("could not stop %s: %s", service, e)
    return result
