import asyncio

import pytest
from loguru import logger
from src.shared.models import (
    DirectConfigData,
    WebhookConfigData,
    WebhookTriggerAuthData,
)
from transport_secrets import seal, sealing_cryptographer

from app.services.tunnel_registry import (
    ConfigsFailedToRegisterError,
    UnavailableWebhookPathError,
    UnregisteredWebhookPathError,
)

TRIGGER_ID = "3f6c1a9e0b2d4c8e9a7f5b1d2e3c4a6b"
OTHER_TRIGGER_ID = "9d8e7f6a5b4c4d2e8f0a9b8c7d6e5f4a"
THIRD_TRIGGER_ID = "5a4b3c2d1e0f4a9b8c7d6e5f4a3b2c1d"


def _hook_auth(secret: str) -> WebhookTriggerAuthData:
    return WebhookTriggerAuthData(kind="webhook", header_name="X-Key", secret=seal(secret))


def _hook(
    name: str = "hook",
    secret: str = "secret",
    public_id: str = TRIGGER_ID,
    org_id: int = 1,
    **fields,
) -> DirectConfigData:
    return DirectConfigData(
        name=name, org_id=org_id, public_id=public_id, auth=_hook_auth(secret), **fields
    )


def _config_set(*configs: DirectConfigData) -> WebhookConfigData:
    return WebhookConfigData(direct_configs=list(configs))


async def _routed_secret(tunnel_registry, path: str, public_id: str = TRIGGER_ID) -> str:
    _, config = await tunnel_registry.resolve_by_path(f"{public_id}/{path}")
    return sealing_cryptographer().decrypt(config.auth.secret)


async def _path_answer(tunnel_registry, path: str, public_id: str = TRIGGER_ID) -> str:
    """How a request to `<public_id>/<path>` is answered: the secret it is checked against,
    or why not."""
    try:
        return await _routed_secret(tunnel_registry, path, public_id)
    except UnregisteredWebhookPathError:
        return "unregistered"
    except UnavailableWebhookPathError:
        return "unavailable"


async def test_a_direct_webhook_is_served_until_unregistered(tunnel_registry):
    config = _hook()

    await tunnel_registry.register_many(_config_set(config))

    assert await _path_answer(tunnel_registry, "hook") == "secret"

    await tunnel_registry.unregister(config.unique_id)

    assert await _path_answer(tunnel_registry, "hook") == "unregistered"


def test_a_direct_webhook_is_identified_by_its_provider_organization_and_path():
    """Django derives the same id for the trigger, so the two must agree on its parts."""
    config = DirectConfigData(name="orders", org_id=7, public_id=TRIGGER_ID)

    assert config.unique_id == "direct:7:orders"


def _direct_config(sealed_secret: str) -> DirectConfigData:
    auth = WebhookTriggerAuthData(
        kind="webhook", header_name="EPICSTAFF_API_KEY", secret=sealed_secret
    )
    return DirectConfigData(name="hook", org_id=1, public_id=TRIGGER_ID, auth=auth)


async def _sync_logged(tunnel_registry, config: DirectConfigData) -> list[str]:
    logged: list[str] = []
    sink_id = logger.add(logged.append, format="{message}")
    try:
        await tunnel_registry.register_many(_config_set(config))
    finally:
        logger.remove(sink_id)
    return logged


async def test_resealing_the_same_auth_secret_is_not_an_auth_update(tunnel_registry):
    """Django reseals the secret on every publish; that alone must not count as a change."""
    first = _direct_config(seal("hook-secret"))
    await _sync_logged(tunnel_registry, first)

    logged = await _sync_logged(tunnel_registry, _direct_config(seal("hook-secret")))

    assert not any("updated without tunnel restart" in line for line in logged)
    _, routed_config = await tunnel_registry.resolve_by_path(f"{TRIGGER_ID}/hook")
    assert routed_config.auth.secret == first.auth.secret


