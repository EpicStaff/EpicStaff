"""An imported LLMConfig must not inherit the api key of an existing config."""

import pytest
from copy import deepcopy

from tests.fixtures import *  # noqa: F401,F403

from rbac.models import Organization
from tables.constants.organization_constants import DEFAULT_ORGANIZATION_NAME
from tables.import_export.services.export_service import ExportService
from tables.import_export.registry import entity_registry
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.services.secrets import secret_service
from tests.helpers import UNRESTRICTED_EXPORT_POLICY


@pytest.fixture
def export_service():
    return ExportService(entity_registry)


@pytest.fixture
def default_org(db):
    return Organization.objects.get_or_create(name=DEFAULT_ORGANIZATION_NAME)[0]


def _build_identity_mapper(export_data):
    mapper = IDMapper()

    for entity_type, entities in export_data.items():
        if entity_type == "main_entity":
            continue

        if isinstance(entities, list):
            for entity in entities:
                if isinstance(entity, dict) and "id" in entity:
                    mapper.map(
                        entity_type, entity["id"], entity["id"], was_created=False
                    )

    return mapper


@pytest.mark.django_db
class TestImportedLLMConfigApiKeyNotLeaked:
    def test_create_entity_does_not_copy_api_key_from_existing_config(
        self, rich_seeded_db, exportable_agent_definition, export_service, default_org
    ):
        """
        Another LLMConfig with a credential attached for the same provider exists
        in DB. Calling create_entity must produce a config with no Secret
        attached — no leaking.
        """
        existing_config = rich_seeded_db["llm_config"]
        existing_config.api_key_secret = secret_service.create(
            text="sk-leaked-key-must-not-appear-on-import",
            org=existing_config.org,
            name="leaky-existing-config-key",
        )
        existing_config.save()

        export_data = export_service.export_entities(
            EntityType.AGENT_DEFINITION,
            [exportable_agent_definition.id],
            policy=UNRESTRICTED_EXPORT_POLICY,
        ).data

        mapper = _build_identity_mapper(export_data)
        strategy = entity_registry.get_strategy(EntityType.LLM_CONFIG)
        config_data = deepcopy(export_data[EntityType.LLM_CONFIG][0])

        new_config = strategy.create_entity(config_data, mapper, org_id=default_org.id)

        assert new_config.api_key_secret_id is None, (
            f"api_key_secret_id={new_config.api_key_secret_id!r} was copied from "
            f"existing config; expected None"
        )

