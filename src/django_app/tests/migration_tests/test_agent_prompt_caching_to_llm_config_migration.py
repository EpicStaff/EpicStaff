"""The agent's prompt caching switch is carried over to the LLM configs it ran with.

agents 0024 turns `parameters["cache_control"]` on for the configs an agent with the
switch on used: its own config (when it does not use the organization's default), its
fallback, and its organization's default agent config (when it does). Only where the
committed catalog offers `cache_control` for the config's model, and never over a value a
config already stores. Soft-deleted agents count like live ones. Without a usable
catalog the migration stops the upgrade rather than dropping the switch uncarried.
"""

import importlib

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [
    ("agents", "0023_agentdefinition_use_default_llm_config"),
    ("ai_models", "0014_llmconfig_cache_prices"),
]
CARRIED_OVER = [("agents", "0024_agent_prompt_caching_to_llm_config")]

CLAUDE = ("anthropic", "claude-sonnet-4-5")
BEDROCK_LLAMA = ("bedrock", "meta.llama3-3-70b-instruct-v1:0")
BEDROCK_CLAUDE = ("bedrock", "us.anthropic.claude-sonnet-4-5-20250929-v1:0")
# Litellm lists cache_control for it but does not flag it supports_prompt_caching.
BEDROCK_CLAUDE_3_5_SONNET_V1 = ("bedrock", "anthropic.claude-3-5-sonnet-20240620-v1:0")
OTHER_SETTINGS = {"max_tokens": 1024}


def _migrate(targets):
    MigrationExecutor(connection).migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _seed(state_apps) -> dict[str, int]:
    get = state_apps.get_model
    organizations = get("rbac", "Organization").objects
    acme = organizations.create(name="Caching Acme")
    beta = organizations.create(name="Caching Beta")
    configs = {}

    def config(key, org, provider_and_model=CLAUDE, parameters=OTHER_SETTINGS):
        provider_name, model_name = provider_and_model
        provider = get("ai_models", "Provider").objects.get_or_create(name=provider_name)[0]
        model = get("ai_models", "LLMModel").objects.get_or_create(
            name=model_name, llm_provider=provider, org=None, defaults={"predefined": True}
        )[0]
        configs[key] = get("ai_models", "LLMConfig").objects.create(
            org=org, custom_name=key, model=model, parameters=dict(parameters)
        )
        return configs[key]

    def agent(name, org, *, switch_on, **fields):
        get("agents", "AgentDefinition").objects.create(
            org=org, name=name, prompt_caching_enabled=switch_on, **fields
        )

    agent("own", acme, switch_on=True, llm_config=config("own", acme))
    agent(
        "with-fallback",
        acme,
        switch_on=True,
        llm_config=configs["own"],
        fallback_llm_config=config("fallback", acme),
    )
    get("ai_models", "DefaultModels").objects.create(
        org=acme, agent_llm_config=config("acme_default", acme)
    )
    agent("on-default", acme, switch_on=True, use_default_llm_config=True)
    agent(
        "soft-deleted",
        acme,
        switch_on=True,
        llm_config=config("soft_deleted", acme),
        active=False,
        soft_deleted_at=timezone.now(),
    )
    agent("on-llama", acme, switch_on=True, llm_config=config("llama", acme, BEDROCK_LLAMA))
    agent(
        "on-bedrock-claude",
        acme,
        switch_on=True,
        llm_config=config("bedrock_claude", acme, BEDROCK_CLAUDE),
        fallback_llm_config=config("claude_3_5_sonnet_v1", acme, BEDROCK_CLAUDE_3_5_SONNET_V1),
    )
    agent("switch-off", acme, switch_on=False, llm_config=config("switch_off", acme))
    agent(
        "already-set",
        acme,
        switch_on=True,
        llm_config=config("stored_false", acme, parameters={"cache_control": False}),
    )
    # Another organization whose agents on the default never had the switch on.
    get("ai_models", "DefaultModels").objects.create(
        org=beta, agent_llm_config=config("beta_default", beta)
    )
    agent("beta-on-default", beta, switch_on=False, use_default_llm_config=True)
    return {key: row.pk for key, row in configs.items()}


@pytest.mark.django_db(transaction=True)
def test_the_agent_switch_turns_prompt_caching_on_for_the_configs_it_ran_with():
    try:
        config_ids = _seed(_migrate(BEFORE))

        after = _migrate(CARRIED_OVER)

        configs = after.get_model("ai_models", "LLMConfig").objects
        stored = {key: configs.get(pk=pk).parameters for key, pk in config_ids.items()}
        caching_on = {**OTHER_SETTINGS, "cache_control": True}
        assert stored == {
            "own": caching_on,
            "fallback": caching_on,
            "acme_default": caching_on,
            "soft_deleted": caching_on,
            "bedrock_claude": caching_on,
            # The model does not take the setting: storing it would refuse every run.
            "llama": OTHER_SETTINGS,
            "claude_3_5_sonnet_v1": OTHER_SETTINGS,
            "switch_off": OTHER_SETTINGS,
            "stored_false": {"cache_control": False},
            "beta_default": OTHER_SETTINGS,
        }
    finally:
        _migrate_to_leaves()


@pytest.mark.django_db(transaction=True)
def test_a_missing_catalog_stops_the_migration(tmp_path_factory, monkeypatch):
    migration = importlib.import_module("agents.migrations.0024_agent_prompt_caching_to_llm_config")
    # Not tmp_path: tests/conftest.py makes it one shared folder other tests write a catalog to.
    monkeypatch.setattr(
        migration, "CATALOG_PATH", tmp_path_factory.mktemp("catalog") / "catalog.json"
    )
    try:
        _seed(_migrate(BEFORE))

        with pytest.raises(Exception):
            _migrate(CARRIED_OVER)
    finally:
        # The real catalog back first: the cleanup runs 0024 again on the seeded agents.
        monkeypatch.undo()
        _migrate_to_leaves()
