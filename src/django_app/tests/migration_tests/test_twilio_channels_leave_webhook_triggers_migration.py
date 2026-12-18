"""tables 0310 detaches Twilio channels from webhook triggers.

A channel whose trigger was stopped (offline or binned) is switched off, since it
used to refuse calls through that trigger. Triggers that only existed for Twilio go,
with their auth and last-edit rows; a trigger a flow node uses stays. Going back
restores the column empty and does not bring the deleted triggers back.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [("tables", "0309_remove_webhook_provider")]
AFTER = [("tables", "0310_twilio_channels_leave_webhook_triggers")]
# Where the line of these migrations and the machine file access line split. Migrating
# to a target unapplies only its descendants, so the other line, which drops the node
# storage flags BEFORE's models still have, is stepped back first while it is applied.
LINES_SPLIT = [("tables", "0307_merge_20261202_1129")]


def _migrate(targets):
    if targets == BEFORE and "storage_grant_read" not in _columns("tables_webhooktriggernode"):
        MigrationExecutor(connection).migrate(LINES_SPLIT)
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _columns(table: str) -> set[str]:
    with connection.cursor() as cursor:
        return {
            column.name for column in connection.introspection.get_table_description(cursor, table)
        }


def _binned() -> dict:
    return {"active": False, "soft_deleted_at": timezone.now()}


class _OldSchema:
    """Creates rows through the models as they were before 0310."""

    def __init__(self, apps, org_name: str):
        self.apps = apps
        self.org = apps.get_model("rbac", "Organization")._base_manager.create(name=org_name)
        self.trigger_model = apps.get_model("tables", "WebhookTrigger")
        self.auth_model = apps.get_model("tables", "WebhookTriggerAuth")
        self.realtime_channel_model = apps.get_model("tables", "RealtimeChannel")
        self.twilio_channel_model = apps.get_model("tables", "TwilioChannel")
        self.graph = apps.get_model("tables", "Graph")._base_manager.create(
            name="flow", org=self.org
        )

    def trigger(self, path: str, *, auth_kind: str | None = None, **fields):
        trigger = self.trigger_model._base_manager.create(org=self.org, path=path, **fields)
        if auth_kind is not None:
            self.auth_model._base_manager.create(trigger=trigger, kind=auth_kind)
        return trigger

    def channel(self, name: str, *, trigger=None, binned: bool = False, **fields):
        bin_fields = _binned() if binned else {}
        realtime_channel = self.realtime_channel_model._base_manager.create(
            org=self.org, name=name, **bin_fields, **fields
        )
        self.twilio_channel_model._base_manager.create(
            channel=realtime_channel, account_sid="AC" + "0" * 32, webhook_trigger=trigger,
            **bin_fields,
        )
        return realtime_channel

    def webhook_trigger_node(self, trigger, **fields):
        python_code = self.apps.get_model("tables", "PythonCode")._base_manager.create(
            code="x", entrypoint="main"
        )
        self.apps.get_model("tables", "WebhookTriggerNode")._base_manager.create(
            graph=self.graph, node_name="webhook", python_code=python_code,
            webhook_trigger=trigger, **fields,
        )

    def telegram_trigger_node(self, trigger, **fields):
        self.apps.get_model("tables", "TelegramTriggerNode")._base_manager.create(
            graph=self.graph, node_name="telegram", webhook_trigger=trigger, **fields
        )

    def last_edit(self, resource, model="webhooktrigger"):
        content_type, _ = self.apps.get_model(
            "contenttypes", "ContentType"
        )._base_manager.get_or_create(app_label="tables", model=model)
        self.apps.get_model("rbac", "ResourceLastEdit")._base_manager.create(
            content_type=content_type, object_id=resource.pk, edited_at=timezone.now()
        )


@pytest.mark.django_db(transaction=True)
def test_a_channel_whose_trigger_was_stopped_is_switched_off():
    try:
        old = _OldSchema(_migrate(BEFORE), "stopped-triggers")
        old.channel("online", trigger=old.trigger("online"))
        old.channel("offline", trigger=old.trigger("offline", is_enabled=False))
        old.channel("binned-trig", trigger=old.trigger("binned", **_binned()))
        old.channel("no-trigger")
        old.channel("already-off", trigger=old.trigger("already-off"), is_enabled=False)
        old.channel(
            "binned-chan", trigger=old.trigger("binned-chan", is_enabled=False), binned=True
        )

        new_channel_model = _migrate(AFTER).get_model("tables", "RealtimeChannel")

        assert dict(new_channel_model._base_manager.values_list("name", "is_enabled")) == {
            "online": True,
            "offline": False,
            "binned-trig": False,
            "no-trigger": True,
            "already-off": False,
            "binned-chan": False,
        }
    finally:
        _migrate_to_leaves()


@pytest.mark.django_db(transaction=True)
def test_twilio_triggers_go_and_triggers_a_node_uses_stay():
    try:
        old = _OldSchema(_migrate(BEFORE), "twilio-triggers")
        reserved = old.trigger("reserved", auth_kind="twilio")
        linked = old.trigger("linked")
        old.channel("live", trigger=linked)
        linked_binned = old.trigger("linked-binned")
        old.channel("binned", trigger=linked_binned, binned=True)
        shared = old.trigger("shared", auth_kind="webhook")
        old.channel("shared", trigger=shared)
        old.webhook_trigger_node(shared)
        node_twilio = old.trigger("node-twilio", auth_kind="twilio")
        old.telegram_trigger_node(node_twilio, **_binned())
        plain = old.trigger("plain", auth_kind="webhook")
        for trigger in (reserved, linked, linked_binned, shared, node_twilio, plain):
            old.last_edit(trigger)
        # Another resource whose id equals a deleted trigger's id keeps its last edit.
        old.last_edit(reserved, model="realtimechannel")

        new_apps = _migrate(AFTER)

        trigger_model = new_apps.get_model("tables", "WebhookTrigger")
        auth_model = new_apps.get_model("tables", "WebhookTriggerAuth")
        last_edit_model = new_apps.get_model("rbac", "ResourceLastEdit")
        assert sorted(trigger_model._base_manager.values_list("path", flat=True)) == [
            "node-twilio",
            "plain",
            "shared",
        ]
        assert sorted(auth_model._base_manager.values_list("trigger__path", "kind")) == [
            ("plain", "webhook"),
            ("shared", "webhook"),
        ]
        last_edit_object_ids = set(
            last_edit_model._base_manager.filter(
                content_type__app_label="tables", content_type__model="webhooktrigger"
            ).values_list("object_id", flat=True)
        )
        assert last_edit_object_ids == {node_twilio.pk, plain.pk, shared.pk}
        assert last_edit_model._base_manager.filter(
            content_type__app_label="tables",
            content_type__model="realtimechannel",
            object_id=reserved.pk,
        ).exists()
    finally:
        _migrate_to_leaves()


@pytest.mark.django_db(transaction=True)
def test_going_back_restores_an_empty_link_and_no_trigger():
    try:
        old = _OldSchema(_migrate(BEFORE), "going-back")
        old.channel("offline", trigger=old.trigger("linked", is_enabled=False))
        _migrate(AFTER)

        old_apps = _migrate(BEFORE)

        assert "webhook_trigger_id" in _columns("twilio_channel")
        old_twilio_model = old_apps.get_model("tables", "TwilioChannel")
        assert set(old_twilio_model._base_manager.values_list("webhook_trigger_id", flat=True)) == {
            None
        }
        trigger_model = old_apps.get_model("tables", "WebhookTrigger")
        assert not trigger_model._base_manager.filter(path="linked").exists()
        channel_model = old_apps.get_model("tables", "RealtimeChannel")
        assert channel_model._base_manager.get(name="offline").is_enabled is False
    finally:
        _migrate_to_leaves()
