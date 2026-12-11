from importlib import import_module

import pytest
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from rbac.models import Organization
from ai_models.models import EmbeddingConfig, LLMConfig

split_migration = import_module("tables.migrations.0253_split_defaultmodels_per_org")


def _apps_before_split():
    # The migration names its models by their tables app label of the time.
    return MigrationLoader(connection).project_state(("tables", "0252_defaultmodels_org")).apps


@pytest.fixture
def legacy_default_models(db):
    """Recreate the schema the split ran against and return its DefaultModels model.

    That schema had a nullable org, so the legacy ownerless row can exist, and the
    default-role columns ai_models 0009 and 0010 dropped, which the split reads. Postgres
    DDL is transactional: the test transaction's rollback restores the current schema.
    """
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE tables_defaultmodels ALTER COLUMN org_id DROP NOT NULL;")
        cursor.execute(
            "ALTER TABLE tables_defaultmodels"
            " ADD COLUMN agent_fcm_llm_config_id bigint NULL,"
            " ADD COLUMN project_manager_llm_config_id bigint NULL,"
            " ADD COLUMN memory_llm_config_id bigint NULL,"
            " ADD COLUMN memory_embedding_config_id bigint NULL;"
        )
    yield _apps_before_split().get_model("tables", "DefaultModels")


def _rows(default_models_model):
    return {row.org_id: row for row in default_models_model.objects.all()}


@pytest.mark.django_db
def test_split_gives_each_owning_org_a_row_with_only_its_own_configs(legacy_default_models):
    org_a = Organization.objects.create(name="Split Org A")
    org_b = Organization.objects.create(name="Split Org B")
    llm_config_a = LLMConfig.objects.create(custom_name="llm-a", org=org_a)
    embedding_config_a = EmbeddingConfig.objects.create(custom_name="embedding-a", org=org_a)
    llm_config_b = LLMConfig.objects.create(custom_name="llm-b", org=org_b)
    legacy_row = legacy_default_models.objects.create(
        org_id=None,
        agent_llm_config_id=llm_config_a.id,
        memory_embedding_config_id=embedding_config_a.id,
        project_manager_llm_config_id=llm_config_b.id,
    )

    split_migration.split_defaultmodels_per_org(_apps_before_split(), None)

    assert not legacy_default_models.objects.filter(pk=legacy_row.pk, org__isnull=True).exists()
    rows = _rows(legacy_default_models)
    assert set(rows) == {org_a.id, org_b.id}
    assert rows[org_a.id].agent_llm_config_id == llm_config_a.id
    assert rows[org_a.id].memory_embedding_config_id == embedding_config_a.id
    assert rows[org_a.id].project_manager_llm_config_id is None
    assert rows[org_b.id].project_manager_llm_config_id == llm_config_b.id
    assert rows[org_b.id].agent_llm_config_id is None
    assert rows[org_b.id].memory_embedding_config_id is None


@pytest.mark.django_db
def test_split_drops_an_ownerless_row_that_references_no_config(legacy_default_models):
    legacy_default_models.objects.create(org_id=None)

    split_migration.split_defaultmodels_per_org(_apps_before_split(), None)

    assert not legacy_default_models.objects.exists()


@pytest.mark.django_db
def test_split_leaves_org_owned_rows_untouched_when_no_ownerless_row_exists(
    legacy_default_models,
):
    org = Organization.objects.create(name="Split Org")
    llm_config = LLMConfig.objects.create(custom_name="llm", org=org)
    owned_row = legacy_default_models.objects.create(
        org_id=org.id, agent_llm_config_id=llm_config.id
    )

    split_migration.split_defaultmodels_per_org(_apps_before_split(), None)

    assert list(
        legacy_default_models.objects.values_list("pk", "org_id", "agent_llm_config_id")
    ) == [(owned_row.pk, org.id, llm_config.id)]