async def test_a_new_auth_secret_is_swapped_in_without_a_restart(
    tunnel_registry, tunnel_providers
):
    await _sync_logged(tunnel_registry, _direct_config(seal("old-secret")))
    rotated = _direct_config(seal("new-secret"))

    logged = await _sync_logged(tunnel_registry, rotated)

    assert tunnel_providers.starts[rotated.unique_id] == 1
    _, routed_config = await tunnel_registry.resolve_by_path(f"{TRIGGER_ID}/hook")
    assert routed_config.auth.secret == rotated.auth.secret
    assert all("new-secret" not in line and rotated.auth.secret not in line for line in logged)


async def test_a_config_that_fails_to_register_answers_unavailable_and_the_rest_of_the_set_applies(
    tunnel_registry, tunnel_providers
):
    """One config's failure must not hold back the rest of the set: rotations and removals
    still apply, and the failed config's path asks senders to retry rather than to drop it.
    The next set that registers it serves it."""
    rotated = _hook("rotated", "old-secret", public_id=OTHER_TRIGGER_ID)
    deleted = _hook("deleted", public_id=THIRD_TRIGGER_ID)
    await tunnel_registry.register_many(_config_set(rotated, deleted))
    failing = _hook("hook", "secret")
    tunnel_providers.fail(failing.unique_id)
    rotated_again = rotated.model_copy(update={"auth": _hook_auth("new-secret")})

    with pytest.raises(ConfigsFailedToRegisterError) as raised:
        await tunnel_registry.register_many(_config_set(failing, rotated_again))

    assert raised.value.failed_ids == [failing.unique_id]
    assert await _path_answer(tunnel_registry, "hook") == "unavailable"
    assert await _path_answer(tunnel_registry, "rotated", OTHER_TRIGGER_ID) == "new-secret"
    assert await _path_answer(tunnel_registry, "deleted", THIRD_TRIGGER_ID) == "unregistered"

    tunnel_providers.succeed(failing.unique_id)
    await tunnel_registry.register_many(_config_set(failing, rotated_again))

    assert await _path_answer(tunnel_registry, "hook") == "secret"


async def test_a_failed_path_answers_unavailable_while_the_rest_of_the_set_registers(
    tunnel_registry, tunnel_providers
):
    """Registering a tunnel can take seconds; the path of a config that already failed
    must answer as unavailable meanwhile, not as unknown, or senders drop the URL."""
    failing = _hook("hook")
    slow = _hook("slow", public_id=OTHER_TRIGGER_ID)
    tunnel_providers.fail(failing.unique_id)
    started, release = tunnel_providers.hold(slow.unique_id)
    applying = asyncio.create_task(tunnel_registry.register_many(_config_set(failing, slow)))
    try:
        await asyncio.wait_for(started.wait(), timeout=3)

        assert await _path_answer(tunnel_registry, "hook") == "unavailable"
    finally:
        release.set()
        with pytest.raises(ConfigsFailedToRegisterError):
            await applying

    assert await _path_answer(tunnel_registry, "slow", OTHER_TRIGGER_ID) == "secret"


@pytest.mark.parametrize(
    ("next_configs", "renamed_fails", "renamed_path_answer"),
    [
        (lambda failed: [], False, "unregistered"),
        (lambda failed: [failed.model_copy(update={"name": "renamed"})], False, "secret"),
        (lambda failed: [failed.model_copy(update={"name": "renamed"})], True, "unavailable"),
    ],
    ids=["deleted-in-django", "renamed-and-fixed", "renamed-still-failing"],
)
async def test_the_path_of_a_failed_config_django_no_longer_has_is_unregistered(
    tunnel_registry, tunnel_providers, next_configs, renamed_fails, renamed_path_answer
):
    failed = _hook("hook")
    tunnel_providers.fail(failed.unique_id)
    with pytest.raises(ConfigsFailedToRegisterError):
        await tunnel_registry.register_many(_config_set(failed))
    if renamed_fails:
        tunnel_providers.fail(failed.model_copy(update={"name": "renamed"}).unique_id)

    next_set = _config_set(*next_configs(failed))
    if renamed_fails:
        with pytest.raises(ConfigsFailedToRegisterError):
            await tunnel_registry.register_many(next_set)
    else:
        await tunnel_registry.register_many(next_set)

    assert await _path_answer(tunnel_registry, "hook") == "unregistered"
    assert await _path_answer(tunnel_registry, "renamed") == renamed_path_answer


