"""Sync tests that drive asyncio.run themselves, like tests/asgi_tests: a pure-async test
that runs first in a session makes `flush_test_db_once` connect to the non-test database."""

import asyncio
import contextlib
import socket

import pytest
from django.core.management.base import CommandError
from foundation.utils.monitoring.server import claim_port
from tables.management.commands.serve_monitoring import serve_monitoring


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("0.0.0.0", 0))
        return probe.getsockname()[1]


async def _status_of(port: int, path: str) -> int:
    for _ in range(40):
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            break
        except OSError:
            await asyncio.sleep(0.05)
    else:
        raise AssertionError(f"nothing listens on port {port}")
    writer.write(f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode())
    await writer.drain()
    status_line = await reader.readline()
    writer.close()
    await writer.wait_closed()
    return int(status_line.split()[1])


def test_the_command_serves_health_and_metrics_until_it_is_stopped():
    port = _free_port()

    async def scenario() -> tuple[int, int]:
        serving = asyncio.create_task(serve_monitoring(port))
        try:
            return await _status_of(port, "/health"), await _status_of(port, "/metrics")
        finally:
            serving.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await serving

    assert asyncio.run(scenario()) == (200, 200)
    with claim_port(port, 1) as reclaimed:
        assert reclaimed.getsockname()[1] == port


def test_the_command_fails_when_its_port_is_taken_so_the_launcher_starts_it_again():
    port = _free_port()

    with claim_port(port, 1), pytest.raises(CommandError):
        asyncio.run(serve_monitoring(port))
