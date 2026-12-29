import socket

from foundation.utils.litestar import lifespan
from litestar import Litestar

from manager.bootstrap import lifespans
from manager.presentation.monitoring.server import claim_port
from tests.monitoring_probe import status_of


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("0.0.0.0", 0))
        return probe.getsockname()[1]


async def test_startup_serves_monitoring_on_the_configured_port_and_shutdown_frees_it(monkeypatch):
    port = _free_port()
    monkeypatch.setattr(lifespans.settings, "MONITORING_PORT", port)
    app = Litestar()

    await lifespans.start_monitoring(app)
    try:
        assert await status_of(port, "/health") == 200
        assert await status_of(port, "/metrics") == 200
    finally:
        await lifespans.stop_monitoring(app)

    with claim_port(port, 1) as reclaimed:
        assert reclaimed.getsockname()[1] == port


def test_both_hooks_are_registered():
    assert lifespans.start_monitoring in lifespan.get_startups()
    assert lifespans.stop_monitoring in lifespan.get_shutdowns()
