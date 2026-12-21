import asyncio
import os
import subprocess
import sys
from pathlib import Path

from src.shared.models.plugin_nodes import MAX_LOG_LINE_LENGTH, MAX_LOG_TAIL_LINES

from es_plugins.logs.log_collector import (
    MAX_BYTES_PER_SECOND,
    MAX_LINE_BYTES,
    MAX_LINES_PER_SECOND,
    LogCollector,
    RotatingLogFile,
)


class StoppedClock:
    """A clock that moves only when the test says so."""

    def __init__(self):
        self.now = 1000.0
        self.readings = 0

    def __call__(self) -> float:
        self.readings += 1
        return self.now


def collector_in(tmp_path, clock=None, **log_file_options):
    options = {"clock": clock} if clock else {}
    log_file = RotatingLogFile(tmp_path / "logs", **log_file_options)
    return LogCollector(log_file, **options)


async def feed(collector: LogCollector, data: bytes) -> None:
    """Write `data` into a pipe while the collector reads it, as a plugin process would."""
    read_end, write_end = os.pipe()

    def write_and_close() -> None:
        with os.fdopen(write_end, "wb") as writer:
            writer.write(data)

    writing = asyncio.create_task(asyncio.to_thread(write_and_close))
    await collector.collect(read_end)
    await writing


async def test_each_line_goes_to_the_plugins_log_file_and_the_tail(tmp_path):
    collector = collector_in(tmp_path)

    await feed(collector, b"INFO: started\r\nGET /api/ping 200\nno newline at the end")
    collector.close()

    assert (tmp_path / "logs" / "current.log").read_bytes() == (
        b"INFO: started\nGET /api/ping 200\nno newline at the end\n"
    )
    assert collector.tail == ["INFO: started", "GET /api/ping 200", "no newline at the end"]


async def test_the_tail_keeps_the_last_200_lines_of_at_most_1000_characters(tmp_path):
    collector = collector_in(tmp_path)
    lines = [f"line {number}" for number in range(MAX_LOG_TAIL_LINES + 50)]

    await feed(collector, ("\n".join(lines) + "\n" + "x" * 5000 + "\n").encode())

    assert len(collector.tail) == MAX_LOG_TAIL_LINES
    assert collector.tail[0] == f"line {51}"
    assert collector.tail[-1] == "x" * MAX_LOG_LINE_LENGTH


async def test_the_tail_drops_nul_which_the_report_cannot_store(tmp_path):
    collector = collector_in(tmp_path)

    await feed(collector, b"a\x00b\n")
    collector.close()

    assert collector.tail == ["ab"]
    assert (tmp_path / "logs" / "current.log").read_bytes() == b"a\x00b\n"


async def test_the_tail_survives_a_restart_of_the_process(tmp_path):
    collector = collector_in(tmp_path)

    await feed(collector, b"first run crashed\n")
    await feed(collector, b"second run\n")

    assert collector.tail == ["first run crashed", "second run"]


async def test_an_endless_line_is_cut_into_pieces(tmp_path):
    collector = collector_in(tmp_path)

    await feed(collector, b"y" * (MAX_LINE_BYTES * 2 + 10))

    log = (tmp_path / "logs" / "current.log").read_bytes().split(b"\n")
    assert [len(piece) for piece in log if piece] == [MAX_LINE_BYTES, MAX_LINE_BYTES, 10]


def test_the_log_rotates_at_its_cap_and_keeps_three_files(tmp_path):
    log_file = RotatingLogFile(tmp_path / "logs", max_bytes=100, kept_files=3)

    log_file.write_lines([f"{number:02d} {'.' * 20}".encode() for number in range(30)])
    log_file.close()

    files = sorted(path.name for path in (tmp_path / "logs").iterdir())
    assert files == ["current.log", "current.log.1", "current.log.2"]
    assert all((tmp_path / "logs" / name).stat().st_size <= 100 for name in files)
    assert (tmp_path / "logs" / "current.log").read_text().splitlines()[-1].startswith("29 ")


async def test_lines_over_the_rate_budget_are_dropped_and_counted_in_the_next_accepted_line(
    tmp_path,
):
    clock = StoppedClock()
    collector = collector_in(tmp_path, clock=clock)
    flood = [f"flood {number}" for number in range(MAX_LINES_PER_SECOND + 300)]

    await feed(collector, ("\n".join(flood) + "\n").encode())
    clock.now += 1.0
    await feed(collector, b"after the second\n")
    collector.close()

    written = (tmp_path / "logs" / "current.log").read_text().splitlines()
    assert written[:MAX_LINES_PER_SECOND] == flood[:MAX_LINES_PER_SECOND]
    assert written[MAX_LINES_PER_SECOND:] == [
        "[es_plugins] dropped 300 line(s) over the log rate limit",
        "after the second",
    ]
    assert collector.tail[-2:] == [
        "[es_plugins] dropped 300 line(s) over the log rate limit",
        "after the second",
    ]


