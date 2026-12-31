"""POST /api/classification-decision-table-node/{pk}/explain/ — the error codes the
frontend turns into messages. Only the LLM provider call (`litellm.acompletion`) is
mocked; the view, service, secret resolution and LiteLLMClient run for real."""

import json
from types import SimpleNamespace
from unittest import mock

import litellm
import pytest
from rest_framework import status

from tables.constants.cdt_explanation_limits import (
    MAX_EXPLANATION_TEXT_LENGTH,
    MAX_GENERATED_BY_LENGTH,
)
from tables.models import Graph
from tables.models.graph_models import ClassificationDecisionTableNode
from ai_models.models import LLMConfig, LLMModel, Provider
from tables.services.secrets import secret_service

from rbac.models.enums import Permission, ResourceType

from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.error_envelope import error_codes, error_text
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

BLOCK_ID = "spine:pre-computation"
MODEL_NAME = "cdt-explain-test-model"


def _url(node_id) -> str:
    return f"/api/classification-decision-table-node/{node_id}/explain/"


def _body(llm_config_id) -> dict:
    return {
        "llm_config": llm_config_id,
        "table": {"node_name": "classify", "rules": []},
        "blocks": [
            {
                "id": BLOCK_ID,
                "block": "pre_computation",
                "code": "score = 1",
                "input_map": {},
                "output_variable_path": None,
                "libraries": [],
            }
        ],
    }


def _missing_credentials(**kwargs):
    # What litellm raises for an OpenAI model called with no key in params or environment.
    raise litellm.InternalServerError(
        message="OpenAIException - Missing credentials.",
        llm_provider="openai",
        model=kwargs["model"],
    )


def _chunk(content, finish_reason):
    delta = SimpleNamespace(content=content, tool_calls=None, reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=finish_reason)])


def _answering(text="Sets the score."):
    """A stand-in for `litellm.acompletion` whose model explains the block as `text`."""

    async def answer(**kwargs):
        content = json.dumps({"explanations": [{"id": BLOCK_ID, "text": text}]})

        async def stream():
            yield _chunk(content, None)
            yield _chunk(None, "stop")

        return stream()

    return answer


@pytest.fixture
def graph_acme(acme):
    return Graph.objects.create(name="flow-acme-explain", metadata={}, org=acme)


@pytest.fixture
def cdt_node(graph_acme):
    return ClassificationDecisionTableNode.objects.create(graph=graph_acme, node_name="classify")


@pytest.fixture
def openai_model(db):
    provider, _ = Provider.objects.get_or_create(name="openai")
    return LLMModel.objects.create(name=MODEL_NAME, llm_provider=provider)


@pytest.fixture
def config_without_key(acme, openai_model):
    return LLMConfig.objects.create(custom_name="no-key", model=openai_model, org=acme)


@pytest.fixture
def config_with_key(acme, openai_model):
    secret = secret_service.create(text="sk-cdt-explain", org=acme, name="cdt-explain-key")
    return LLMConfig.objects.create(
        custom_name="with-key", model=openai_model, org=acme, api_key_secret=secret
    )


