"""Service-level tests for the three realtime provider config delete services.

The three share one collector, parametrised by the FK name, so every test runs
against all three -- a wrong `config_field` on any one subclass would fail here.
"""

import pytest

from agents.models import AgentDefinition
from rbac.models import Organization
from rbac.models.enums import Permission, ResourceType
from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
    RealtimeAgentChat,
    RealtimeAgentDefinition,
)
from realtime.services.realtime_config_delete_service import (
    ElevenLabsRealtimeConfigDeleteService,
    GeminiRealtimeConfigDeleteService,
    OpenAIRealtimeConfigDeleteService,
)
from tables.services.delete_services.usage import SkipEntry, SkipReason
from rbac.access.effective import EffectivePermissions

PROVIDERS = [
    pytest.param(
        OpenAIRealtimeConfig,
        OpenAIRealtimeConfigDeleteService,
        "openai_config",
        id="openai",
    ),
    pytest.param(
        ElevenLabsRealtimeConfig,
        ElevenLabsRealtimeConfigDeleteService,
        "elevenlabs_config",
        id="elevenlabs",
    ),
    pytest.param(
        GeminiRealtimeConfig,
        GeminiRealtimeConfigDeleteService,
        "gemini_config",
        id="gemini",
    ),
]


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


def _permissions(*readable):
    return EffectivePermissions(
        is_superadmin=False,
        role=None,
        by_resource={rt.value: int(Permission.READ) for rt in readable},
    )


def _agents_bucket(result, config_id):
    (bucket,) = result.usage[config_id].buckets
    assert bucket.resource_type == ResourceType.AGENTS.value
    return bucket


@pytest.mark.django_db
@pytest.mark.parametrize("config_model,service_class,fk", PROVIDERS)
def test_a_past_session_alone_does_not_block(org_a, config_model, service_class, fk):
    """RealtimeAgentChat is a session snapshot, not a dependency."""
    config = config_model.objects.create(org=org_a, custom_name="cfg")
    RealtimeAgentChat.objects.create(connection_key="past-session", **{fk: config})

    result = service_class(org_id=org_a.id, effective=_permissions(), user=None).delete([config.id])

    assert result.deleted_ids == [config.id]
    assert result.skipped == []
    assert not config_model.objects.filter(id=config.id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("config_model,service_class,fk", PROVIDERS)
def test_an_agent_definition_is_reported(org_a, config_model, service_class, fk):
    config = config_model.objects.create(org=org_a, custom_name="cfg")
    agent = AgentDefinition.objects.create(org=org_a, name="voice bot")
    RealtimeAgentDefinition.objects.create(agent_definition=agent, **{fk: config})

    result = service_class(
        org_id=org_a.id, effective=_permissions(ResourceType.AGENTS), user=None
    ).preview([config.id])

    agents = _agents_bucket(result, config.id)
    assert [(ref.id, ref.name) for ref in agents.visible_refs] == [
        (agent.id, "voice bot")
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("config_model,service_class,fk", PROVIDERS)
def test_an_agent_definition_the_caller_cannot_see_blocks(
    org_a, config_model, service_class, fk
):
    config = config_model.objects.create(org=org_a, custom_name="cfg")
    current = AgentDefinition.objects.create(org=org_a, name="current")
    RealtimeAgentDefinition.objects.create(agent_definition=current, **{fk: config})

    result = service_class(org_id=org_a.id, effective=_permissions(), user=None).delete([config.id])

    assert result.skipped == [
        SkipEntry(id=config.id, reason=SkipReason.IN_USE_RESTRICTED)
    ]
    assert config_model.objects.filter(id=config.id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("config_model,service_class,fk", PROVIDERS)
def test_another_orgs_agents_are_not_usage(
    org_a, org_b, config_model, service_class, fk
):
    """The agent source filters the referencing row by org.

    Cross-org references cannot be created through the API, but the guard must
    not depend on that: its own org filter keeps another org's agent names out.
    """
    config = config_model.objects.create(org=org_a, custom_name="cfg")
    foreign = AgentDefinition.objects.create(org=org_b, name="foreign")
    RealtimeAgentDefinition.objects.create(agent_definition=foreign, **{fk: config})

    preview = service_class(
        org_id=org_a.id, effective=_permissions(ResourceType.AGENTS), user=None
    ).preview([config.id])
    assert _agents_bucket(preview, config.id).total_count == 0

    result = service_class(org_id=org_a.id, effective=_permissions(), user=None).delete([config.id])
    assert result.deleted_ids == [config.id]

