import pytest
from django.urls import reverse

from agents.models import AgentDefinition, Surface
from agents.serializers.agent_definition_serializers import DUPLICATE_NAME_MESSAGE
from ai_models.models import LLMConfig
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

# field, lowest accepted value, highest accepted value
EXECUTION_FIELD_BOUNDS = [
    ("max_iter", 1, 90),
    ("max_rpm", 1, 240),
    ("max_execution_time", 60, 1800),
    ("max_retry_limit", 0, 10),
    ("schema_max_retries", 0, 20),
    ("max_tool_calls", 1, 300),
    ("tool_timeout", 10, 1800),
    ("max_consecutive_failures", 1, 20),
]


@pytest.fixture
def client(client_as, admin_acme, acme):
    api_client = client_as(admin_acme)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return api_client


def _create(client, **fields):
    return client.post(
        reverse("agentdefinition-list"),
        {"name": "agent", "instruction_list": [{"name": "Instruction_1.md", "content": "do things"}], **fields},
        format="json",
    )


def _assert_invalid(response, field_name, code=None):
    """A 400 whose envelope has an error item for `field_name`, with `code` when one is given.

    Returns that item.
    """
    body = response.json()
    assert response.status_code == 400, body
    assert body["type"] == "client_error"
    field_errors = [item for item in body["errors"] if item["attr"] == field_name]
    assert field_errors, body
    if code is not None:
        assert field_errors[0]["code"] == code
    return field_errors[0]


@pytest.mark.django_db
class TestAgentDefinitionNameUniqueness:
    def test_duplicate_name_in_same_org_returns_400(self, client, acme):
        AgentDefinition.objects.create(org=acme, name="duplicate-agent")

        response = _create(client, name="duplicate-agent")

        assert _assert_invalid(response, "name")["detail"] == DUPLICATE_NAME_MESSAGE
        assert AgentDefinition.objects.filter(name="duplicate-agent").count() == 1

    def test_name_taken_in_another_org_is_created(self, client, beta):
        AgentDefinition.objects.create(org=beta, name="shared-name")

        response = _create(client, name="shared-name")

        assert response.status_code == 201, response.json()
        assert AgentDefinition.objects.filter(name="shared-name").count() == 2

    def test_patch_keeping_own_name_returns_200(self, client, acme):
        agent = AgentDefinition.objects.create(org=acme, name="same-agent")

        response = client.patch(
            reverse("agentdefinition-detail", args=[agent.id]),
            {"name": "same-agent", "description": "changed"},
            format="json",
        )

        assert response.status_code == 200, response.json()
        agent.refresh_from_db()
        assert agent.description == "changed"


@pytest.mark.django_db
class TestAgentDefinitionExecutionLimits:
    @pytest.mark.parametrize("field_name,minimum,maximum", EXECUTION_FIELD_BOUNDS)
    def test_limit_accepts_its_bounds_and_refuses_values_past_them(self, client, field_name, minimum, maximum):
        for value in (minimum, maximum):
            response = _create(client, name=f"agent-{value}", **{field_name: value})
            assert response.status_code == 201, response.json()
            assert response.json()[field_name] == value

        for value in (minimum - 1, maximum + 1):
            _assert_invalid(_create(client, name=f"refused-{value}", **{field_name: value}), field_name)

        assert not AgentDefinition.objects.filter(name__startswith="refused-").exists()

    @pytest.mark.parametrize(
        ("value", "expected_status"),
        [(2.0, 201), (None, 201), (2.01, 400), ("nan", 400), ("inf", 400)],
    )
    def test_default_temperature_must_be_finite_within_zero_to_two(self, client, value, expected_status):
        response = _create(client, default_temperature=value)

        assert response.status_code == expected_status, response.json()
        if expected_status == 201:
            assert response.json()["default_temperature"] == value
        else:
            _assert_invalid(response, "default_temperature")
            assert not AgentDefinition.objects.exists()


def _patch(client, agent, **fields):
    return client.patch(
        reverse("agentdefinition-detail", args=[agent.id]), fields, format="json"
    )


@pytest.mark.django_db
class TestRemovedPromptCachingSwitch:
    """Prompt caching is the LLM config's setting: the agent API neither returns nor
    stores a switch, and an older client that still sends one is not refused."""

    def test_read_has_no_switch(self, client, acme):
        agent = AgentDefinition.objects.create(org=acme, name="caching")

        response = client.get(reverse("agentdefinition-detail", args=[agent.id]))

        assert response.status_code == 200, response.json()
        assert "prompt_caching_enabled" not in response.json()

    def test_create_and_update_ignore_a_sent_switch(self, client, acme):
        created = _create(client, prompt_caching_enabled=True)
        assert created.status_code == 201, created.json()
        assert "prompt_caching_enabled" not in created.json()

        agent = AgentDefinition.objects.get(id=created.json()["id"])
        updated = _patch(client, agent, prompt_caching_enabled=True, description="changed")

        assert updated.status_code == 200, updated.json()
        assert "prompt_caching_enabled" not in updated.json()
        agent.refresh_from_db()
        assert agent.description == "changed"


