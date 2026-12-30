"""A nested entity type with no registered strategy is created without a permission check.

Both import services gate a new entry on CREATE for its own type and for every type it
creates along with it (`nested_entity_types`). Only a registered strategy names the resource
such a type needs, so a nested type without one is created with no check, instead of
failing the whole import. No real strategy nests an unregistered type today, so the import
runs against a copy of the registry whose LLM config strategy nests one.
"""

import json

import pytest

from ai_models.import_export.strategies.configs import LLMConfigStrategy
from ai_models.models import LLMConfig, LLMModel, Provider
from import_export.enums import EntityType
from import_export.registry import EntityRegistry, entity_registry
from import_export.services.export_service import ExportService
from import_export.services.import_service import ImportService
from rbac.access.effective import EffectivePermissions
from rbac.models.enums import Permission, ResourceType
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.import_export.services.partial_import_service import PartialImportService
from tables.models import Graph
from tables.models.graph_models import ClassificationDecisionTableNode
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

UNREGISTERED_NESTED_TYPE = "TestOnlyUnregisteredNestedType"
CONFIG_NAME = "nesting-config"

# The importer may create LLM configs and nothing else: a check on any other resource
# would refuse the import.
LLM_CONFIG_CREATOR = EffectivePermissions(
    is_superadmin=False,
    role=None,
    by_resource={ResourceType.LLM_CONFIGS.value: int(Permission.CREATE | Permission.READ)},
)


class _NestingLLMConfigStrategy(LLMConfigStrategy):
    def nested_entity_types(self, data):
        return (*super().nested_entity_types(data), UNREGISTERED_NESTED_TYPE)


@pytest.fixture
def nesting_registry() -> EntityRegistry:
    registry = EntityRegistry()
    for strategy in entity_registry.strategies():
        if strategy.entity_type == EntityType.LLM_CONFIG:
            strategy = _NestingLLMConfigStrategy()
        registry.register(
            strategy,
            is_enabled=lambda entity_type=strategy.entity_type: entity_registry.is_enabled(
                entity_type
            ),
        )
    assert not registry.has_strategy(UNREGISTERED_NESTED_TYPE)
    return registry


def _llm_config(org) -> LLMConfig:
    return LLMConfig.objects.create(
        custom_name=CONFIG_NAME,
        model=LLMModel.objects.create(
            name="nesting-model",
            llm_provider=Provider.objects.get_or_create(name="openai")[0],
        ),
        org=org,
    )


def _config_names(org) -> list[str]:
    return list(LLMConfig.objects.filter(org=org).values_list("custom_name", flat=True))


def test_a_full_import_creates_an_entry_whose_nested_type_has_no_strategy(
    nesting_registry, acme, beta
):
    config = _llm_config(beta)
    export_data = json.loads(
        json.dumps(
            ExportService(entity_registry)
            .export_entities(EntityType.LLM_CONFIG, [config.id], policy=UNRESTRICTED_EXPORT_POLICY)
            .data
        )
    )

    ImportService(nesting_registry).import_data(
        export_data,
        EntityType.LLM_CONFIG,
        org_id=acme.id,
        effective_permissions=LLM_CONFIG_CREATOR,
    )

    assert _config_names(acme) == [CONFIG_NAME]


def test_a_partial_import_creates_a_dependency_whose_nested_type_has_no_strategy(
    nesting_registry, acme, beta
):
    # The node's config belongs to another org, so the paste creates it in the active one.
    source = Graph.objects.create(name="Source", org=acme)
    classifier = ClassificationDecisionTableNode.objects.create(
        graph=source, node_name="Classifier", default_llm_config=_llm_config(beta)
    )
    export_result = GraphPartialExportService(entity_registry).export(
        [
            NodeRef(
                entity_type=EntityType.CLASSIFICATION_DECISION_TABLE_NODE,
                node_id=classifier.id,
            )
        ],
        org_id=acme.id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    assert not export_result.has_errors, export_result.errors
    target = Graph.objects.create(name="Target", org=acme)

    PartialImportService(nesting_registry).import_data(
        json.loads(json.dumps(export_result.data)),
        target,
        org_id=acme.id,
        effective_permissions=LLM_CONFIG_CREATOR,
    )

    assert _config_names(acme) == [CONFIG_NAME]
