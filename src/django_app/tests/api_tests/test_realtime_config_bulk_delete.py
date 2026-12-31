"""API tests for the three realtime voice config ViewSets' bulk delete.

The usage rules themselves, per provider, are covered at service level
(tests/services_tests/test_realtime_config_delete_service.py). These pin the
HTTP wiring: each provider's route exists, the action is permission-gated and
org-scoped, the dry-run response does not disclose hidden usage, and single
DELETE runs the same usage guard as bulk. Beyond the route, the providers share
one viewset mixin, so those cases run on OpenAI only.
"""

import pytest

from agents.models import AgentDefinition
from rbac.models import Organization
from rbac.models.enums import Permission, ResourceType
from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
    RealtimeAgentDefinition,
)
from tests.api_tests.bulk_delete_helpers import binned_ids, custom_role_client, org_admin_client

PROVIDERS = [
    pytest.param(
        OpenAIRealtimeConfig, "openai-realtime-configs", "openai_config", id="openai"
    ),
    pytest.param(
        ElevenLabsRealtimeConfig,
        "elevenlabs-realtime-configs",
        "elevenlabs_config",
        id="elevenlabs",
    ),
    pytest.param(
        GeminiRealtimeConfig, "gemini-realtime-configs", "gemini_config", id="gemini"
    ),
]


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


@pytest.mark.django_db
@pytest.mark.parametrize("config_model,route,fk", PROVIDERS)
def test_bulk_delete_route_moves_an_unreferenced_config_to_the_recycle_bin(
    django_user_model, org_a, config_model, route, fk
):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    config = config_model.objects.create(org=org_a, custom_name="cfg")

    resp = client.post(
        f"/api/{route}/bulk-delete/", {"ids": [config.id]}, format="json"
    )

    assert resp.status_code == 200, resp.data
    assert resp.data["deleted_ids"] == [config.id]
    assert not config_model.objects.filter(id=config.id).exists()
    assert binned_ids(client, route) == {config.id}


OPENAI_ROUTE = "openai-realtime-configs"


@pytest.mark.django_db
def test_bulk_delete_requires_delete_permission(django_user_model, org_a):
    client = custom_role_client(
        django_user_model,
        org_a,
        "reader@example.com",
        **{ResourceType.LLM_CONFIGS: Permission.READ},
    )
    config = OpenAIRealtimeConfig.objects.create(org=org_a, custom_name="cfg")

    resp = client.post(
        f"/api/{OPENAI_ROUTE}/bulk-delete/", {"ids": [config.id]}, format="json"
    )

    assert resp.status_code == 403
    assert OpenAIRealtimeConfig.objects.filter(id=config.id).exists()


@pytest.mark.django_db
def test_bulk_delete_another_orgs_config_is_not_found(django_user_model, org_a, org_b):
    client = org_admin_client(django_user_model, org_a, "admin@example.com")
    other = OpenAIRealtimeConfig.objects.create(org=org_b, custom_name="other")

    resp = client.post(
        f"/api/{OPENAI_ROUTE}/bulk-delete/", {"ids": [other.id]}, format="json"
    )

    assert resp.status_code == 207, resp.data
    assert resp.data["not_found_ids"] == [other.id]
    assert resp.data["usage"] == {}
    assert OpenAIRealtimeConfig.objects.filter(id=other.id).exists()


@pytest.fixture
def config_used_by_a_hidden_agent(org_a):
    config = OpenAIRealtimeConfig.objects.create(org=org_a, custom_name="cfg")
    hidden = AgentDefinition.objects.create(org=org_a, name="secret agent")
    RealtimeAgentDefinition.objects.create(agent_definition=hidden, openai_config=config)
    return config


@pytest.fixture
def deleter_client(django_user_model, org_a):
    """Can delete realtime configs but cannot see agents."""
    return custom_role_client(
        django_user_model,
        org_a,
        "deleter@example.com",
        **{ResourceType.LLM_CONFIGS: Permission.DELETE},
    )


@pytest.mark.django_db
def test_dry_run_does_not_disclose_an_agent_the_caller_cannot_see(
    deleter_client, config_used_by_a_hidden_agent
):
    config = config_used_by_a_hidden_agent

    resp = deleter_client.post(
        f"/api/{OPENAI_ROUTE}/bulk-delete/?dry_run=true", {"ids": [config.id]}, format="json"
    )

    assert resp.status_code == 200, resp.data
    assert resp.data["skipped"] == [{"id": config.id, "reason": "in_use_restricted"}]
    assert resp.data["usage"][str(config.id)] == {
        "blocked": True,
        "by_resource_type": [
            {
                "resource_type": "agents",
                "visible_count": 0,
                "visible_sample": [],
                "truncated": False,
            }
        ],
    }
    assert OpenAIRealtimeConfig.objects.filter(id=config.id).exists()


@pytest.mark.django_db
def test_single_delete_is_blocked_by_an_agent_the_caller_cannot_see(
    deleter_client, config_used_by_a_hidden_agent
):
    """Single DELETE runs the same usage guard as bulk."""
    config = config_used_by_a_hidden_agent

    resp = deleter_client.delete(f"/api/{OPENAI_ROUTE}/{config.id}/")

    assert resp.status_code == 403, resp.data
    assert resp.data["errors"][0]["code"] == "in_use_restricted"
    assert OpenAIRealtimeConfig.objects.filter(id=config.id).exists()
