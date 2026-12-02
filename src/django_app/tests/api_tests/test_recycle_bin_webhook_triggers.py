"""Webhook triggers: bin, tunnels follow the trigger, a taken path comes back with -N."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from tables.models import (
    Graph,
    DirectWebhookConfig,
    PythonCode,
    TelegramTriggerNode,
    RealtimeChannel,
    Secret,
    TwilioChannel,
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerNode,
)
from tables.services.recycle_bin.restore_service import RestoreService
from tables.services.secrets.secret_service import secret_service
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.services.webhook_trigger_service import WebhookTriggerService
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

TRIGGERS_URL = "/api/webhook-triggers/"
REGISTER = "tables.signals.webhook_signals.WebhookTriggerService.register_webhooks"


def _trigger(org, path="orders"):
    trigger = WebhookTrigger.objects.create(org=org, path=path, provider_type="direct")
    DirectWebhookConfig.objects.create(trigger=trigger)
    return trigger


def test_binning_and_restoring_re_registers_the_tunnels(
    acme_admin_client, acme, django_capture_on_commit_callbacks
):
    with patch(REGISTER, return_value=True):
        trigger = _trigger(acme)
    with patch(REGISTER, return_value=True) as register:
        with django_capture_on_commit_callbacks(execute=True):
            assert acme_admin_client.delete(f"{TRIGGERS_URL}{trigger.pk}/").status_code == 204
        assert register.called
        assert not DirectWebhookConfig.objects.filter(trigger_id=trigger.pk).exists()
        assert trigger.__class__.all_objects.get(pk=trigger.pk).get_active_config() is None

        register.reset_mock()
        with django_capture_on_commit_callbacks(execute=True):
            assert acme_admin_client.post(f"{TRIGGERS_URL}{trigger.pk}/restore/").status_code == 200
        assert register.called
        assert DirectWebhookConfig.objects.filter(trigger_id=trigger.pk).exists()


def _restore_after(acme_admin_client, trigger, take_path):
    """Bin `trigger`, let `take_path` create a live trigger meanwhile, restore it."""
    with patch(REGISTER, return_value=True):
        acme_admin_client.delete(f"{TRIGGERS_URL}{trigger.pk}/")
        taker = take_path()
        restored = acme_admin_client.post(f"{TRIGGERS_URL}{trigger.pk}/restore/").json()
    trigger.refresh_from_db()
    taker.refresh_from_db()
    return restored, taker


@pytest.mark.parametrize("legacy", [False, True], ids=["new", "legacy"])
def test_a_path_its_own_org_took_comes_back_with_a_dash_number_and_without_the_old_url(
    acme_admin_client, acme, legacy
):
    with patch(REGISTER, return_value=True):
        trigger = _trigger(acme)
    WebhookTrigger.objects.filter(pk=trigger.pk).update(legacy_path_route=legacy)
    original_public_id = trigger.public_id

    restored, _ = _restore_after(acme_admin_client, trigger, lambda: _trigger(acme))

    assert restored == {
        "id": trigger.pk,
        "name": "orders-2",
        "renamed_from": "orders",
        "links_restored": True,
    }
    assert trigger.legacy_path_route is False
    # Renamed by the restore, it is still the same trigger with the same URL id.
    assert trigger.public_id == original_public_id


def test_a_path_another_org_took_comes_back_unchanged_with_the_old_url(
    acme_admin_client, acme, beta
):
    with patch(REGISTER, return_value=True):
        trigger = _trigger(acme)
    WebhookTrigger.objects.filter(pk=trigger.pk).update(legacy_path_route=True)
    original_public_id = trigger.public_id

    restored, taker = _restore_after(acme_admin_client, trigger, lambda: _trigger(beta))

    assert (restored["name"], restored["renamed_from"]) == ("orders", None)
    assert (trigger.active, trigger.path, trigger.legacy_path_route) == (True, "orders", True)
    assert trigger.public_id == original_public_id
    assert taker.public_id != original_public_id


def test_a_legacy_trigger_comes_back_without_the_old_url_another_legacy_trigger_answers_on(
    acme_admin_client, acme, beta
):
    """Possible because paths were unique among live triggers only: another org's
    trigger took the path while this one was binned, before the upgrade."""
    with patch(REGISTER, return_value=True):
        trigger = _trigger(acme)
    WebhookTrigger.objects.filter(pk=trigger.pk).update(legacy_path_route=True)

    def take_old_url():
        taker = _trigger(beta)
        WebhookTrigger.objects.filter(pk=taker.pk).update(legacy_path_route=True)
        return taker

    restored, taker = _restore_after(acme_admin_client, trigger, take_old_url)

    assert (restored["name"], restored["renamed_from"]) == ("orders", None)
    assert (trigger.active, trigger.path, trigger.legacy_path_route) == (True, "orders", False)
    assert taker.legacy_path_route is True


def test_a_twilio_channel_keeps_its_trigger_through_bin_and_restore_and_loses_it_on_purge(acme):
    with patch(REGISTER, return_value=True):
        trigger = WebhookTrigger.objects.create(org=acme, path="calls", provider_type="ngrok")
        channel = RealtimeChannel.objects.create(org=acme, name="Line")
        twilio = TwilioChannel.objects.create(
            channel=channel, account_sid="AC1", webhook_trigger=trigger
        )

        trigger.delete()
        twilio.refresh_from_db()
        assert twilio.webhook_trigger_id == trigger.pk
        assert twilio.validate_provider() == "No webhook trigger configured for this channel"

        RestoreService.restore(WebhookTrigger.all_objects.get(pk=trigger.pk))
        twilio.refresh_from_db()
        assert twilio.webhook_trigger_id == trigger.pk

        trigger.delete()
        WebhookTrigger.all_objects.get(pk=trigger.pk).purge()
        twilio.refresh_from_db()
        assert twilio.webhook_trigger_id is None


def test_a_telegram_node_on_a_binned_trigger_isnt_registered(acme):
    with patch(REGISTER, return_value=True):
        trigger = WebhookTrigger.objects.create(org=acme, path="bot", provider_type="ngrok")
        trigger.delete()
    node = SimpleNamespace(
        pk=1,
        telegram_bot_api_key_secret_id=1,
        telegram_bot_api_key_secret=SimpleNamespace(active=True),
        webhook_trigger=WebhookTrigger.all_objects.get(pk=trigger.pk),
    )
    # The service is a singleton: call the method on a stand-in instead of building one.
    service = SimpleNamespace(webhook_trigger_service=Mock())

    assert TelegramTriggerService.register_telegram_trigger(service, node) is None
    service.webhook_trigger_service.wait_for_tunnel_url_for_trigger.assert_not_called()


def _routed_nodes(path, config_id):
    """The flow nodes a call to `path` starts (the query handle_webhook_trigger runs)."""
    # get_trigger_filters doesn't use the (singleton) service's state.
    filters = WebhookTriggerService.get_trigger_filters(None, path, config_id)
    return set(WebhookTriggerNode.objects.filter(**filters).values_list("pk", flat=True))


def _node(org, trigger, name):
    graph = Graph.objects.create(org=org, name=f"Flow {name}")
    return WebhookTriggerNode.objects.create(
        graph=graph,
        node_name=name,
        python_code=PythonCode.objects.create(code="def main(): pass"),
        webhook_trigger=trigger,
    )


def test_a_binned_trigger_starts_no_flow_once_its_path_is_reused(acme, beta):
    with patch(REGISTER, return_value=True):
        binned = _trigger(acme)
        binned_node = _node(acme, binned, "old")
        binned.delete()
        reused = _trigger(beta)
        reused_node = _node(beta, reused, "new")

    routed = _routed_nodes("orders", f"direct:{beta.pk}:orders")

    assert binned_node.pk not in routed
    assert routed == {reused_node.pk}


def test_a_binned_trigger_starts_no_flow_after_its_org_makes_a_new_one(acme):
    with patch(REGISTER, return_value=True):
        binned = _trigger(acme)
        binned_node = _node(acme, binned, "old")
        binned.delete()
        new_node = _node(acme, _trigger(acme), "new")

    # The binned node shares the org and path, so equality also shows it is left out.
    assert _routed_nodes("orders", f"direct:{acme.pk}:orders") == {new_node.pk}


def test_restoring_a_trigger_registers_its_telegram_bots_again(
    acme, mock_telegram_service, django_capture_on_commit_callbacks
):
    with patch(REGISTER, return_value=True):
        trigger = WebhookTrigger.objects.create(org=acme, path="bot", provider_type="ngrok")
        graph = Graph.objects.create(org=acme, name="Telegram flow")
        node = TelegramTriggerNode.objects.create(graph=graph, node_name="bot", webhook_trigger=trigger)
        trigger.delete()
        mock_telegram_service.reset_mock()

        with django_capture_on_commit_callbacks(execute=True):
            RestoreService.restore(WebhookTrigger.all_objects.get(pk=trigger.pk))

    mock_telegram_service.assert_called_once()
    assert mock_telegram_service.call_args.kwargs["telegram_trigger_instance"].pk == node.pk


def test_binning_restoring_and_purging_a_tunnel_secret_re_pushes_the_registry(
    acme, django_capture_on_commit_callbacks
):
    with patch(REGISTER, return_value=True):
        trigger = _trigger(acme, path="signed")
        secret = secret_service.create(text="x" * 40, org=acme, name="HOOK_KEY")
        WebhookTriggerAuth.objects.create(trigger=trigger, kind="webhook", secret=secret)
        unused = secret_service.create(text="y" * 40, org=acme, name="UNUSED")

    for action in (
        lambda: secret.delete(),
        lambda: RestoreService.restore(Secret.all_objects.get(pk=secret.pk)),
        lambda: (secret.delete(), Secret.all_objects.get(pk=secret.pk).purge()),
    ):
        with patch(REGISTER, return_value=True) as register:
            with django_capture_on_commit_callbacks(execute=True):
                action()
        assert register.called

    with patch(REGISTER, return_value=True) as register:
        with django_capture_on_commit_callbacks(execute=True):
            unused.delete()
    assert not register.called


def _bin_details(acme_admin_client, url):
    entry = acme_admin_client.get(f"{url}recycle-bin/").json()["results"][0]
    return {detail["label"]: detail for detail in entry["details"]}


def test_a_binned_trigger_says_what_still_uses_it(acme_admin_client, acme):
    with patch(REGISTER, return_value=True):
        trigger = _trigger(acme, path="calls")
        _node(acme, trigger, "hook")
        channel = RealtimeChannel.objects.create(org=acme, name="Line")
        TwilioChannel.objects.create(channel=channel, account_sid="AC1", webhook_trigger=trigger)
        unused = _trigger(acme, path="spare")
        acme_admin_client.delete(f"{TRIGGERS_URL}{trigger.pk}/")
        acme_admin_client.delete(f"{TRIGGERS_URL}{unused.pk}/")

        entries = acme_admin_client.get(f"{TRIGGERS_URL}recycle-bin/").json()["results"]

    used_by = {entry["name"]: _labels(entry)["Used by"]["value"] for entry in entries}
    assert used_by == {"calls": "1 flow, 1 voice channel", "spare": None}


def test_a_binned_trigger_shows_its_auth_type(acme_admin_client, acme):
    with patch(REGISTER, return_value=True):
        signed = _trigger(acme, path="signed")
        WebhookTriggerAuth.objects.create(trigger=signed, kind="telegram")
        plain = _trigger(acme, path="plain")
        acme_admin_client.delete(f"{TRIGGERS_URL}{signed.pk}/")
        acme_admin_client.delete(f"{TRIGGERS_URL}{plain.pk}/")

        entries = acme_admin_client.get(f"{TRIGGERS_URL}recycle-bin/").json()["results"]

    auth = {entry["name"]: _labels(entry)["Auth"]["value"] for entry in entries}
    assert auth == {"signed": "Telegram", "plain": None}


def test_a_binned_channel_warns_when_its_trigger_is_binned_too(acme_admin_client, acme):
    with patch(REGISTER, return_value=True):
        trigger = WebhookTrigger.objects.create(org=acme, path="calls", provider_type="ngrok")
        channel = RealtimeChannel.objects.create(org=acme, name="Line")
        TwilioChannel.objects.create(channel=channel, account_sid="AC1", webhook_trigger=trigger)
        channel.delete()
        trigger.delete()

        warning = _bin_details(acme_admin_client, "/api/realtime-channels/")["Comes back"]

    assert warning["format"] == "notice"
    assert 'until its webhook trigger "calls" is restored' in warning["value"]


def test_a_binned_flow_warns_when_its_trigger_node_points_at_a_binned_trigger(acme_admin_client, acme):
    with patch(REGISTER, return_value=True):
        trigger = _trigger(acme, path="hook")
        node = _node(acme, trigger, "hook")
        node.graph.delete()
        trigger.delete()

        warning = _bin_details(acme_admin_client, "/api/graphs/")["Comes back"]

    assert warning["format"] == "notice"
    assert 'Its webhook trigger "hook" is in the recycle bin' in warning["value"]


def _labels(entry):
    return {detail["label"]: detail for detail in entry["details"]}
