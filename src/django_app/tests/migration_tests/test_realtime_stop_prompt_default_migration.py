"""realtime 0003 changes the stop_prompt default to null; stored wake and stop words stay.

Only new definitions start empty. An existing row's "stop" may have been chosen by the user,
so the migration must not touch it, on RealtimeAgentDefinition or on a chat's snapshot.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("realtime", "0002_move_content_types_from_tables")]
STOP_PROMPT_DEFAULT_NULL = ("realtime", "0003_stop_prompt_default_null")


def _migrate(targets):
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_existing_wake_words_and_stop_words_survive_the_default_change():
    try:
        graph_nodes = MigrationExecutor(connection).loader.graph.nodes
        assert STOP_PROMPT_DEFAULT_NULL in graph_nodes, "the stop_prompt default migration is missing"

        old_apps = _migrate(BEFORE)
        organization = old_apps.get_model("rbac", "Organization")._base_manager.create(
            name="stop-prompt-default-migration"
        )
        agent = old_apps.get_model("agents", "AgentDefinition")._base_manager.create(
            org=organization, name="Jarvis"
        )
        definition = old_apps.get_model("realtime", "RealtimeAgentDefinition")._base_manager.create(
            agent_definition=agent, wake_word="Jarvis", stop_prompt="stop"
        )
        chat = old_apps.get_model("realtime", "RealtimeAgentChat")._base_manager.create(
            rt_agent_definition=definition,
            connection_key="stop-prompt-default",
            wake_word="Jarvis",
            stop_prompt="stop",
        )

        new_apps = _migrate([STOP_PROMPT_DEFAULT_NULL])

        stored_definition = new_apps.get_model("realtime", "RealtimeAgentDefinition")._base_manager.get(
            pk=definition.pk
        )
        assert (stored_definition.wake_word, stored_definition.stop_prompt) == ("Jarvis", "stop")
        stored_chat = new_apps.get_model("realtime", "RealtimeAgentChat")._base_manager.get(pk=chat.pk)
        assert (stored_chat.wake_word, stored_chat.stop_prompt) == ("Jarvis", "stop")
    finally:
        _migrate_to_leaves()
