"""The voice models move from tables to the realtime app without touching a row.

realtime 0001, tables 0318 and the matching storage_credentials / agents migrations change
migration state only: the tables keep their names, so every id and every foreign key stays
as it is. realtime 0002 relabels the content types in place, so last-edit records and the
recycle bin's "Deleted by" line, which point at a content type id, still find their rows.
Migrating back reverses the relabel.
"""

from datetime import UTC, datetime

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from tables.services.recycle_bin.authorship import (
    DELETED_BY_LABEL,
    BinEntryAuthorship,
    authorship_details,
)

BEFORE = [
    ("tables", "0317_remove_deprecated_realtime_models"),
    ("realtime", None),
]
MOVE_CONTENT_TYPES = ("realtime", "0002_move_content_types_from_tables")
EDITED_AT = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
BINNED_AT = datetime(2026, 6, 7, 8, 9, 10, tzinfo=UTC)

MOVED_MODEL_NAMES = (
    "openairealtimeconfig",
    "elevenlabsrealtimeconfig",
    "geminirealtimeconfig",
    "realtimeagentdefinition",
    "realtimeagentchat",
    "realtimesessionitem",
    "conversationrecording",
    "realtimechannel",
    "twiliochannel",
)


def _applied_state_apps():
    """The model state of exactly the migrations now applied, in every app."""
    loader = MigrationExecutor(connection).loader
    applied = [key for key in loader.applied_migrations if key in loader.graph.nodes]
    return loader.project_state(applied).apps


def _migrate_before():
    MigrationExecutor(connection).migrate(BEFORE)
    return _applied_state_apps()


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _seed(old_apps) -> dict:
    def model(name):
        return old_apps.get_model("tables", name)._base_manager

    organization = old_apps.get_model("rbac", "Organization")._base_manager.create(name="Voice move")
    editor = old_apps.get_model("tables", "User")._base_manager.create(
        email="voice-editor@migration.test", password="!"
    )
    secret = model("Secret").create(org=organization, name="VOICE_KEY", value="encrypted")
    openai_config = model("OpenAIRealtimeConfig").create(
        org=organization, custom_name="Move OpenAI", api_key_secret=secret
    )
    elevenlabs_config = model("ElevenLabsRealtimeConfig").create(
        org=organization, custom_name="Move ElevenLabs", api_key_secret=secret
    )
    gemini_config = model("GeminiRealtimeConfig").create(
        org=organization, custom_name="Move Gemini", api_key_secret=secret
    )
    agent = old_apps.get_model("agents", "AgentDefinition")._base_manager.create(
        org=organization, name="Voice agent"
    )
    agent_definition = model("RealtimeAgentDefinition").create(
        agent_definition=agent, openai_config=openai_config, wake_word="hey"
    )
    chat = model("RealtimeAgentChat").create(
        rt_agent_definition=agent_definition, connection_key="move-connection", openai_config=openai_config
    )
    session_item = model("RealtimeSessionItem").create(
        org=organization, connection_key="move-connection", data={"type": "message"}
    )
    recording = model("ConversationRecording").create(
        rt_agent_chat=chat, file="recordings/2026/05/06/move.wav", recording_type="inbound"
    )
    # Binned with its Twilio settings, the way a channel delete leaves them.
    channel = model("RealtimeChannel").create(
        org=organization,
        name="Binned line",
        realtime_agent_definition=agent_definition,
        active=False,
        soft_deleted_at=BINNED_AT,
    )
    twilio = model("TwilioChannel").create(
        channel=channel,
        account_sid="AC-move",
        auth_token_secret=secret,
        phone_number="+15551234567",
        active=False,
        soft_deleted_at=BINNED_AT,
    )

    content_type_model = old_apps.get_model("contenttypes", "ContentType")._base_manager
    content_type_ids = {
        model_name: content_type_model.get_or_create(app_label="tables", model=model_name)[0].pk
        for model_name in MOVED_MODEL_NAMES
    }
    last_edit_model = old_apps.get_model("rbac", "ResourceLastEdit")._base_manager
    last_edit_model.create(
        content_type_id=content_type_ids["openairealtimeconfig"],
        object_id=openai_config.pk,
        edited_by=editor,
        edited_at=EDITED_AT,
    )
    # The deletion record the bin reads its "Deleted by" line from.
    last_edit_model.create(
        content_type_id=content_type_ids["realtimechannel"],
        object_id=channel.pk,
        edited_by=editor,
        edited_at=BINNED_AT,
    )
    return {
        "organization": organization.pk,
        "editor": editor.pk,
        "secret": secret.pk,
        "openai_config": openai_config.pk,
        "elevenlabs_config": elevenlabs_config.pk,
        "gemini_config": gemini_config.pk,
        "agent": agent.pk,
        "agent_definition": agent_definition.pk,
        "chat": chat.pk,
        "session_item": session_item.pk,
        "recording": recording.pk,
        "channel": channel.pk,
        "channel_token": channel.token,
        "twilio": twilio.pk,
        "content_type_ids": content_type_ids,
    }