async def test_the_byte_budget_drops_output_even_in_few_lines_and_the_count_is_written_at_exit(
    tmp_path,
):
    clock = StoppedClock()
    collector = collector_in(tmp_path, clock=clock)
    piece = b"z" * MAX_LINE_BYTES
    pieces_per_second = MAX_BYTES_PER_SECOND // MAX_LINE_BYTES

    await feed(collector, b"\n".join([piece] * (pieces_per_second + 4)) + b"\n")
    collector.close()

    written = (tmp_path / "logs" / "current.log").read_bytes().split(b"\n")
    assert written[:pieces_per_second] == [piece] * pieces_per_second
    assert written[pieces_per_second:] == [
        b"[es_plugins] dropped 4 line(s) over the log rate limit",
        b"",
    ]


async def test_a_flood_of_empty_lines_is_counted_in_bulk_once_the_budget_is_spent(tmp_path):
    clock = StoppedClock()
    collector = collector_in(tmp_path, clock=clock)
    newlines = 40 * MAX_LINE_BYTES

    await feed(collector, b"\n" * newlines)
    collector.close()

    written = (tmp_path / "logs" / "current.log").read_text().splitlines()
    assert written == [""] * MAX_LINES_PER_SECOND + [
        f"[es_plugins] dropped {newlines - MAX_LINES_PER_SECOND} line(s) over the log rate limit"
    ]
    # Line by line, the budget would be asked once per line: millions of times.
    assert clock.readings < newlines // 100


async def test_once_a_line_is_over_the_budget_the_rest_of_the_second_is_dropped(tmp_path):
    clock = StoppedClock()
    collector = collector_in(tmp_path, clock=clock)
    piece = b"z" * MAX_LINE_BYTES
    pieces_per_second = MAX_BYTES_PER_SECOND // MAX_LINE_BYTES

    await feed(collector, b"\n".join([piece] * (pieces_per_second + 1) + [b"", b"short"]) + b"\n")
    clock.now += 1.0
    await feed(collector, b"next second\n")
    collector.close()

    written = (tmp_path / "logs" / "current.log").read_bytes().split(b"\n")
    assert written[pieces_per_second:] == [
        b"[es_plugins] dropped 3 line(s) over the log rate limit",
        b"next second",
        b"",
    ]


# The node process, cut down to what matters here: it logs a warning, then one plugin writes at
# the full rate budget for a minute (the clock is stopped, so the minute takes no real time).
NODE_WITH_A_LOUD_PLUGIN = """
import asyncio, sys
from pathlib import Path
from loguru import logger
from es_plugins.logging_setup import configure_logging
from es_plugins.logs.log_collector import (
    MAX_BYTES_PER_SECOND, MAX_LINES_PER_SECOND, LogCollector, RotatingLogFile,
)
from tests.test_log_collector import StoppedClock, feed

async def main():
    configure_logging("agent")
    logger.warning("watchdog stopped plugin 'other': over its memory limit")
    clock = StoppedClock()
    collector = LogCollector(RotatingLogFile(Path(sys.argv[1])), clock=clock)
    line_bytes = MAX_BYTES_PER_SECOND // MAX_LINES_PER_SECOND - 1
    for second in range(60):
        lines = [
            f"second {second:02d} line {number:03d} ".encode().ljust(line_bytes, b".")
            for number in range(MAX_LINES_PER_SECOND)
        ]
        await feed(collector, b"\\n".join(lines) + b"\\n")
        clock.now += 1.0
    collector.close()

asyncio.run(main())
"""


def test_a_plugin_at_full_rate_for_a_minute_leaves_the_node_warning_in_its_log(tmp_path):
    # The node's own log is its stdout, which Docker keeps in a size-bounded ring: every plugin
    # byte written there pushes older node lines out. So no plugin byte may reach it. A child
    # process, because its stdout is a real pipe; pytest replaces this process's stdout.
    node = subprocess.run(
        [sys.executable, "-c", NODE_WITH_A_LOUD_PLUGIN, str(tmp_path / "logs")],
        cwd=Path(__file__).resolve().parent.parent,
        capture_output=True,
        check=True,
        timeout=300,
    )

    node_log = node.stdout.splitlines()
    assert len(node_log) == 1
    assert b"| WARNING  | agent | watchdog stopped plugin 'other'" in node_log[0]
    plugin_log = (tmp_path / "logs" / "current.log").read_bytes().splitlines()
    assert plugin_log[-1].startswith(b"second 59 line 499 ")
    assert all(b"dropped" not in line for line in plugin_log)
