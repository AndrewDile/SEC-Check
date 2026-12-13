"""Host memory and disk readings. Pure functions over text and numbers, so they're easy to test."""

from __future__ import annotations

import os


def parse_meminfo(text: str) -> dict:
    """/proc/meminfo as {name: kB}."""
    out = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            out[name.strip()] = int(parts[0])
    return out


def memory_usage(meminfo: dict) -> dict:
    """Used memory is what programs can't get back: total minus MemAvailable (cache counts as free)."""
    total = meminfo["MemTotal"] * 1024
    used = total - meminfo["MemAvailable"] * 1024
    swap_total = meminfo.get("SwapTotal", 0) * 1024
    swap_used = swap_total - meminfo.get("SwapFree", 0) * 1024
    return {
        "used_bytes": used,
        "total_bytes": total,
        "percent": percent(used, total),
        "swap_used_bytes": swap_used,
        "swap_total_bytes": swap_total,
    }


def read_memory(host_proc: str) -> dict:
    with open(os.path.join(host_proc, "meminfo"), encoding="utf-8") as f:
        return memory_usage(parse_meminfo(f.read()))


def disk_usage(path: str) -> dict:
    """Used share of the filesystem under `path`, as `df` counts it (root's reserved blocks are used)."""
    st = os.statvfs(path)
    total = st.f_blocks * st.f_frsize
    free_to_users = st.f_bavail * st.f_frsize
    used = total - st.f_bfree * st.f_frsize
    # df's Use%: used / (used + what users can still get), so it hits 100% when users can't write
    return {
        "path": path,
        "used_bytes": used,
        "total_bytes": total,
        "free_bytes": free_to_users,
        "percent": percent(used, used + free_to_users),
    }


def percent(used: float, total: float) -> float:
    return round(100.0 * used / total, 1) if total else 0.0


def container_memory(stats: dict) -> dict:
    """Memory of one container from Docker's stats. The page cache doesn't count, as in `docker stats`."""
    mem = stats.get("memory_stats") or {}
    usage = mem.get("usage", 0)
    inner = mem.get("stats") or {}
    usage -= inner.get("inactive_file", inner.get("total_inactive_file", 0))
    limit = mem.get("limit", 0)
    return {
        "used_bytes": max(usage, 0),
        "limit_bytes": limit,
        "percent": percent(max(usage, 0), limit),
    }
