import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from agents.models import AgentDefinition, Surface
from agents.serializers.agent_definition_serializers import DUPLICATE_NAME_MESSAGE
from ai_models.models import DefaultModels, LLMConfig, LLMModel, Provider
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


def _llm_config(org, custom_name, provider_name, model_name):
    model = None
    if model_name is not None:
        provider = Provider.objects.get_or_create(name=provider_name)[0] if provider_name else None
        model = LLMModel.objects.get_or_create(name=model_name, llm_provider=provider)[0]
    return LLMConfig.objects.create(custom_name=custom_name, model=model, org=org)


def _configs(org):
    return {
        "claude": _llm_config(org, "claude", "anthropic", "claude-sonnet-5-5"),
        "gpt": _llm_config(org, "gpt", "openai", "gpt-4o"),
        "second-gpt": _llm_config(org, "second-gpt", "openai", "gpt-4o-mini"),
    }


CONFIG_FIELDS = ("llm_config", "fallback_llm_config")


def _with_configs(fields, configs, as_ids):
    """Replace the config names in `fields` with those configs, or their ids."""
    return {
        key: (configs[value].id if as_ids else configs[value]) if key in CONFIG_FIELDS else value
        for key, value in fields.items()
    }


def _set_agent_default(org, config):
    """Make `config` the organization's default agent model; None leaves it without one."""
    if config is not None:
        DefaultModels.objects.create(org=org, agent_llm_config=config)


def _patch(client, agent, **fields):
    return client.patch(
        reverse("agentdefinition-detail", args=[agent.id]), fields, format="json"
    )


def _assert_prompt_caching(response, agent_id, expected):
    body = response.json()
    assert response.status_code in (200, 201), body
    assert body["prompt_caching_enabled"] is expected
    assert AgentDefinition.objects.get(id=agent_id).prompt_caching_enabled is expected


@pytest.mark.django_db
class TestAgentDefinitionPromptCaching:
    """Caching is stored only while the primary or the fallback config takes cache markers."""

    @pytest.mark.parametrize(
        ("sent", "expected"),
        [
            ({"llm_config": "claude"}, True),
            ({"llm_config": "gpt", "fallback_llm_config": "claude"}, True),
            ({"llm_config": "gpt"}, False),
            ({}, False),
        ],
        ids=["claude-primary", "claude-fallback-only", "other-model", "no-configs"],
    )
    def test_create_keeps_it_on_only_with_a_claude_config(self, client, acme, sent, expected):
        configs = _configs(acme)

        response = _create(client, prompt_caching_enabled=True, **_with_configs(sent, configs, as_ids=True))

        _assert_prompt_caching(response, response.json()["id"], expected)

    @pytest.mark.parametrize(
        ("stored", "sent", "expected"),
        [
            ({"llm_config": "claude"}, {"prompt_caching_enabled": True}, True),
            # Stored off rather than hidden, so switching back to Claude leaves it off.
            ({"llm_config": "claude", "prompt_caching_enabled": True}, {"llm_config": "gpt"}, False),
            (
                {"llm_config": "gpt", "fallback_llm_config": "claude", "prompt_caching_enabled": True},
                {"llm_config": "second-gpt"},
                True,
            ),
            ({"llm_config": "gpt", "fallback_llm_config": "second-gpt"}, {"prompt_caching_enabled": True}, False),
        ],
        ids=[
            "enabled-on-claude",
            "primary-moved-off-claude",
            "primary-changed-claude-fallback-stays",
            "enabled-without-claude",
        ],
    )
    def test_patch_keeps_it_on_only_while_a_claude_config_stays(self, client, acme, stored, sent, expected):
        configs = _configs(acme)
        agent = AgentDefinition.objects.create(
            org=acme, name="caching", **_with_configs(stored, configs, as_ids=False)
        )

        response = _patch(client, agent, **_with_configs(sent, configs, as_ids=True))

        _assert_prompt_caching(response, agent.id, expected)

    def test_claude_config_of_another_organization_is_rejected(self, client, acme, beta):
        gpt_config = _llm_config(acme, "gpt", "openai", "gpt-4o")
        foreign_config = _llm_config(beta, "foreign-claude", "anthropic", "claude-sonnet-5-5")
        agent = AgentDefinition.objects.create(org=acme, name="caching", llm_config=gpt_config)

        response = _patch(
            client, agent, llm_config=foreign_config.id, prompt_caching_enabled=True
        )

        _assert_invalid(response, "llm_config")
        agent.refresh_from_db()
        assert agent.llm_config_id == gpt_config.id
        assert agent.prompt_caching_enabled is False


