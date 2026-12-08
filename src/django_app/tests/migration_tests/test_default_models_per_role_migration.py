"""DefaultModels gets one default per role without losing the agent defaults.

ai_models 0011 adds the Flow Assistant, Classification Decision Table and embedding
defaults, starts the first two on the agent default and drops the project manager and
memory defaults. The embedding default starts empty: the memory embedding default is not
carried over. Migrating back keeps the agent defaults; the dropped defaults come back empty.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("ai_models", "0010_llmconfig_input_cost_cached_tokens_help_text")]
# Stops at 0011: the later removal of the agent function calling default would hide
# whether 0011 kept it.
AFTER = [("ai_models", "0011_default_models_per_role")]


def _migrate_to(targets):
    MigrationExecutor(connection).migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _migrate_before():
    return _migrate_to(BEFORE)


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())
    return MigrationExecutor(connection).loader.project_state().apps


def _seed(old_apps) -> dict:
    organization_model = old_apps.get_model("rbac", "Organization")
    llm_config_model = old_apps.get_model("ai_models", "LLMConfig")
    default_models_model = old_apps.get_model("ai_models", "DefaultModels")
    acme = organization_model.objects.create(name="Roles Acme")
    beta = organization_model.objects.create(name="Roles Beta")
    agent_llm = llm_config_model.objects.create(org=acme, custom_name="Agent")
    fcm_llm = llm_config_model.objects.create(org=acme, custom_name="Function calling")
    other_llm = llm_config_model.objects.create(org=acme, custom_name="Memory")
    memory_embedding = old_apps.get_model("ai_models", "EmbeddingConfig").objects.create(
        org=acme, custom_name="Memory embedding"
    )
    with_agent_default = default_models_model.objects.create(
        org=acme,
        agent_llm_config=agent_llm,
        agent_fcm_llm_config=fcm_llm,
        project_manager_llm_config=other_llm,
        memory_llm_config=other_llm,
        memory_embedding_config=memory_embedding,
    )
    without_agent_default = default_models_model.objects.create(
        org=beta, memory_embedding_config=memory_embedding
    )
    return {
        "agent_llm": agent_llm.pk,
        "fcm_llm": fcm_llm.pk,
        "with_agent_default": with_agent_default.pk,
        "without_agent_default": without_agent_default.pk,
    }


def _defaults(state_apps, pk: int, field_names: tuple[str, ...]) -> dict:
    row = state_apps.get_model("ai_models", "DefaultModels").objects.get(pk=pk)
    return {field_name: getattr(row, f"{field_name}_id") for field_name in field_names}


NEW_FIELDS = (
    "agent_llm_config",
    "agent_fcm_llm_config",
    "flow_assistant_llm_config",
    "cdt_llm_config",
    "embedding_config",
)
OLD_FIELDS = (
    "agent_llm_config",
    "agent_fcm_llm_config",
    "project_manager_llm_config",
    "memory_llm_config",
    "memory_embedding_config",
)


@pytest.mark.django_db(transaction=True)
def test_new_llm_roles_start_on_the_agent_default_and_embedding_starts_empty():
    try:
        seeded = _seed(_migrate_before())

        new_apps = _migrate_to(AFTER)

        assert _defaults(new_apps, seeded["with_agent_default"], NEW_FIELDS) == {
            "agent_llm_config": seeded["agent_llm"],
            "agent_fcm_llm_config": seeded["fcm_llm"],
            "flow_assistant_llm_config": seeded["agent_llm"],
            "cdt_llm_config": seeded["agent_llm"],
            "embedding_config": None,
        }
        assert _defaults(new_apps, seeded["without_agent_default"], NEW_FIELDS) == dict.fromkeys(
            NEW_FIELDS
        )

        old_apps = _migrate_before()

        assert _defaults(old_apps, seeded["with_agent_default"], OLD_FIELDS) == {
            "agent_llm_config": seeded["agent_llm"],
            "agent_fcm_llm_config": seeded["fcm_llm"],
            "project_manager_llm_config": None,
            "memory_llm_config": None,
            "memory_embedding_config": None,
        }
    finally:
        _migrate_to_leaves()
