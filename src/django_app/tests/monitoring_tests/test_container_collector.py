import pytest
from monitoring.container import ContainerCollector


@pytest.fixture
def cgroup_root(tmp_path_factory):
    """A directory of its own: the suite's tmp_path is one directory every test shares."""
    return tmp_path_factory.mktemp("cgroup")


def _samples(collector: ContainerCollector) -> dict[str, float]:
    return {
        sample.name: sample.value for family in collector.collect() for sample in family.samples
    }


def test_reports_cpu_memory_and_their_limits(cgroup_root):
    (cgroup_root / "cpu.stat").write_text("usage_usec 2500000\nuser_usec 1\n")
    (cgroup_root / "cpu.max").write_text("150000 100000\n")
    (cgroup_root / "memory.current").write_text("1048576\n")
    (cgroup_root / "memory.max").write_text("2097152\n")

    assert _samples(ContainerCollector(cgroup_root)) == {
        "epicstaff_container_cpu_seconds_total": 2.5,
        "epicstaff_container_cpu_limit_cores": 1.5,
        "epicstaff_container_memory_bytes": 1048576,
        "epicstaff_container_memory_limit_bytes": 2097152,
    }


def test_omits_the_limits_when_the_container_has_none(cgroup_root):
    (cgroup_root / "cpu.stat").write_text("usage_usec 1\n")
    (cgroup_root / "cpu.max").write_text("max 100000\n")
    (cgroup_root / "memory.current").write_text("1\n")
    (cgroup_root / "memory.max").write_text("max\n")

    samples = _samples(ContainerCollector(cgroup_root))

    assert "epicstaff_container_cpu_limit_cores" not in samples
    assert "epicstaff_container_memory_limit_bytes" not in samples


def test_reports_nothing_without_cgroup_files(cgroup_root):
    assert list(ContainerCollector(cgroup_root).collect()) == []
