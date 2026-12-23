"""Decision configs move from tables to ai_models and take their new name without losing a row.

The released code keeps them as ``tables.SystemOneConfig`` in ``tables_systemoneconfig``, with
decision table prompts of kind ``system_one`` linking them through ``system_one_config`` and
flow versions naming them under ``SystemOneConfig``. After the migrations every row keeps its
id and links under the new names: ``ai_models.DecisionConfig`` in ``tables_decisionconfig``,
prompts of kind ``decision`` with ``decision_config``, flow versions under ``DecisionConfig``.
The content type is relabelled in place, so last-edit records and plugin ownership, which
point at its id, still find their rows. Migrating back restores the released names.
"""

from datetime import UTC, datetime

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [
    ("tables", "0323_clear_email_of_deleted_users_from_session_principals"),
    ("ai_models", "0015_drop_default_voice_configs"),
]
EDITED_AT = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
GPT_41 = {"provider": "openai", "model": "gpt-4.1"}
QUESTIONS = {"is_engineering": {"type": "noul", "instructions": "Engineering?"}}


def _applied_state_apps():
    """The model state of exactly the migrations now applied, in every app."""
    loader = MigrationExecutor(connection).loader
    applied = [key for key in loader.applied_migrations if key in loader.graph.nodes]
    return loader.project_state(applied).apps


def _migrate_before():
    MigrationExecutor(connection).migrate(BEFORE)
    ContentType.objects.clear_cache()
    return _applied_state_apps()


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())
    ContentType.objects.clear_cache()
    return _applied_state_apps()


@pytest.fixture
def migrated_back():
    """The released model state; the database is migrated to the leaves again afterwards."""
    try:
        yield _migrate_before()
    finally:
        _migrate_to_leaves()


def _manager(state_apps, app_label, name):
    return state_apps.get_model(app_label, name)._base_manager


def _seed(old_apps) -> dict:
    def model(app_label, name):
        return _manager(old_apps, app_label, name)

    organization = model("rbac", "Organization").create(name="Decision config move")
    editor = model("tables", "User").create(email="decision-editor@migration.test", password="!")
    secret = model("tables", "Secret").create(org=organization, name="MOVE_KEY", value="encrypted")
    llm_config = model("ai_models", "LLMConfig").create(org=organization, custom_name="Move LLM")
    configs = model("tables", "SystemOneConfig")
    typesafe = configs.create(
        org=organization,
        custom_name="Move TypeSafe",
        provider="typesafe",
        model_name="jev-1.14.0",
        api_key_secret=secret,
        created_by=editor,
    )
    openai = configs.create(
        org=organization,
        custom_name="Move OpenAI",
        provider="openai",
        model_name="gpt-6-luna",
        api_key_secret=secret,
    )
    llm = configs.create(
        org=organization, custom_name="Move LLM-backed", provider="llm", llm_config=llm_config
    )
    graph = model("tables", "Graph").create(org=organization, name="Move flow")
    node = model("tables", "ClassificationDecisionTableNode").create(graph=graph, node_name="cdt")
    prompts = model("tables", "ClassificationDecisionTablePrompt")
    decision_prompt = prompts.create(
        cdt_node=node, prompt_key="check", kind="system_one", system_one_config=typesafe
    )
    llm_prompt = prompts.create(
        cdt_node=node, prompt_key="classify", kind="llm", llm_config=llm_config
    )
    content_type = model("contenttypes", "ContentType").get_or_create(
        app_label="tables", model="systemoneconfig"
    )[0]
    model("rbac", "ResourceLastEdit").create(
        content_type_id=content_type.pk,
        object_id=typesafe.pk,
        edited_by=editor,
        edited_at=EDITED_AT,
    )
    return {
        "organization": organization.pk,
        "editor": editor.pk,
        "secret": secret.pk,
        "llm_config": llm_config.pk,
        "typesafe": typesafe.pk,
        "openai": openai.pk,
        "llm": llm.pk,
        "graph": graph.pk,
        "node": node.pk,
        "decision_prompt": decision_prompt.pk,
        "llm_prompt": llm_prompt.pk,
        "content_type": content_type.pk,
    }


def _table_names() -> set[str]:
    with connection.cursor() as cursor:
        return set(connection.introspection.table_names(cursor))


def _content_types(model_name: str) -> list[tuple[int, str]]:
    return list(ContentType.objects.filter(model=model_name).values_list("pk", "app_label"))


def _prompt_kinds_and_links(state_apps, seeded, config_field) -> dict[str, tuple]:
    prompts = _manager(state_apps, "tables", "ClassificationDecisionTablePrompt")
    return {
        prompt["prompt_key"]: (prompt["kind"], prompt[f"{config_field}_id"], prompt["llm_config_id"])
        for prompt in prompts.filter(cdt_node_id=seeded["node"]).values(
            "prompt_key", "kind", f"{config_field}_id", "llm_config_id"
        )
    }