@pytest.fixture
def acme_client(client_as, acme, admin_acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.mark.django_db
def test_failing_calls_with_no_api_key_return_the_missing_key_code(
    acme_client, cdt_node, config_without_key
):
    with mock.patch("litellm.acompletion", side_effect=_missing_credentials) as acompletion:
        response = acme_client.post(_url(cdt_node.id), _body(config_without_key.id), format="json")

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY, response.content
    assert error_codes(response.json()) == ["cdt_explain_llm_config_missing_key"]
    assert "api_key" not in acompletion.call_args.kwargs


@pytest.mark.django_db
def test_failing_calls_with_an_api_key_stay_upstream_failed(
    acme_client, cdt_node, config_with_key
):
    with mock.patch("litellm.acompletion", side_effect=_missing_credentials) as acompletion:
        response = acme_client.post(_url(cdt_node.id), _body(config_with_key.id), format="json")

    assert response.status_code == status.HTTP_502_BAD_GATEWAY, response.content
    assert response.json()["errors"][0]["code"] == "cdt_explain_upstream_failed"
    assert acompletion.call_args.kwargs["api_key"] == "sk-cdt-explain"


@pytest.mark.django_db
def test_a_bedrock_config_s_connection_and_header_markers_reach_the_call_resolved(
    acme_client, cdt_node, acme
):
    secret_service.create(text="AKIA-acme", org=acme, name="AWS_ID")
    secret_service.create(text="gateway-token", org=acme, name="GATEWAY_TOKEN")
    provider, _ = Provider.objects.get_or_create(name="bedrock")
    model = LLMModel.objects.create(name="anthropic.claude-v2", llm_provider=provider)
    bedrock_config = LLMConfig.objects.create(
        custom_name="bedrock",
        model=model,
        org=acme,
        connection={"aws_access_key_id": "epicstaff_secret(AWS_ID)", "aws_region_name": "eu-west-1"},
        extra_headers={"X-Gateway": "Bearer epicstaff_secret(GATEWAY_TOKEN)"},
    )

    with mock.patch("litellm.acompletion", side_effect=_answering()) as acompletion:
        response = acme_client.post(_url(cdt_node.id), _body(bedrock_config.id), format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    sent = acompletion.call_args.kwargs
    assert (sent["aws_access_key_id"], sent["aws_region_name"]) == ("AKIA-acme", "eu-west-1")
    assert sent["extra_headers"] == {"X-Gateway": "Bearer gateway-token"}
    bedrock_config.refresh_from_db()
    assert bedrock_config.connection["aws_access_key_id"] == "epicstaff_secret(AWS_ID)"


@pytest.mark.django_db
def test_ollama_config_with_no_api_key_explains(acme_client, cdt_node, acme):
    provider, _ = Provider.objects.get_or_create(name="ollama")
    model = LLMModel.objects.create(name="llama3", llm_provider=provider)
    ollama_config = LLMConfig.objects.create(
        custom_name="local", model=model, org=acme, connection={"base_url": "http://ollama:11434"}
    )

    with mock.patch("litellm.acompletion", side_effect=_answering()) as acompletion:
        response = acme_client.post(_url(cdt_node.id), _body(ollama_config.id), format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json() == {
        "explanations": [{"id": BLOCK_ID, "text": "Sets the score.", "generated_by": "llama3"}],
        "failures": [],
    }
    assert acompletion.call_args.kwargs["model"] == "ollama/llama3"
    assert acompletion.call_args.kwargs["api_base"] == "http://ollama:11434"
    assert "api_key" not in acompletion.call_args.kwargs


@pytest.mark.django_db
def test_generated_by_is_clamped_to_the_stored_explanation_limit(acme_client, cdt_node, acme):
    provider, _ = Provider.objects.get_or_create(name="openai")
    model = LLMModel.objects.create(name="m" * (MAX_GENERATED_BY_LENGTH + 45), llm_provider=provider)
    config = LLMConfig.objects.create(custom_name="long-name", model=model, org=acme)

    with mock.patch("litellm.acompletion", side_effect=_answering()):
        response = acme_client.post(_url(cdt_node.id), _body(config.id), format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["explanations"][0]["generated_by"] == "m" * MAX_GENERATED_BY_LENGTH


@pytest.mark.django_db
def test_llm_config_of_another_org_returns_404_without_calling_the_provider(
    acme_client, cdt_node, beta, openai_model
):
    beta_config = LLMConfig.objects.create(custom_name="beta-config", model=openai_model, org=beta)

    with mock.patch("litellm.acompletion", side_effect=_answering()) as acompletion:
        response = acme_client.post(_url(cdt_node.id), _body(beta_config.id), format="json")

    assert response.status_code == status.HTTP_404_NOT_FOUND, response.content
    assert response.json()["errors"][0]["code"] == "cdt_explain_llm_config_not_found"
    acompletion.assert_not_called()


@pytest.mark.django_db
def test_node_of_another_org_returns_404(acme_client, beta, config_without_key):
    beta_graph = Graph.objects.create(name="flow-beta-explain", metadata={}, org=beta)
    beta_node = ClassificationDecisionTableNode.objects.create(graph=beta_graph, node_name="b")

    with mock.patch("litellm.acompletion", side_effect=_answering()) as acompletion:
        response = acme_client.post(_url(beta_node.id), _body(config_without_key.id), format="json")

    assert response.status_code == status.HTTP_404_NOT_FOUND, response.content
    assert response.json()["errors"][0]["code"] == "classification_decision_table_node_not_found"
    acompletion.assert_not_called()


@pytest.mark.django_db
def test_generated_text_is_clamped_to_the_stored_explanation_limit(
    acme_client, cdt_node, config_without_key
):
    long_text = "t" * (MAX_EXPLANATION_TEXT_LENGTH + 10)

    with mock.patch("litellm.acompletion", side_effect=_answering(long_text)):
        response = acme_client.post(_url(cdt_node.id), _body(config_without_key.id), format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["explanations"][0]["text"] == "t" * MAX_EXPLANATION_TEXT_LENGTH


@pytest.mark.django_db
def test_a_non_string_text_from_the_model_is_reported_as_a_failure(
    acme_client, cdt_node, config_without_key
):
    with mock.patch("litellm.acompletion", side_effect=_answering(12345)):
        response = acme_client.post(_url(cdt_node.id), _body(config_without_key.id), format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    body = response.json()
    assert body["explanations"] == []
    assert [failure["id"] for failure in body["failures"]] == [BLOCK_ID]


# ── Spend limits ──────────────────────────────────────────────────────────────

COMPUTATION_STEP = "spine:pre-computation"
CONDITION_STEP = "rule:condition"
# One block per prompt section, so each is its own batch and its own model call.
TWO_BATCH_BLOCKS = [
    {"id": COMPUTATION_STEP, "block": "pre_computation", "code": "score = 1", "input_map": {}},
    {"id": CONDITION_STEP, "block": "condition", "expression": "score > 0"},
]


@pytest.fixture
def spend_redis():
    import fakeredis

    from tables.services.redis_service import RedisService

    redis = fakeredis.FakeRedis(server=fakeredis.FakeServer())
    with mock.patch.object(RedisService(), "_redis_client", redis):
        yield redis


@pytest.fixture
def priced_config(acme, openai_model):
    # 1000 prompt tokens x 5e-6 + 500 completion tokens x 1e-5 = $0.01 per call.
    secret = secret_service.create(text="sk-cdt-priced", org=acme, name="cdt-priced-key")
    return LLMConfig.objects.create(
        custom_name="priced",
        model=openai_model,
        org=acme,
        api_key_secret=secret,
        input_cost_per_token=5e-6,
        output_cost_per_token=1e-5,
    )


async def _answering_with_usage(**kwargs):
    """A model that explains every step it is sent, then reports its usage after the finish chunk."""

    async def stream():
        content = json.dumps(
            {"explanations": [{"id": block["id"], "text": "Explained."} for block in TWO_BATCH_BLOCKS]}
        )
        yield _chunk(content, None)
        yield _chunk(None, "stop")
        yield SimpleNamespace(
            choices=[], usage=litellm.Usage(prompt_tokens=1000, completion_tokens=500, total_tokens=1500)
        )

    return stream()


@pytest.mark.django_db
def test_explaining_is_refused_with_429_at_the_spend_limit(acme_client, cdt_node, acme, priced_config, spend_redis):
    from datetime import UTC, datetime

    spend_redis.hset(f"org:{acme.id}:spend:limits", mapping={"year": "100.00"})
    spend_redis.set(f"org:{acme.id}:spend:year:{datetime.now(UTC).year}", "150")

    with mock.patch("litellm.acompletion", side_effect=_answering_with_usage) as acompletion:
        response = acme_client.post(
            _url(cdt_node.id), {**_body(priced_config.id), "blocks": TWO_BATCH_BLOCKS}, format="json"
        )

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS, response.content
    assert error_codes(response.json()) == ["spend_limit_reached"]
    acompletion.assert_not_called()


@pytest.mark.django_db
def test_each_batchs_cost_is_added_to_the_organisations_spend_as_flow_assistant(
    acme_client, cdt_node, acme, priced_config, spend_redis
):
    from datetime import UTC, datetime
    from decimal import Decimal

    from src.shared.spend import counter_usd

    today = datetime.now(UTC).date().isoformat()

    with mock.patch("litellm.acompletion", side_effect=_answering_with_usage):
        response = acme_client.post(
            _url(cdt_node.id), {**_body(priced_config.id), "blocks": TWO_BATCH_BLOCKS}, format="json"
        )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert [item["id"] for item in response.json()["explanations"]] == [COMPUTATION_STEP, CONDITION_STEP]
    assert counter_usd(spend_redis.get(f"org:{acme.id}:spend:day:{today}")) == Decimal("0.02")
    by_source = spend_redis.hgetall(f"org:{acme.id}:spend:day:{today}:by_source")
    assert {source.decode(): counter_usd(spent) for source, spent in by_source.items()} == {
        "flow_assistant": Decimal("0.02")
    }


@pytest.mark.django_db
def test_cdt_explain_surfaces_model_not_allowed(acme_client, cdt_node, config_with_key, acme):
    from ai_models.models import OrganizationModelPolicy

    OrganizationModelPolicy.objects.create(org=acme, enabled_llm_models=[])

    with mock.patch("litellm.acompletion") as completion:
        response = acme_client.post(_url(cdt_node.id), _body(config_with_key.id), format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert error_codes(response.json()) == ["cdt_explain_llm_config_invalid"]
    assert error_text(response.json()) == (
        f"LLM config 'with-key' uses model '{MODEL_NAME}'. Model is not allowed in this "
        "organization. Choose another model in Settings → AI Models and try again."
    )
    completion.assert_not_called()


@pytest.mark.django_db
def test_cdt_explain_says_the_config_is_in_the_recycle_bin(acme_client, cdt_node, config_with_key):
    config_id = config_with_key.id
    config_with_key.delete()

    with mock.patch("litellm.acompletion") as completion:
        response = acme_client.post(_url(cdt_node.id), _body(config_id), format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert error_codes(response.json()) == ["cdt_explain_llm_config_invalid"]
    assert error_text(response.json()) == (
        "LLM config 'with-key' is in the recycle bin. Restore it from the Recycle Bin or "
        "choose another one, and try again."
    )
    completion.assert_not_called()


@pytest.mark.django_db
def test_an_environment_reference_in_the_config_is_refused_without_calling_the_provider(
    acme_client, cdt_node, acme, openai_model
):
    # litellm would send the server's environment variable to the endpoint in its place.
    config = LLMConfig.objects.create(
        custom_name="environment-reference",
        model=openai_model,
        org=acme,
        connection={"base_url": "os.environ/DATABASE_PASSWORD"},
    )

    with mock.patch("litellm.acompletion") as completion:
        response = acme_client.post(_url(cdt_node.id), _body(config.id), format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert error_codes(response.json()) == ["cdt_explain_llm_config_invalid"]
    assert "DATABASE_PASSWORD" not in error_text(response.json())
    completion.assert_not_called()


# -- RBAC gates --------------------------------------------------------------
# explain requires BOTH Flows:UPDATE and LLM_CONFIGS:READ. Flows:UPDATE matches the
# write-level trust the view encodes by design — the action spends the org's LLM budget
# and its output lands in the node (via the `explanations` PUT that follows). LLM_CONFIGS:READ
# makes the caller able to see the config whose org key the call will spend. Either gate
# missing is a 403 with no provider call; the two can be told apart by the message, which
# the HasOrgPermission gate rewrites per resource ("… update flows.") while
# assert_org_permission leaves generic.


def _rbac_client(custom_role_member, org_client_as, acme, name, flows_perm, llm_configs_perm):
    permissions = {}
    if flows_perm:
        permissions[ResourceType.FLOWS] = flows_perm
    if llm_configs_perm:
        permissions[ResourceType.LLM_CONFIGS] = llm_configs_perm
    user = custom_role_member(acme, permissions, name)
    return org_client_as(user, acme)


@pytest.mark.django_db
def test_explain_is_forbidden_without_flows_update_and_llm_configs_read(
    custom_role_member, org_client_as, acme, cdt_node, config_without_key
):
    client = _rbac_client(
        custom_role_member, org_client_as, acme, "flows-read-only",
        flows_perm=Permission.READ, llm_configs_perm=None,
    )
    with mock.patch("litellm.acompletion", side_effect=_answering()) as acompletion:
        response = client.post(_url(cdt_node.id), _body(config_without_key.id), format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert "update flows" in error_text(response.json())
    acompletion.assert_not_called()


@pytest.mark.django_db
def test_explain_is_forbidden_with_flows_read_and_llm_configs_read_but_no_flows_update(
    custom_role_member, org_client_as, acme, cdt_node, config_without_key
):
    client = _rbac_client(
        custom_role_member, org_client_as, acme, "flows-read-llm-read",
        flows_perm=Permission.READ, llm_configs_perm=Permission.READ,
    )
    with mock.patch("litellm.acompletion", side_effect=_answering()) as acompletion:
        response = client.post(_url(cdt_node.id), _body(config_without_key.id), format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    # Flows gate is the one that refused — not LLM_CONFIGS — so the message names flows.
    assert "update flows" in error_text(response.json())
    acompletion.assert_not_called()


@pytest.mark.django_db
def test_explain_is_forbidden_with_flows_update_but_no_llm_configs_read(
    custom_role_member, org_client_as, acme, cdt_node, config_without_key
):
    client = _rbac_client(
        custom_role_member, org_client_as, acme, "flows-update-no-llm",
        flows_perm=Permission.READ | Permission.UPDATE, llm_configs_perm=None,
    )
    with mock.patch("litellm.acompletion", side_effect=_answering()) as acompletion:
        response = client.post(_url(cdt_node.id), _body(config_without_key.id), format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    # Flows gate passed; assert_org_permission on LLM_CONFIGS refused with the generic message.
    assert error_text(response.json()) == "You do not have permission to perform this action."
    acompletion.assert_not_called()


@pytest.mark.django_db
def test_explain_succeeds_with_flows_update_and_llm_configs_read(
    custom_role_member, org_client_as, acme, cdt_node, config_without_key
):
    client = _rbac_client(
        custom_role_member, org_client_as, acme, "flows-update-llm-read",
        flows_perm=Permission.READ | Permission.UPDATE, llm_configs_perm=Permission.READ,
    )
    with mock.patch("litellm.acompletion", side_effect=_answering()):
        response = client.post(_url(cdt_node.id), _body(config_without_key.id), format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    body = response.json()
    assert "explanations" in body and "failures" in body
    assert [item["id"] for item in body["explanations"]] == [BLOCK_ID]


@pytest.mark.django_db
def test_explain_cross_org_llm_config_still_returns_404_with_both_permissions(
    custom_role_member, org_client_as, acme, beta, cdt_node, openai_model
):
    beta_config = LLMConfig.objects.create(custom_name="beta-cfg", model=openai_model, org=beta)
    client = _rbac_client(
        custom_role_member, org_client_as, acme, "cross-org-both-perms",
        flows_perm=Permission.READ | Permission.UPDATE, llm_configs_perm=Permission.READ,
    )
    with mock.patch("litellm.acompletion", side_effect=_answering()) as acompletion:
        response = client.post(_url(cdt_node.id), _body(beta_config.id), format="json")

    assert response.status_code == status.HTTP_404_NOT_FOUND, response.content
    assert response.json()["errors"][0]["code"] == "cdt_explain_llm_config_not_found"
    acompletion.assert_not_called()