@pytest.mark.django_db
class TestAgentDefinitionPromptCachingOnTheDefault:
    """An agent on "Use Default" is judged by the organization's current default agent
    model; while the organization has none, only the fallback counts."""

    @pytest.mark.parametrize(
        ("agent_default", "sent", "expected"),
        [
            ("claude", {}, True),
            ("gpt", {}, False),
            ("gpt", {"fallback_llm_config": "second-gpt"}, False),
            ("gpt", {"fallback_llm_config": "claude"}, True),
        ],
        ids=["claude-default", "other-default", "other-default-other-fallback", "claude-fallback"],
    )
    def test_create_judges_the_org_default(self, client, acme, agent_default, sent, expected):
        configs = _configs(acme)
        _set_agent_default(acme, configs[agent_default])

        response = _create(
            client,
            use_default_llm_config=True,
            prompt_caching_enabled=True,
            **_with_configs(sent, configs, as_ids=True),
        )

        _assert_prompt_caching(response, response.json()["id"], expected)
        assert response.json()["use_default_llm_config"] is True

    @pytest.mark.parametrize(
        ("stored", "agent_default", "sent", "expected"),
        [
            ({"use_default_llm_config": True}, "claude", {"prompt_caching_enabled": True}, True),
            ({"use_default_llm_config": True}, "gpt", {"prompt_caching_enabled": True}, False),
            # The default was removed after the agent chose it.
            (
                {"use_default_llm_config": True, "fallback_llm_config": "claude"},
                None,
                {"prompt_caching_enabled": True},
                True,
            ),
            ({"use_default_llm_config": True}, None, {"prompt_caching_enabled": True}, False),
            (
                {"llm_config": "claude", "prompt_caching_enabled": True},
                "gpt",
                {"use_default_llm_config": True},
                False,
            ),
            (
                {"llm_config": "claude", "prompt_caching_enabled": True},
                "claude",
                {"use_default_llm_config": True},
                True,
            ),
        ],
        ids=[
            "enabled-on-claude-default",
            "enabled-on-other-default",
            "no-default-claude-fallback",
            "no-default-no-fallback",
            "switched-to-other-default",
            "switched-to-claude-default",
        ],
    )
    def test_patch_judges_the_org_default(self, client, acme, stored, agent_default, sent, expected):
        configs = _configs(acme)
        _set_agent_default(acme, configs[agent_default] if agent_default else None)
        agent = AgentDefinition.objects.create(
            org=acme, name="caching", **_with_configs(stored, configs, as_ids=False)
        )

        response = _patch(client, agent, **_with_configs(sent, configs, as_ids=True))

        _assert_prompt_caching(response, agent.id, expected)

    def test_a_save_with_caching_off_does_not_read_the_org_default(self, client, acme):
        configs = _configs(acme)
        _set_agent_default(acme, configs["claude"])
        agent = AgentDefinition.objects.create(org=acme, name="caching", use_default_llm_config=True)

        with CaptureQueriesContext(connection) as queries:
            response = _patch(client, agent, description="changed")

        assert response.status_code == 200, response.json()
        default_models_table = DefaultModels._meta.db_table
        assert not [query for query in queries if default_models_table in query["sql"]]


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
