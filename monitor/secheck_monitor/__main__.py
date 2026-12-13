"""python -m secheck_monitor"""

from __future__ import annotations

import logging
import os
import sys
import threading
from http.server import ThreadingHTTPServer

from .config import Settings
from .docker import Docker, DockerError
from .server import make_handler
from .shutdown import own_project
from .watchdog import Watchdog


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings.from_env()
    docker = Docker(settings.docker_socket)
    try:
        project = own_project(docker, os.environ.get("HOSTNAME", ""))
    except DockerError as e:
        logging.error("can't reach Docker: %s", e)
        return 1
    if project is None:
        # Never guess: with no project it would have nothing safe to stop
        logging.error("this container isn't part of a compose project; refusing to start")
        return 1
    watchdog = Watchdog(settings, docker, project)
    stop = threading.Event()
    threading.Thread(target=watchdog.loop, args=(stop,), daemon=True).start()
    httpd = ThreadingHTTPServer((settings.host, settings.port), make_handler(watchdog))
    httpd.daemon_threads = True
    logging.info(
        "monitor for compose project %s: shutdown at %.0f%% memory or disk (%s)",
        project,
        settings.threshold_percent,
        "DRY RUN" if settings.dry_run else "live",
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
