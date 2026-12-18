"""System One configs move from tables to ai_models without touching a row.

The move changes migration state only: the table keeps its name, so every id and every
foreign key stays as it is. The content type is relabelled in place, so last-edit records,
which point at its id, still find their rows. Migrating back reverses the relabel.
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
    ContentType.objects.clear_cache()


@pytest.fixture
def migrated_back():
    """The model state before the move; the database is migrated to the leaves again afterwards."""
    try:
        yield _migrate_before()
    finally:
        _migrate_to_leaves()


def _seed(old_apps) -> dict:
    def model(app_label, name):
        return old_apps.get_model(app_label, name)._base_manager

    organization = model("rbac", "Organization").create(name="System One move")
    editor = model("tables", "User").create(email="system-one-editor@migration.test", password="!")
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
    prompt = model("tables", "ClassificationDecisionTablePrompt").create(
        cdt_node=node, prompt_key="check", kind="system_one", system_one_config=typesafe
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
        "prompt": prompt.pk,
        "content_type": content_type.pk,
    }


def _content_types() -> list[tuple[int, str]]:
    return list(
        ContentType.objects.filter(model="systemoneconfig").values_list("pk", "app_label")
    )


def _rows(organization_id: int) -> set[tuple]:
    from ai_models.models import SystemOneConfig

    return set(
        SystemOneConfig.objects.filter(org_id=organization_id).values_list(
            "pk",
            "custom_name",
            "provider",
            "model_name",
            "api_key_secret_id",
            "llm_config_id",
            "created_by_id",
        )
    )


@pytest.mark.django_db(transaction=True)
def test_configs_keep_their_rows_links_and_content_type_across_the_move(migrated_back):
    seeded = _seed(migrated_back)

    _migrate_to_leaves()

    from ai_models.models import SystemOneConfig
    from tables.models.graph_models import ClassificationDecisionTablePrompt

    secret, llm_config = seeded["secret"], seeded["llm_config"]
    assert _rows(seeded["organization"]) == {
        (seeded["typesafe"], "Move TypeSafe", "typesafe", "jev-1.14.0", secret, None, seeded["editor"]),
        (seeded["openai"], "Move OpenAI", "openai", "gpt-6-luna", secret, None, None),
        (seeded["llm"], "Move LLM-backed", "llm", None, None, llm_config, None),
    }
    prompt = ClassificationDecisionTablePrompt.objects.get(pk=seeded["prompt"])
    assert prompt.system_one_config_id == seeded["typesafe"]
    assert _content_types() == [(seeded["content_type"], "ai_models")]
    last_edit = SystemOneConfig.objects.get(pk=seeded["typesafe"]).last_edits.get()
    assert (last_edit.edited_by_id, last_edit.edited_at) == (seeded["editor"], EDITED_AT)

    reverted_apps = _migrate_before()

    assert _content_types() == [(seeded["content_type"], "tables")]
    reverted = reverted_apps.get_model("tables", "SystemOneConfig")._base_manager
    assert reverted.filter(pk=seeded["typesafe"], model_name="jev-1.14.0").exists()


@pytest.mark.django_db(transaction=True)
def test_configs_get_an_empty_connection_and_limits_allow_every_system_one_model(migrated_back):
    seeded = _seed(migrated_back)
    policies = migrated_back.get_model("ai_models", "OrganizationModelPolicy")._base_manager
    policy_id = policies.create(org_id=seeded["organization"], enabled_llm_models=[GPT_41]).pk

    _migrate_to_leaves()

    state_apps = _applied_state_apps()
    configs = state_apps.get_model("ai_models", "SystemOneConfig")._base_manager
    assert [config.connection for config in configs.filter(org_id=seeded["organization"])] == [
        {},
        {},
        {},
    ]
    policy = state_apps.get_model("ai_models", "OrganizationModelPolicy")._base_manager.get(
        pk=policy_id
    )
    assert policy.enabled_llm_models == [GPT_41]
    assert policy.enabled_decision_models is None
    assert policy.system_one_llm_allowed is True