def _content_types(state_apps) -> dict[str, list[tuple[int, str]]]:
    rows = state_apps.get_model("contenttypes", "ContentType")._base_manager.filter(
        model__in=MOVED_MODEL_NAMES
    )
    return {
        model_name: list(rows.filter(model=model_name).values_list("pk", "app_label"))
        for model_name in MOVED_MODEL_NAMES
    }


@pytest.mark.django_db(transaction=True)
def test_voice_models_keep_their_rows_and_content_types_across_the_move():
    try:
        graph_nodes = MigrationExecutor(connection).loader.graph.nodes
        assert MOVE_CONTENT_TYPES in graph_nodes, "the realtime app's content-type move is missing"

        seeded = _seed(_migrate_before())

        _migrate_to_leaves()
        ContentType.objects.clear_cache()

        from realtime.models import (
            ConversationRecording,
            ElevenLabsRealtimeConfig,
            GeminiRealtimeConfig,
            OpenAIRealtimeConfig,
            RealtimeAgentChat,
            RealtimeAgentDefinition,
            RealtimeChannel,
            RealtimeSessionItem,
            TwilioChannel,
        )

        assert _content_types(_applied_state_apps()) == {
            model_name: [(content_type_id, "realtime")]
            for model_name, content_type_id in seeded["content_type_ids"].items()
        }

        openai_config = OpenAIRealtimeConfig.objects.get(pk=seeded["openai_config"])
        assert (openai_config.org_id, openai_config.custom_name, openai_config.api_key_secret_id) == (
            seeded["organization"],
            "Move OpenAI",
            seeded["secret"],
        )
        elevenlabs_config = ElevenLabsRealtimeConfig.objects.get(pk=seeded["elevenlabs_config"])
        assert (elevenlabs_config.custom_name, elevenlabs_config.api_key_secret_id) == (
            "Move ElevenLabs",
            seeded["secret"],
        )
        gemini_config = GeminiRealtimeConfig.objects.get(pk=seeded["gemini_config"])
        assert (gemini_config.custom_name, gemini_config.api_key_secret_id) == ("Move Gemini", seeded["secret"])
        agent_definition = RealtimeAgentDefinition.objects.get(pk=seeded["agent_definition"])
        assert (agent_definition.agent_definition_id, agent_definition.openai_config_id) == (
            seeded["agent"],
            seeded["openai_config"],
        )
        chat = RealtimeAgentChat.objects.get(pk=seeded["chat"])
        assert (chat.rt_agent_definition_id, chat.openai_config_id, chat.connection_key) == (
            seeded["agent_definition"],
            seeded["openai_config"],
            "move-connection",
        )
        session_item = RealtimeSessionItem.objects.get(pk=seeded["session_item"])
        assert (session_item.org_id, session_item.data) == (seeded["organization"], {"type": "message"})
        recording = ConversationRecording.objects.get(pk=seeded["recording"])
        assert (recording.rt_agent_chat_id, recording.file.name) == (
            seeded["chat"],
            "recordings/2026/05/06/move.wav",
        )

        # Still in the bin, not among the live channels.
        assert not RealtimeChannel.objects.filter(pk=seeded["channel"]).exists()
        channel = RealtimeChannel.deleted_objects.get(pk=seeded["channel"])
        assert (channel.token, channel.realtime_agent_definition_id, channel.soft_deleted_at) == (
            seeded["channel_token"],
            seeded["agent_definition"],
            BINNED_AT,
        )
        twilio = TwilioChannel.deleted_objects.get(pk=seeded["twilio"])
        assert (twilio.channel_id, twilio.auth_token_secret_id, twilio.phone_number) == (
            seeded["channel"],
            seeded["secret"],
            "+15551234567",
        )

        last_edit = openai_config.last_edits.get()
        assert (last_edit.edited_by_id, last_edit.edited_at) == (seeded["editor"], EDITED_AT)

        details = authorship_details(
            RealtimeChannel,
            {seeded["channel"]: BinEntryAuthorship(author_id=None, deleted_at=BINNED_AT)},
            None,
        )
        deleted_by = next(line for line in details[seeded["channel"]] if line.label == DELETED_BY_LABEL)
        assert deleted_by.value["id"] == seeded["editor"]

        reverted_apps = _migrate_before()
        assert _content_types(reverted_apps) == {
            model_name: [(content_type_id, "tables")]
            for model_name, content_type_id in seeded["content_type_ids"].items()
        }
        assert (
            reverted_apps.get_model("tables", "OpenAIRealtimeConfig")
            ._base_manager.filter(pk=seeded["openai_config"])
            .exists()
        )
    finally:
        ContentType.objects.clear_cache()
        _migrate_to_leaves()
