"""AgentDefinition no longer has a function calling model.

Exports stop writing `fcm_llm_config`. Version 6 files, written before the removal,
still carry it, pointing at an LLMConfig entry of the same file. These tests pin that
such a file still imports and the agent keeps its primary and fallback models; the drop
of the key itself is guarded by `TestV6ToV7` in `test_version_conversions.py`.

A version 6 file whose function calling model had an LLM config of its own (not shared
with the primary or fallback model) imports that config unattached to any agent. This is
accepted, pre-existing behaviour.
"""

import io
import json
from copy import deepcopy

import pytest

from agents.models import AgentDefinition
from ai_models.models import LLMConfig
from tables.import_export.enums import EntityType
from tables.import_export.schemas import ImportSettings
from tables.services.import_export_service import ViewSetImportExportService
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import beta, superadmin  # noqa: F401


@pytest.fixture
def agent_with_fallback(exportable_agent_definition, default_org):
    exportable_agent_definition.fallback_llm_config = LLMConfig.objects.create(
        custom_name="fallback config",
        model=exportable_agent_definition.llm_config.model,
        parameters={"temperature": 0.9},
        org=default_org,
    )
    exportable_agent_definition.save()
    return exportable_agent_definition


@pytest.fixture
def export_data(agent_with_fallback, export_service):
    return export_service.export_entities(
        EntityType.AGENT_DEFINITION,
        [agent_with_fallback.id],
        policy=UNRESTRICTED_EXPORT_POLICY,
    ).data


@pytest.fixture
def version_6_export_data(export_data, agent_with_fallback):
    """The same export as a version 6 release wrote it: the function calling model
    names one of the file's own LLMConfig entries."""
    older = deepcopy(export_data)
    older["version"] = 6
    older[EntityType.AGENT_DEFINITION][0]["fcm_llm_config"] = (
        agent_with_fallback.fallback_llm_config_id
    )
    return older


@pytest.mark.django_db
def test_export_does_not_write_the_function_calling_model(export_data):
    assert "fcm_llm_config" not in export_data[EntityType.AGENT_DEFINITION][0]


@pytest.mark.django_db
def test_version_6_file_imports_and_keeps_the_primary_and_fallback_models(
    version_6_export_data, agent_with_fallback, beta, superadmin
):
    ViewSetImportExportService(EntityType.AGENT_DEFINITION).import_entity(
        io.BytesIO(json.dumps(version_6_export_data).encode()),
        superadmin,
        settings=ImportSettings(),
        org_id=beta.id,
    )

    imported = AgentDefinition.objects.select_related(
        "llm_config", "fallback_llm_config"
    ).get(org=beta)
    assert (
        imported.llm_config.org_id,
        imported.llm_config.custom_name,
        imported.fallback_llm_config.org_id,
        imported.fallback_llm_config.custom_name,
    ) == (
        beta.id,
        agent_with_fallback.llm_config.custom_name,
        beta.id,
        "fallback config",
    )
