"""CPU and memory of this container, from the cgroup files the kernel shows the container itself."""

from collections.abc import Iterator
from pathlib import Path

from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric
from prometheus_client.registry import Collector

CGROUP_ROOT = Path("/sys/fs/cgroup")
CPU_USAGE_KEY = "usage_usec"
MICROSECONDS_PER_SECOND = 1_000_000


class ContainerCollector(Collector):
    """Report the container's CPU time, CPU limit, memory use and memory limit at every scrape.

    A value whose cgroup file is missing or unreadable is left out (a cgroup v1 host, a
    process outside a container), and so is a limit the container does not have.
    """

    def __init__(self, cgroup_root: Path = CGROUP_ROOT):
        self._cgroup_root = cgroup_root

    def collect(self) -> Iterator[Metric]:
        cpu_seconds = self._cpu_seconds()
        if cpu_seconds is not None:
            yield CounterMetricFamily(
                "epicstaff_container_cpu_seconds",
                "CPU time the container has used.",
                value=cpu_seconds,
            )
        cpu_limit_cores = self._cpu_limit_cores()
        if cpu_limit_cores is not None:
            yield GaugeMetricFamily(
                "epicstaff_container_cpu_limit_cores",
                "CPU limit of the container, in cores.",
                value=cpu_limit_cores,
            )
        memory_bytes = self._whole_number("memory.current")
        if memory_bytes is not None:
            yield GaugeMetricFamily(
                "epicstaff_container_memory_bytes",
                "Memory the container uses now.",
                value=memory_bytes,
            )
        # The file holds "max" for a container without a limit.
        memory_limit_bytes = self._whole_number("memory.max")
        if memory_limit_bytes is not None:
            yield GaugeMetricFamily(
                "epicstaff_container_memory_limit_bytes",
                "Memory limit of the container.",
                value=memory_limit_bytes,
            )

    def _cpu_seconds(self) -> float | None:
        for line in (self._read("cpu.stat") or "").splitlines():
            key, _, value = line.partition(" ")
            if key == CPU_USAGE_KEY and value.isdigit():
                return int(value) / MICROSECONDS_PER_SECOND
        return None

    def _cpu_limit_cores(self) -> float | None:
        # "<quota> <period>" in microseconds, or "max <period>" for a container without a limit.
        quota, _, period = (self._read("cpu.max") or "").partition(" ")
        if not (quota.isdigit() and period.isdigit() and int(period) > 0):
            return None
        return int(quota) / int(period)

    def _whole_number(self, file_name: str) -> int | None:
        text = self._read(file_name)
        return int(text) if text is not None and text.isdigit() else None

    def _read(self, file_name: str) -> str | None:
        try:
            return (self._cgroup_root / file_name).read_text().strip()
        except OSError:
            return None