async def test_a_config_failing_on_every_sync_logs_one_error_then_warnings_with_the_attempt(
    tunnel_registry, tunnel_providers
):
    failing = _hook("hook")
    tunnel_providers.fail(failing.unique_id)
    logged = []
    sink_id = logger.add(logged.append, level="WARNING", format="{message}")
    try:
        for _ in range(3):
            with pytest.raises(ConfigsFailedToRegisterError):
                await tunnel_registry.register_many(_config_set(failing))
        # Registered once, then deleted and created again in Django: its next failure is
        # a new one.
        tunnel_providers.succeed(failing.unique_id)
        await tunnel_registry.register_many(_config_set(failing))
        await tunnel_registry.register_many(_config_set())
        tunnel_providers.fail(failing.unique_id)
        with pytest.raises(ConfigsFailedToRegisterError):
            await tunnel_registry.register_many(_config_set(failing))
    finally:
        logger.remove(sink_id)

    failures = [
        (message.record["level"].name, message.record["message"])
        for message in logged
        if failing.unique_id in message.record["message"]
    ]
    assert [level for level, _ in failures] == ["ERROR", "WARNING", "WARNING", "ERROR"]
    assert "attempt 2" in failures[1][1]
    assert "attempt 3" in failures[2][1]


async def test_a_renamed_webhook_stops_answering_on_its_old_path_before_its_new_tunnel_starts(
    tunnel_registry, tunnel_providers
):
    """The path is part of the config's id: a renamed webhook is a removal plus a new
    config, whose path is served once its tunnel has started."""
    hook = _hook("hook", "old-secret")
    await tunnel_registry.register_many(_config_set(hook))
    moved = hook.model_copy(update={"name": "moved", "auth": _hook_auth("new-secret")})
    started, release = tunnel_providers.hold(moved.unique_id)
    applying = asyncio.create_task(tunnel_registry.register_many(_config_set(moved)))
    try:
        await asyncio.wait_for(started.wait(), timeout=3)

        assert await _path_answer(tunnel_registry, "hook") == "unregistered"
        assert await _path_answer(tunnel_registry, "moved") == "unregistered"
    finally:
        release.set()
        await applying

    assert await _path_answer(tunnel_registry, "hook") == "unregistered"
    assert await _path_answer(tunnel_registry, "moved") == "new-secret"


async def test_an_auth_rotation_applies_while_another_configs_tunnel_is_still_starting(
    tunnel_registry, tunnel_providers
):
    """One organization's slow tunnel start must not keep another organization's rotated
    secret accepted until the start finishes."""
    rotated = _hook("rotated", "old-secret", public_id=OTHER_TRIGGER_ID, org_id=2)
    await tunnel_registry.register_many(_config_set(rotated))
    starting = _hook("starting")
    started, release = tunnel_providers.hold(starting.unique_id)
    applying = asyncio.create_task(
        tunnel_registry.register_many(
            # The start comes first in the set, ahead of the rotation.
            _config_set(starting, rotated.model_copy(update={"auth": _hook_auth("new-secret")}))
        )
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=3)

        assert await _path_answer(tunnel_registry, "rotated", OTHER_TRIGGER_ID) == "new-secret"
    finally:
        release.set()
        await applying

    assert await _path_answer(tunnel_registry, "rotated", OTHER_TRIGGER_ID) == "new-secret"
    assert await _path_answer(tunnel_registry, "starting") == "secret"


