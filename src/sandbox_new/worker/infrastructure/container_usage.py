"""CPU and memory of the worker's container, from the cgroup files the kernel shows the container itself.

The worker opens no port, so nothing scrapes it: it sends these numbers to the manager with
its heartbeat, and the manager reports them.
"""

from dataclasses import dataclass
from pathlib import Path

__all__ = ["ContainerUsage", "read_container_usage"]

CGROUP_ROOT = Path("/sys/fs/cgroup")
CPU_USAGE_KEY = "usage_usec"
MICROSECONDS_PER_SECOND = 1_000_000


@dataclass(frozen=True)
class ContainerUsage:
    """What the container uses; a value is None when its cgroup file is missing or unreadable.

    `memory_limit_bytes` is also None for a container that has no limit.
    """

    cpu_seconds: float | None = None
    memory_bytes: int | None = None
    memory_limit_bytes: int | None = None


def read_container_usage(cgroup_root: Path = CGROUP_ROOT) -> ContainerUsage:
    return ContainerUsage(
        cpu_seconds=_cpu_seconds(cgroup_root),
        memory_bytes=_whole_number(cgroup_root / "memory.current"),
        # The file holds "max" for a container without a limit.
        memory_limit_bytes=_whole_number(cgroup_root / "memory.max"),
    )


def _cpu_seconds(cgroup_root: Path) -> float | None:
    for line in (_read(cgroup_root / "cpu.stat") or "").splitlines():
        key, _, value = line.partition(" ")
        if key == CPU_USAGE_KEY and value.isdigit():
            return int(value) / MICROSECONDS_PER_SECOND
    return None


def _whole_number(file: Path) -> int | None:
    text = _read(file)
    return int(text) if text is not None and text.isdigit() else None


def _read(file: Path) -> str | None:
    try:
        return file.read_text().strip()
    except OSError:
        return None
