import asyncio
import contextlib
import os
import signal
import socket

import pytest
from foundation.utils.monitoring.server import (
    build_monitoring_app,
    claim_port,
    start_monitoring_server,
)
from litestar.testing import AsyncTestClient
from loguru import logger
from prometheus_client import REGISTRY


async def _status_of(port: int, path: str) -> int:
    """GET `path` from the server on `port`, waiting up to two seconds for it to listen."""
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



def _is_free(port: int) -> bool:
    with socket.socket() as probe:
        try:
            probe.bind(("0.0.0.0", port))
        except OSError:
            return False
    return True


@pytest.fixture
def first_free_port() -> int:
    """The first of two neighbouring ports nothing listens on."""
    while True:
        with socket.socket() as probe:
            probe.bind(("0.0.0.0", 0))
            port = probe.getsockname()[1]
        if _is_free(port) and _is_free(port + 1):
            return port


async def _stop(task: asyncio.Task) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def test_health_answers_ok_while_the_service_is_healthy():
    async with AsyncTestClient(app=build_monitoring_app()) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_health_answers_503_when_the_service_reports_itself_unhealthy():
    async with AsyncTestClient(app=build_monitoring_app(is_healthy=lambda: False)) as client:
        response = await client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "unhealthy"}


def test_prometheus_reads_the_health_the_service_reports():
    build_monitoring_app(is_healthy=lambda: False)
    unhealthy = REGISTRY.get_sample_value("epicstaff_service_healthy")
    build_monitoring_app()

    assert unhealthy == 0
    assert REGISTRY.get_sample_value("epicstaff_service_healthy") == 1


async def test_metrics_reports_the_process():
    async with AsyncTestClient(app=build_monitoring_app()) as client:
        response = await client.get("/metrics")

    assert response.status_code == 200
    assert "process_start_time_seconds" in response.text


def test_a_second_process_takes_the_next_port(first_free_port):
    with claim_port(first_free_port, 2) as first, claim_port(first_free_port, 2) as second:
        assert first.getsockname()[1] == first_free_port
        assert second.getsockname()[1] == first_free_port + 1


def test_no_free_port_in_the_range_raises(first_free_port):
    with claim_port(first_free_port, 1), pytest.raises(OSError):
        claim_port(first_free_port, 1)


async def test_the_started_server_answers_and_frees_its_port_when_cancelled(first_free_port):
    task = start_monitoring_server(first_free_port)
    try:
        assert await _status_of(first_free_port, "/health") == 200
        assert await _status_of(first_free_port, "/metrics") == 200
    finally:
        await _stop(task)

    with claim_port(first_free_port, 1) as reclaimed:
        assert reclaimed.getsockname()[1] == first_free_port


async def test_no_free_port_logs_one_error_and_starts_nothing(first_free_port):
    records: list[str] = []
    sink_id = logger.add(records.append, level="ERROR")
    try:
        with claim_port(first_free_port, 1):
            assert start_monitoring_server(first_free_port) is None
    finally:
        logger.remove(sink_id)

    assert len(records) == 1


async def test_sigterm_goes_to_the_service_and_the_server_keeps_serving(first_free_port):
    loop = asyncio.get_running_loop()
    stop_requests: list[str] = []
    loop.add_signal_handler(signal.SIGTERM, lambda: stop_requests.append("stop"))
    task = start_monitoring_server(first_free_port)
    try:
        await _status_of(first_free_port, "/health")
        os.kill(os.getpid(), signal.SIGTERM)
        # Long enough for uvicorn's own handler, were it installed, to stop the server.
        await asyncio.sleep(0.5)

        assert stop_requests == ["stop"]
        assert await _status_of(first_free_port, "/health") == 200
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        await _stop(task)
