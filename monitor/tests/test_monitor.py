import io
import os
import tempfile
import unittest

from secheck_monitor import metrics, shutdown
from secheck_monitor.config import Settings
from secheck_monitor.docker import DockerError, copy_frames
from secheck_monitor.watchdog import Watchdog, breaches

MEMINFO = (
    "MemTotal: 1000 kB\nMemFree: 10 kB\nMemAvailable: 50 kB\nSwapTotal: 2000 kB\nSwapFree: 500 kB\n"
)


def box(service, cid, project="sec-check"):
    return {
        "Id": cid,
        "State": "running",
        "Labels": {"com.docker.compose.project": project, "com.docker.compose.service": service},
    }


class FakeDocker:
    def __init__(self, containers, fail=()):
        self._containers, self.fail, self.stopped = containers, set(fail), []

    def containers(self):
        return self._containers

    def stats(self, cid):
        return {"memory_stats": {"usage": 600, "limit": 1000, "stats": {"inactive_file": 100}}}

    def stop(self, cid, seconds=30):
        if cid in self.fail:
            raise DockerError("boom")
        self.stopped.append(cid)

    def exec_output(self, cid, cmd, sink, timeout=0):
        sink.write(b"-- dump")
        return 0


class MetricsTest(unittest.TestCase):
    def test_memory_counts_available_not_free(self):
        m = metrics.memory_usage(metrics.parse_meminfo(MEMINFO))
        self.assertEqual(m["percent"], 95.0)
        self.assertEqual(m["swap_used_bytes"], 1500 * 1024)

    def test_container_memory_ignores_page_cache(self):
        m = metrics.container_memory(FakeDocker([]).stats("x"))
        self.assertEqual((m["used_bytes"], m["percent"]), (500, 50.0))

    def test_container_without_limit_reports_zero_percent(self):
        self.assertEqual(metrics.container_memory({"memory_stats": {"usage": 5}})["percent"], 0.0)

    def test_disk_usage_of_a_real_path(self):
        d = metrics.disk_usage(tempfile.gettempdir())
        self.assertTrue(0 <= d["percent"] <= 100)

    def test_breaches_use_at_or_over(self):
        s = {"memory": {"percent": 95.0}, "disk": {"percent": 94.9}}
        self.assertEqual(len(breaches(s, 95.0)), 1)
        self.assertEqual(breaches(s, 96.0), [])


class PlanTest(unittest.TestCase):
    def test_database_last_keep_services_and_other_projects_untouched(self):
        cs = [
            box("db", "1"),
            box("api", "2"),
            box("caddy", "3"),
            box("monitor", "4"),
            box("tunnel", "5"),
            box("web_app", "6"),
            box("api", "7", project="other"),
        ]
        p = shutdown.plan(cs, "sec-check", ("caddy", "tunnel", "monitor"), "db")
        self.assertEqual([s for s, _ in p], ["api", "web_app", "db"])

    def test_frames_keep_only_stdout(self):
        out, err = b"a\nb", b"warn"
        raw = (
            b"\x01\0\0\0"
            + len(out).to_bytes(4, "big")
            + out
            + b"\x02\0\0\0"
            + len(err).to_bytes(4, "big")
            + err
        )
        sink = io.BytesIO()
        copy_frames(io.BytesIO(raw), sink)
        self.assertEqual(sink.getvalue(), b"a\nb")


class WatchdogTest(unittest.TestCase):
    def make(self, mem, disk, docker=None, **kw):
        self.values = {"mem": mem, "disk": disk}
        settings = Settings(dump_dir=tempfile.mkdtemp(), sustained_samples=3, **kw)
        docker = docker or FakeDocker([box("db", "1"), box("api", "2"), box("caddy", "3")])
        return Watchdog(
            settings,
            docker,
            "sec-check",
            lambda: {"percent": self.values["mem"]},
            lambda: {"percent": self.values["disk"]},
        ), docker

    def test_needs_sustained_samples(self):
        w, d = self.make(96, 10)
        w.tick()
        w.tick()
        self.assertEqual(d.stopped, [])
        w.tick()
        self.assertEqual(d.stopped, ["2", "1"])  # api, then db; caddy stays
        self.assertEqual(w.status()["state"], "shutdown")

    def test_a_dip_resets_the_count(self):
        w, d = self.make(96, 10)
        w.tick()
        w.tick()
        self.values["mem"] = 50
        w.tick()
        self.values["mem"] = 96
        w.tick()
        w.tick()
        self.assertEqual(d.stopped, [])

    def test_disk_alone_triggers(self):
        w, d = self.make(10, 99)
        for _ in range(3):
            w.tick()
        self.assertEqual(len(d.stopped), 2)

    def test_runs_once_then_rearms_below_the_limit(self):
        w, d = self.make(96, 10)
        for _ in range(6):
            w.tick()
        self.assertEqual(len(d.stopped), 2)
        self.values["mem"] = 40
        w.tick()
        self.assertEqual(w.status()["state"], "ok")
        self.values["mem"] = 96
        for _ in range(3):
            w.tick()
        self.assertEqual(len(d.stopped), 4)

    def test_dry_run_stops_nothing(self):
        w, d = self.make(96, 96, dry_run=True)
        for _ in range(3):
            w.tick()
        self.assertEqual(d.stopped, [])
        self.assertEqual(w.status()["last_shutdown"]["would_stop"], ["api", "db"])

    def test_one_failed_stop_doesnt_stop_the_rest(self):
        d = FakeDocker([box("db", "1"), box("api", "2")], fail={"2"})
        w, _ = self.make(96, 10, docker=d)
        for _ in range(3):
            w.tick()
        self.assertEqual(d.stopped, ["1"])
        self.assertEqual(len(w.status()["last_shutdown"]["errors"]), 1)

    def test_status_lists_only_own_project_containers(self):
        d = FakeDocker([box("api", "2"), box("api", "9", project="other")])
        w, _ = self.make(10, 10, docker=d)
        w.tick()
        self.assertEqual(len(w.status()["latest"]["containers"]), 1)


class DumpTest(unittest.TestCase):
    def test_dump_written_when_there_is_room(self):
        s = Settings(dump_dir=tempfile.mkdtemp(), dump_min_free_mb=1)
        r = shutdown.dump_database(FakeDocker([box("db", "1")]), [box("db", "1")], "sec-check", s)
        self.assertEqual(r["status"], "done")
        self.assertTrue(os.path.exists(r["file"]))

    def test_dump_skipped_when_disk_is_full(self):
        s = Settings(dump_dir=tempfile.mkdtemp(), dump_min_free_mb=10**9)
        r = shutdown.dump_database(FakeDocker([]), [box("db", "1")], "sec-check", s)
        self.assertEqual(r["status"], "skipped")
        self.assertEqual(os.listdir(s.dump_dir), [])

    def test_failed_dump_leaves_no_partial_file(self):
        class Bad(FakeDocker):
            def exec_output(self, *a, **k):
                a[2].write(b"x")
                return 2

        s = Settings(dump_dir=tempfile.mkdtemp(), dump_min_free_mb=1)
        r = shutdown.dump_database(Bad([]), [box("db", "1")], "sec-check", s)
        self.assertEqual(r["status"], "failed")
        self.assertEqual(os.listdir(s.dump_dir), [])

    def test_settings_from_env(self):
        s = Settings.from_env({"MONITOR_THRESHOLD_PERCENT": "90", "MONITOR_DRY_RUN": "true"})
        self.assertEqual((s.threshold_percent, s.dry_run), (90.0, True))


if __name__ == "__main__":
    unittest.main()
