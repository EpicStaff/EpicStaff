from worker.infrastructure.container_usage import ContainerUsage, read_container_usage


def test_reads_cpu_memory_and_limit_of_the_container(tmp_path):
    (tmp_path / "cpu.stat").write_text("usage_usec 2500000\nuser_usec 1\n")
    (tmp_path / "memory.current").write_text("1048576\n")
    (tmp_path / "memory.max").write_text("2097152\n")

    assert read_container_usage(tmp_path) == ContainerUsage(
        cpu_seconds=2.5, memory_bytes=1048576, memory_limit_bytes=2097152
    )


def test_a_container_without_a_memory_limit_reports_none_for_it(tmp_path):
    (tmp_path / "cpu.stat").write_text("usage_usec 1000000\n")
    (tmp_path / "memory.current").write_text("1\n")
    (tmp_path / "memory.max").write_text("max\n")

    assert read_container_usage(tmp_path).memory_limit_bytes is None


def test_missing_cgroup_files_report_nothing(tmp_path):
    assert read_container_usage(tmp_path) == ContainerUsage(
        cpu_seconds=None, memory_bytes=None, memory_limit_bytes=None
    )
