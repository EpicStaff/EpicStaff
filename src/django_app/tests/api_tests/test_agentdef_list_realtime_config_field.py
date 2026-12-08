"""The agent definition list and detail both carry `agent_definition_realtime_config_id`
and `has_realtime_definition`, for an agent with a realtime definition and one without."""

import pytest
from rest_framework.test import APIClient

from agents.models import AgentDefinition
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from tables.models.realtime_models import OpenAIRealtimeConfig, RealtimeAgentDefinition


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def client_a(db, django_user_model, org_a):
    user = django_user_model.objects.create_user(email="member_a@example.com", password="StrongPass123!")
    role_member = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    OrganizationUser.objects.create(user=user, org=org_a, role=role_member)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org_a.id))
    return client


@pytest.mark.django_db
def test_list_and_detail_carry_the_realtime_config_id(client_a, org_a):
    with_realtime = AgentDefinition.objects.create(name="ad-with-realtime", org=org_a)
    realtime_config = OpenAIRealtimeConfig.objects.create(custom_name="c", org=org_a)
    RealtimeAgentDefinition.objects.create(agent_definition=with_realtime, openai_config=realtime_config)
    without_realtime = AgentDefinition.objects.create(name="ad-without-realtime", org=org_a)
    expected = {
        with_realtime.id: (realtime_config.id, True),
        without_realtime.id: (None, False),
    }

    list_response = client_a.get("/api/agent-definitions/")

    assert list_response.status_code == 200
    body = list_response.data
    rows = body["results"] if isinstance(body, dict) and "results" in body else body
    listed = {
        row["id"]: (row["agent_definition_realtime_config_id"], row["has_realtime_definition"]) for row in rows
    }
    assert listed == expected
    for agent_id, (config_id, has_realtime) in expected.items():
        detail = client_a.get(f"/api/agent-definitions/{agent_id}/").data
        assert (detail["agent_definition_realtime_config_id"], detail["has_realtime_definition"]) == (
            config_id,
            has_realtime,
        )
