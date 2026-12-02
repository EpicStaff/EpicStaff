"""`TriggerRegistry`: serving exactly Django's last config set, and routing a path to it."""

import pytest
from loguru import logger
from src.shared.models import WebhookTriggerAuthData, WebhookTriggerConfigData
from transport_secrets import seal, sealing_cryptographer
from trigger_sets import serve

from app.services.trigger_registry import UnregisteredWebhookPathError

TRIGGER_ID = "3f6c1a9e0b2d4c8e9a7f5b1d2e3c4a6b"
OTHER_TRIGGER_ID = "9d8e7f6a5b4c4d2e8f0a9b8c7d6e5f4a"

UNREGISTERED = "unregistered"


def _hook_auth(secret: str) -> WebhookTriggerAuthData:
    return WebhookTriggerAuthData(kind="webhook", header_name="X-Key", secret=seal(secret))


def _hook(
    path: str = "hook",
    secret: str = "secret",
    public_id: str = TRIGGER_ID,
    org_id: int = 1,
    **fields,
) -> WebhookTriggerConfigData:
    return WebhookTriggerConfigData(
        path=path, org_id=org_id, public_id=public_id, auth=_hook_auth(secret), **fields
    )


def _answer(trigger_registry, url_path: str) -> str:
    """How a request to /webhooks/<url_path> is answered: the plaintext secret it is checked
    against, or UNREGISTERED."""
    try:
        _, config = trigger_registry.resolve_by_path(url_path)
    except UnregisteredWebhookPathError:
        return UNREGISTERED
    return sealing_cryptographer().decrypt(config.auth.secret)


def test_a_trigger_of_the_set_is_served_under_its_config_id(trigger_registry):
    serve(trigger_registry, _hook("orders", org_id=7))

    config_id, config = trigger_registry.resolve_by_path(f"{TRIGGER_ID}/orders")

    assert config_id == "7:orders"
    assert config.path == "orders"


def test_nothing_is_served_and_the_registry_is_unsynced_before_the_first_set(trigger_registry):
    assert not trigger_registry.has_full_config_set()
    assert _answer(trigger_registry, f"{TRIGGER_ID}/hook") == UNREGISTERED

    serve(trigger_registry)

    assert trigger_registry.has_full_config_set()


def test_a_trigger_left_out_of_the_set_answers_404_and_again_once_back(trigger_registry):
    """Django switches a trigger offline by leaving it out of the set: both of its URLs
    stop answering, and sent again, the same public id and path are served again."""
    hook = _hook("hook", legacy_path_route=True)
    other = _hook("other", "other-secret", public_id=OTHER_TRIGGER_ID)
    serve(trigger_registry, hook, other)

    serve(trigger_registry, other)

    assert _answer(trigger_registry, f"{TRIGGER_ID}/hook") == UNREGISTERED
    assert _answer(trigger_registry, "hook") == UNREGISTERED
    assert _answer(trigger_registry, f"{OTHER_TRIGGER_ID}/other") == "other-secret"

    serve(trigger_registry, hook, other)

    assert _answer(trigger_registry, f"{TRIGGER_ID}/hook") == "secret"
    assert _answer(trigger_registry, "hook") == "secret"


def test_a_rotated_secret_replaces_the_old_one(trigger_registry):
    logged: list[str] = []
    sink_id = logger.add(logged.append, format="{message}")
    try:
        serve(trigger_registry, _hook("hook", "old-secret"))

        serve(trigger_registry, _hook("hook", "new-secret"))
    finally:
        logger.remove(sink_id)

    assert _answer(trigger_registry, f"{TRIGGER_ID}/hook") == "new-secret"
    assert not any("old-secret" in line or "new-secret" in line for line in logged)


def test_a_renamed_trigger_stops_answering_on_its_old_path(trigger_registry):
    serve(trigger_registry, _hook("hook"))

    serve(trigger_registry, _hook("moved"))

    assert _answer(trigger_registry, f"{TRIGGER_ID}/hook") == UNREGISTERED
    assert _answer(trigger_registry, f"{TRIGGER_ID}/moved") == "secret"


def test_clearing_the_legacy_route_ends_the_old_url_and_keeps_the_new_one(trigger_registry):
    hook = _hook("hook", legacy_path_route=True)
    serve(trigger_registry, hook)
    assert _answer(trigger_registry, "hook") == "secret"

    serve(trigger_registry, hook.model_copy(update={"legacy_path_route": False}))

    assert _answer(trigger_registry, "hook") == UNREGISTERED
    assert _answer(trigger_registry, f"{TRIGGER_ID}/hook") == "secret"


def test_a_new_public_id_on_the_same_trigger_moves_its_url(trigger_registry):
    """A trigger deleted and created again with the same path keeps its config id but has a
    new public id: only the URL that reaches it changes."""
    hook = _hook("hook")
    serve(trigger_registry, hook)

    serve(trigger_registry, hook.model_copy(update={"public_id": OTHER_TRIGGER_ID}))

    assert _answer(trigger_registry, f"{TRIGGER_ID}/hook") == UNREGISTERED
    assert _answer(trigger_registry, f"{OTHER_TRIGGER_ID}/hook") == "secret"


@pytest.mark.parametrize(
    ("served_id", "requested_id"),
    [
        (TRIGGER_ID, TRIGGER_ID.upper()),
        (TRIGGER_ID.upper(), TRIGGER_ID),
        (TRIGGER_ID, TRIGGER_ID[:16].upper() + TRIGGER_ID[16:]),
    ],
    ids=["uppercase-in-url", "uppercase-in-config", "mixed-case-in-url"],
)
def test_the_public_id_is_matched_case_insensitively(trigger_registry, served_id, requested_id):
    serve(trigger_registry, _hook("hook", public_id=served_id))

    assert _answer(trigger_registry, f"{requested_id}/hook") == "secret"


def test_two_organizations_triggers_with_one_path_stay_apart(trigger_registry):
    serve(
        trigger_registry,
        _hook("orders", "acme-secret", org_id=1),
        _hook("orders", "beta-secret", public_id=OTHER_TRIGGER_ID, org_id=2),
    )

    assert trigger_registry.resolve_by_path(f"{TRIGGER_ID}/orders")[0] == "1:orders"
    assert trigger_registry.resolve_by_path(f"{OTHER_TRIGGER_ID}/orders")[0] == "2:orders"
    assert _answer(trigger_registry, f"{OTHER_TRIGGER_ID}/orders") == "beta-secret"