@pytest.mark.django_db(transaction=True)
def test_configs_keep_their_rows_links_and_content_type_across_the_move(migrated_back):
    seeded = _seed(migrated_back)

    state_apps = _migrate_to_leaves()

    tables = _table_names()
    assert ("tables_decisionconfig" in tables, "tables_systemoneconfig" in tables) == (True, False)
    configs = _manager(state_apps, "ai_models", "DecisionConfig")
    secret, llm_config = seeded["secret"], seeded["llm_config"]
    assert set(
        configs.filter(org_id=seeded["organization"]).values_list(
            "pk",
            "custom_name",
            "provider",
            "model_name",
            "api_key_secret_id",
            "llm_config_id",
            "created_by_id",
        )
    ) == {
        (seeded["typesafe"], "Move TypeSafe", "typesafe", "jev-1.14.0", secret, None, seeded["editor"]),
        (seeded["openai"], "Move OpenAI", "openai", "gpt-6-luna", secret, None, None),
        (seeded["llm"], "Move LLM-backed", "llm", None, None, llm_config, None),
    }
    assert _prompt_kinds_and_links(state_apps, seeded, "decision_config") == {
        "check": ("decision", seeded["typesafe"], None),
        "classify": ("llm", None, llm_config),
    }
    assert _content_types("decisionconfig") == [(seeded["content_type"], "ai_models")]
    assert _content_types("systemoneconfig") == []
    last_edits = _manager(state_apps, "rbac", "ResourceLastEdit").filter(
        content_type_id=seeded["content_type"], object_id=seeded["typesafe"]
    )
    assert list(last_edits.values_list("edited_by_id", "edited_at")) == [
        (seeded["editor"], EDITED_AT)
    ]

    reverted_apps = _migrate_before()

    assert _content_types("systemoneconfig") == [(seeded["content_type"], "tables")]
    reverted = _manager(reverted_apps, "tables", "SystemOneConfig")
    assert reverted.filter(pk=seeded["typesafe"], model_name="jev-1.14.0").exists()
    assert _prompt_kinds_and_links(reverted_apps, seeded, "system_one_config") == {
        "check": ("system_one", seeded["typesafe"], None),
        "classify": ("llm", None, llm_config),
    }


@pytest.mark.django_db(transaction=True)
def test_configs_get_an_empty_connection_and_limits_allow_every_decision_model(migrated_back):
    seeded = _seed(migrated_back)
    policies = _manager(migrated_back, "ai_models", "OrganizationModelPolicy")
    policy_id = policies.create(org_id=seeded["organization"], enabled_llm_models=[GPT_41]).pk

    state_apps = _migrate_to_leaves()

    configs = _manager(state_apps, "ai_models", "DecisionConfig")
    assert [config.connection for config in configs.filter(org_id=seeded["organization"])] == [
        {},
        {},
        {},
    ]
    policy = _manager(state_apps, "ai_models", "OrganizationModelPolicy").get(pk=policy_id)
    assert policy.enabled_llm_models == [GPT_41]
    assert policy.enabled_decision_models is None
    assert policy.decision_llm_allowed is True


def _snapshot_prompt(prompt_key, kind, llm_config, config_field, config_id) -> dict:
    """A decision table prompt as a flow version's snapshot stores it."""
    return {
        "id": 1 if prompt_key == "check" else 2,
        "prompt_key": prompt_key,
        "prompt_text": "",
        "llm_config": llm_config,
        "kind": kind,
        config_field: config_id,
        "questions": QUESTIONS if kind != "llm" else {},
        "input_map": {},
        "output_schema": {},
        "result_variable": prompt_key,
        "variable_mappings": {},
    }


def _snapshot(seeded, decision_kind, config_field) -> dict:
    return {
        "nodes": [
            {
                "id": seeded["node"],
                "node_type": "ClassificationDecisionTableNode",
                "node_name": "cdt",
                "prompt_configs": [
                    _snapshot_prompt("check", decision_kind, None, config_field, seeded["typesafe"]),
                    _snapshot_prompt("classify", "llm", seeded["llm_config"], config_field, None),
                ],
            },
            {"id": 99, "node_type": "PythonNode", "node_name": "py", "python_code": {"code": "x"}},
        ],
        "edges": [],
    }


@pytest.mark.django_db(transaction=True)
def test_flow_versions_name_the_config_under_its_new_key_and_keep_the_link(migrated_back):
    seeded = _seed(migrated_back)
    versions = _manager(migrated_back, "tables", "GraphVersion")
    version_id = versions.create(
        graph_id=seeded["graph"],
        org_id=seeded["organization"],
        name="released",
        snapshot=_snapshot(seeded, "system_one", "system_one_config"),
        dependencies={
            "SystemOneConfig": [seeded["typesafe"]],
            "LLMConfig": [seeded["llm_config"]],
        },
    ).pk

    state_apps = _migrate_to_leaves()

    version = _manager(state_apps, "tables", "GraphVersion").get(pk=version_id)
    assert version.dependencies == {
        "DecisionConfig": [seeded["typesafe"]],
        "LLMConfig": [seeded["llm_config"]],
    }
    assert version.snapshot == _snapshot(seeded, "decision", "decision_config")

    reverted_apps = _migrate_before()

    reverted = _manager(reverted_apps, "tables", "GraphVersion").get(pk=version_id)
    assert reverted.dependencies == {
        "SystemOneConfig": [seeded["typesafe"]],
        "LLMConfig": [seeded["llm_config"]],
    }
    assert reverted.snapshot == _snapshot(seeded, "system_one", "system_one_config")