@pytest.mark.django_db
class TestAgentDefinitionDefaultSurfaces:
    @pytest.mark.parametrize(
        ("places", "expected_status"),
        [(["flow", "flow"], 400), (["flow", "chat"], 201)],
        ids=["same-place-twice", "different-places"],
    )
    def test_a_surface_is_attached_once_per_place(self, client, acme, places, expected_status):
        surface = Surface.objects.create(org=acme, name="shared-surface")

        response = _create(client, default_surfaces=[{"surface": surface.id, "place": place} for place in places])

        if expected_status == 400:
            _assert_invalid(response, "default_surfaces", code="surface_invalid")
            assert not AgentDefinition.objects.exists()
        else:
            assert response.status_code == 201, response.json()
            assert sorted(item["place"] for item in response.json()["default_surfaces"]) == ["chat", "flow"]


@pytest.mark.django_db
class TestAgentDefinitionInstructionList:
    def test_create_stores_ordered_instruction_list_and_returns_compiled_instructions(self, client):
        instruction_list = [
            {"name": "Persona.md", "content": "You are a researcher."},
            {"name": "Empty.md", "content": "   "},
            {"name": "Rules.md", "content": "Cite sources."},
        ]

        response = client.post(
            reverse("agentdefinition-list"),
            {"name": "multi-instruction-agent", "instruction_list": instruction_list},
            format="json",
        )

        assert response.status_code == 201
        body = response.json()
        assert body["instruction_list"] == instruction_list
        assert body["instructions"] == "You are a researcher.\n\nCite sources."
        assert AgentDefinition.objects.get(id=body["id"]).instruction_list == instruction_list

    @pytest.mark.parametrize(
        ("payload", "field_name"),
        [
            (
                {"instruction_list": [{"name": "Rules.md", "content": "a"}, {"name": "RULES.md", "content": "b"}]},
                "instruction_list",
            ),
            ({"instruction_list": [{"name": "Rules.md", "content": "x", "extra": "y"}]}, "extra"),
            # Released clients still send the old single-text field; saving without it would lose instructions.
            ({"instructions": "You are a researcher."}, "instructions"),
        ],
        ids=["case-insensitive-duplicate-name", "unknown-instruction-key", "legacy-instructions-field"],
    )
    def test_refused_instruction_payload_stores_nothing(self, client, payload, field_name):
        response = client.post(
            reverse("agentdefinition-list"),
            {"name": "refused-agent", **payload},
            format="json",
        )

        assert response.status_code == 400
        assert field_name in str(response.json())
        assert not AgentDefinition.objects.filter(name="refused-agent").exists()

    def test_partial_update_replaces_instruction_list_in_new_order(self, client, acme):
        agent_definition = AgentDefinition.objects.create(
            org=acme,
            name="reorder-agent",
            instruction_list=[
                {"name": "First.md", "content": "one"},
                {"name": "Second.md", "content": "two"},
            ],
        )

        response = client.patch(
            reverse("agentdefinition-detail", args=[agent_definition.id]),
            {
                "instruction_list": [
                    {"name": "Second.md", "content": "two"},
                    {"name": "First.md", "content": "one"},
                ]
            },
            format="json",
        )

        assert response.status_code == 200
        agent_definition.refresh_from_db()
        assert [item["name"] for item in agent_definition.instruction_list] == ["Second.md", "First.md"]
        assert agent_definition.instructions == "two\n\none"


@pytest.mark.django_db
class TestRemovedFunctionCallingModel:
    def test_create_ignores_it_and_keeps_the_primary_model(self, client, acme):
        primary = LLMConfig.objects.create(org=acme, custom_name="primary")
        stale_client_function_calling_config = LLMConfig.objects.create(
            org=acme, custom_name="tool calls"
        )

        response = _create(
            client,
            llm_config=primary.id,
            fcm_llm_config=stale_client_function_calling_config.id,
        )

        assert response.status_code == 201, response.json()
        assert "fcm_llm_config" not in response.json()
        assert AgentDefinition.objects.get(id=response.json()["id"]).llm_config_id == primary.id
