import asyncio
import uuid
from unittest.mock import MagicMock, patch

import pytest

from app import main as main_module
from app.main import lifespan
from app.services.tunnel_registry import TunnelRegistry, UnregisteredWebhookPathError
from src.shared.models import DirectConfigData
from transport_secrets import sealing_cryptographer


def _public_id(path: str) -> str:
    """A distinct public id per webhook path, as every trigger has its own."""
    return uuid.uuid5(uuid.NAMESPACE_URL, path).hex


class _FakeTunnel:
    """Tunnel whose start can hang until released, and whose disconnect can fail or hang
    until released."""

    def __init__(
        self,
        fail=False,
        release: asyncio.Event | None = None,
        connect_release: asyncio.Event | None = None,
    ):
        self.connect_started = asyncio.Event()
        self.disconnect_started = asyncio.Event()
        self.disconnect_finished = asyncio.Event()
        self.disconnected = False
        self._fail = fail
        self._release = release
        self._connect_release = connect_release

    async def connect(self):
        self.connect_started.set()
        if self._connect_release is not None:
            await self._connect_release.wait()

    async def disconnect(self):
        self.disconnect_started.set()
        try:
            if self._release is not None:
                await self._release.wait()
            if self._fail:
                raise RuntimeError("disconnect failed")
            self.disconnected = True
        finally:
            self.disconnect_finished.set()


def _config(name: str) -> DirectConfigData:
    return DirectConfigData(name=name, org_id=1, public_id=_public_id(name))


async def _register_fake(registry, tunnel, name):
    config = _config(name)
    with patch("app.services.tunnel_registry.get_provider", return_value=tunnel):
        await registry.register(config)
    return config


async def _registry_with(*tunnels):
    registry = TunnelRegistry(sealing_cryptographer())
    for index, tunnel in enumerate(tunnels):
        await _register_fake(registry, tunnel, f"hook-{index}")
    return registry


async def _is_registered(registry, path) -> bool:
    try:
        await registry.resolve_by_path(f"{_public_id(path)}/{path}")
    except UnregisteredWebhookPathError:
        return False
    return True


async def _run_lifespan(registry, timeout=3, while_running=None):
    async def run():
        async with lifespan(MagicMock()):
            if while_running is not None:
                await while_running()

    with patch("app.main.TunnelRegistry", return_value=registry):
        await asyncio.wait_for(run(), timeout=timeout)


async def test_a_failing_disconnect_still_unregisters_its_tunnel_and_the_others():
    failing = _FakeTunnel(fail=True)
    healthy = _FakeTunnel()
    registry = await _registry_with(failing, healthy)

    await registry.unregister_all()

    assert healthy.disconnected
    assert not await _is_registered(registry, "hook-0")
    assert not await _is_registered(registry, "hook-1")


async def test_unregister_all_does_not_swallow_cancellation():
    release = asyncio.Event()
    hanging = _FakeTunnel(release=release)
    registry = await _registry_with(hanging)
    unregister_task = asyncio.create_task(registry.unregister_all())
    await asyncio.wait_for(hanging.disconnect_started.wait(), timeout=3)

    unregister_task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await unregister_task
    release.set()
    await asyncio.wait_for(hanging.disconnect_finished.wait(), timeout=3)


async def test_lifespan_shutdown_disconnects_and_unregisters_every_tunnel(lifespan_dependencies):
    tunnels = [_FakeTunnel(), _FakeTunnel()]
    registry = await _registry_with(*tunnels)

    await _run_lifespan(registry)

    assert all(tunnel.disconnected for tunnel in tunnels)
    assert not await _is_registered(registry, "hook-0")
    assert not await _is_registered(registry, "hook-1")
    lifespan_dependencies.assert_awaited_once()


async def test_lifespan_shutdown_is_bounded_when_a_tunnel_hangs(
    lifespan_dependencies, monkeypatch
):
    monkeypatch.setattr(main_module, "TUNNEL_SHUTDOWN_TIMEOUT_SECONDS", 0.2)
    release = asyncio.Event()
    hanging = _FakeTunnel(release=release)
    healthy = _FakeTunnel()
    registry = await _registry_with(hanging, healthy)

    try:
        await _run_lifespan(registry)
    finally:
        release.set()

    assert healthy.disconnected
    assert not hanging.disconnected
    lifespan_dependencies.assert_awaited_once()
    await asyncio.wait_for(hanging.disconnect_finished.wait(), timeout=3)


async def test_lifespan_shutdown_is_bounded_when_the_listener_is_stuck_in_register(
    lifespan_dependencies, monkeypatch
):
    """The listener is cancelled mid start; the new tunnel's disconnect then hangs, so the
    listener cannot finish within the deadline. Shutdown goes on, and the interrupted
    register() still disconnects its tunnel and leaves it out of the pool."""
    monkeypatch.setattr(main_module, "TUNNEL_SHUTDOWN_TIMEOUT_SECONDS", 0.3)
    disconnect_release = asyncio.Event()
    starting = _FakeTunnel(release=disconnect_release, connect_release=asyncio.Event())
    registry = TunnelRegistry(sealing_cryptographer())
    listener_finished = asyncio.Event()

    async def listener_stuck_in_register(_listener):
        try:
            with patch("app.services.tunnel_registry.get_provider", return_value=starting):
                await registry.register(_config("hook"))
        finally:
            listener_finished.set()

    async def wait_for_blocked_start():
        await asyncio.wait_for(starting.connect_started.wait(), timeout=3)

    with patch("app.main.TunnelConfigListener.run", new=listener_stuck_in_register):
        try:
            await _run_lifespan(registry, timeout=3, while_running=wait_for_blocked_start)
        finally:
            disconnect_release.set()

    lifespan_dependencies.assert_awaited_once()
    await asyncio.wait_for(listener_finished.wait(), timeout=5)
    assert starting.disconnected
    assert not await _is_registered(registry, "hook")


async def test_register_cancelled_mid_connect_disconnects_the_tunnel_and_does_not_pool_it():
    starting = _FakeTunnel(connect_release=asyncio.Event())
    registry = TunnelRegistry(sealing_cryptographer())
    with patch("app.services.tunnel_registry.get_provider", return_value=starting):
        register_task = asyncio.create_task(registry.register(_config("hook")))
        await asyncio.wait_for(starting.connect_started.wait(), timeout=3)

        register_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(register_task, timeout=3)

    assert starting.disconnected
    assert not await _is_registered(registry, "hook")


async def test_register_cancelled_while_replacing_still_disconnects_the_old_tunnel():
    release = asyncio.Event()
    old_tunnel = _FakeTunnel(release=release)
    new_tunnel = _FakeTunnel()
    registry = TunnelRegistry(sealing_cryptographer())
    config = await _register_fake(registry, old_tunnel, "hook")

    with patch("app.services.tunnel_registry.get_provider", return_value=new_tunnel):
        register_task = asyncio.create_task(registry.register(config))
        await asyncio.wait_for(old_tunnel.disconnect_started.wait(), timeout=3)
        register_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await register_task

    release.set()
    await asyncio.wait_for(old_tunnel.disconnect_finished.wait(), timeout=3)

    assert old_tunnel.disconnected
    assert not new_tunnel.disconnected
    assert await _is_registered(registry, "hook")