async def test_clearing_the_legacy_route_ends_the_old_url_without_restarting_the_tunnel(
    tunnel_registry, tunnel_providers
):
    """Stopping a trigger's old URL is a routing change: its tunnel keeps running."""
    hook = _hook("hook", legacy_path_route=True)
    await tunnel_registry.register_many(_config_set(hook))
    _, before = await tunnel_registry.resolve_by_path("hook")

    await tunnel_registry.register_many(
        _config_set(hook.model_copy(update={"legacy_path_route": False}))
    )

    assert before.unique_id == hook.unique_id
    with pytest.raises(UnregisteredWebhookPathError):
        await tunnel_registry.resolve_by_path("hook")
    assert await _path_answer(tunnel_registry, "hook") == "secret"
    assert tunnel_providers.starts[hook.unique_id] == 1
    assert tunnel_providers.disconnects[hook.unique_id] == 0


async def test_a_failed_legacy_config_makes_both_its_urls_unavailable_and_no_other_triggers(
    tunnel_registry, tunnel_providers
):
    failed = _hook("hook", legacy_path_route=True)
    tunnel_providers.fail(failed.unique_id)
    with pytest.raises(ConfigsFailedToRegisterError):
        await tunnel_registry.register_many(_config_set(failed))

    assert await _path_answer(tunnel_registry, "hook") == "unavailable"
    with pytest.raises(UnavailableWebhookPathError):
        await tunnel_registry.resolve_by_path("hook")
    # Another trigger's id with the same path is not this webhook: it is unknown.
    assert await _path_answer(tunnel_registry, "hook", OTHER_TRIGGER_ID) == "unregistered"


async def test_a_new_public_id_on_the_same_config_moves_its_url_without_restarting_the_tunnel(
    tunnel_registry, tunnel_providers
):
    """A trigger deleted and created again with the same path keeps its config id but has a
    new public id: only the URL that reaches it changes, so its tunnel keeps running."""
    hook = _hook("hook")
    await tunnel_registry.register_many(_config_set(hook))

    await tunnel_registry.register_many(
        _config_set(hook.model_copy(update={"public_id": OTHER_TRIGGER_ID}))
    )

    assert await _path_answer(tunnel_registry, "hook") == "unregistered"
    assert await _path_answer(tunnel_registry, "hook", OTHER_TRIGGER_ID) == "secret"
    assert tunnel_providers.starts[hook.unique_id] == 1
    assert tunnel_providers.disconnects[hook.unique_id] == 0


async def test_a_config_left_out_of_the_set_closes_its_tunnel_and_answers_again_once_back(
    tunnel_registry, tunnel_providers
):
    """Django switches a trigger offline by leaving its config out of the set: both of its
    URLs must answer as unknown (404) and its tunnel must close; sent again, the same public
    id and path are served again, on a newly started tunnel."""
    hook = _hook("hook", legacy_path_route=True)
    other = _hook("other", "other-secret", public_id=OTHER_TRIGGER_ID)
    await tunnel_registry.register_many(_config_set(hook, other))

    await tunnel_registry.register_many(_config_set(other))

    assert await _path_answer(tunnel_registry, "hook") == "unregistered"
    with pytest.raises(UnregisteredWebhookPathError):
        await tunnel_registry.resolve_by_path("hook")
    assert tunnel_providers.disconnects[hook.unique_id] == 1
    assert await _path_answer(tunnel_registry, "other", OTHER_TRIGGER_ID) == "other-secret"

    await tunnel_registry.register_many(_config_set(hook, other))

    assert await _path_answer(tunnel_registry, "hook") == "secret"
    _, legacy_config = await tunnel_registry.resolve_by_path("hook")
    assert legacy_config.unique_id == hook.unique_id
    assert tunnel_providers.starts[hook.unique_id] == 2
