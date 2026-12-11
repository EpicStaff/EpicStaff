"""Import never fails on the organization's model policy: a config on a model the policy
blocks is created and reads back flagged, and a custom model row is created even while
custom models are off."""

import pytest
from ai_models.models import LLMConfig, LLMModel, OrganizationModelPolicy, Provider
from ai_models.services.model_access import CUSTOM_MODELS_NOT_ALLOWED, MODEL_NOT_ALLOWED
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.registry import entity_registry
from tables.import_export.services.import_service import ImportService
from tables.import_export.version_conversions.base import VersionConverter

from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db


def _read_config(org_client_as, user, org, config):
    response = org_client_as(user, org).get(f"/api/llm-configs/{config.id}/")
    assert response.status_code == 200, response.json()
    return response.json()


def test_import_config_on_blocked_model_lands_flagged(org_client_as, acme, admin_acme):
    provider = Provider.objects.get_or_create(name="openai")[0]
    gpt_4o = LLMModel.objects.create(name="gpt-4o", llm_provider=provider, predefined=True)
    OrganizationModelPolicy.objects.create(org=acme, enabled_llm_models=[])
    id_mapper = IDMapper()
    id_mapper.map(EntityType.LLM_MODEL, gpt_4o.id, gpt_4o.id, was_created=False)
    entry = {
        "id": 500,
        "custom_name": "imported config",
        "model": gpt_4o.id,
        "parameters": {},
        "connection": {},
        "extra_headers": {},
        "tags": [],
    }

    config = entity_registry.get_strategy(EntityType.LLM_CONFIG).import_entity(
        entry, id_mapper, is_main=False, org_id=acme.id, user=admin_acme
    )

    assert (config.org_id, config.model_id) == (acme.id, gpt_4o.id)
    body = _read_config(org_client_as, admin_acme, acme, config)
    assert body["model_allowed"] is False
    assert body["review_reasons"][0] == MODEL_NOT_ALLOWED


def test_import_creates_custom_row_when_switch_off(org_client_as, acme, admin_acme):
    Provider.objects.create(name="azure")
    OrganizationModelPolicy.objects.create(org=acme, custom_models_allowed=False)
    file = {
        "version": 5,
        "main_entity": EntityType.LLM_CONFIG,
        "LLMModel": [
            {
                "id": 7,
                "name": "gateway-gpt",
                "provider_name": "azure",
                "is_custom": True,
                "predefined": False,
                "tags": [],
            }
        ],
        "LLMConfig": [{"id": 70, "custom_name": "gateway config", "model": 7, "tags": []}],
    }

    id_mapper, _ = ImportService(entity_registry).import_data(
        VersionConverter.convert(file), EntityType.LLM_CONFIG, org_id=acme.id, user=admin_acme
    )

    config = LLMConfig.objects.get(pk=id_mapper.get(EntityType.LLM_CONFIG, 70))
    assert (config.model.name, config.model.org_id, config.model.is_custom) == (
        "gateway-gpt",
        acme.id,
        True,
    )
    body = _read_config(org_client_as, admin_acme, acme, config)
    assert body["model_allowed"] is False
    assert body["review_reasons"][0] == CUSTOM_MODELS_NOT_ALLOWED
