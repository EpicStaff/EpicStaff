"""A config whose `epicstaff_secret(<name>)` marker names a secret its organization lacks
needs review until a secret of that name exists. It is worked out on every read, so it also
covers a config whose secret is deleted later. Another organization's secret is a missing one.
"""

import pytest
from ai_models.models import (
    DecisionConfig,
    EmbeddingConfig,
    EmbeddingModel,
    LLMConfig,
    LLMModel,
    Provider,
)
from ai_models.services.decision_config_review import DecisionConfigReviewService
from django.db import connection
from django.test.utils import CaptureQueriesContext
from tables.models import Secret
from tables.services.secrets import secret_service

from tests.ai_models_tests.factories import make_connection_field, patch_connection_field
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

LLM_CONFIGS = "/api/llm-configs/"
EMBEDDING_CONFIGS = "/api/embedding-configs/"
DECISION_CONFIGS = "/api/decision-configs/"
MODEL_CONFIGS = pytest.mark.parametrize("url", [LLM_CONFIGS, EMBEDDING_CONFIGS], ids=["llm", "embedding"])


@pytest.fixture
def client(org_client_as, admin_acme, acme):
    return org_client_as(admin_acme, acme)


@pytest.fixture
def typesafe_key(acme):
    return secret_service.create(text="ts-key", org=acme, name="TYPESAFE_KEY")


@pytest.fixture
def decision_access_key_field(monkeypatch):
    # No decision provider of the committed catalog has a secret connection field.
    patch_connection_field(monkeypatch, "typesafe", make_connection_field("access_key", secret=True))


def _model_config(url, org, name="config", connection_secret=None, header_secret=None):
    """A config that has nothing else to review, with a marker of each given secret name."""
    provider = Provider.objects.get_or_create(name="bedrock")[0]
    model_fields = {"name": f"{name}-model", "is_custom": True, "org": org}
    if url == LLM_CONFIGS:
        config_class, model = LLMConfig, LLMModel.objects.create(llm_provider=provider, **model_fields)
    else:
        config_class = EmbeddingConfig
        model = EmbeddingModel.objects.create(embedding_provider=provider, **model_fields)
    connection_values = {"aws_region_name": "eu-west-1"}
    if connection_secret:
        connection_values["aws_access_key_id"] = f"epicstaff_secret({connection_secret})"
    headers = {"Authorization": f"Bearer epicstaff_secret({header_secret})"} if header_secret else {}
    return config_class.objects.create(
        custom_name=name, model=model, org=org, connection=connection_values, extra_headers=headers
    )


def _decision_config(org, api_key_secret, name="decision", access_key="ACCESS_KEY"):
    return DecisionConfig.objects.create(
        custom_name=name,
        provider="typesafe",
        model_name="typesafe/jev-1.14.0",
        api_key_secret=api_key_secret,
        connection={"access_key": f"epicstaff_secret({access_key})"},
        org=org,
    )


def _review(client, url, config):
    body = client.get(f"{url}{config.id}/").json()
    return body["needs_review"], sorted(body["review_reasons"])


@MODEL_CONFIGS
def test_a_config_needs_review_while_a_secret_its_markers_name_is_missing(client, acme, beta, url):
    secret_service.create(text="beta-token", org=beta, name="GATEWAY_TOKEN")
    config = _model_config(url, acme, connection_secret="AWS_KEY", header_secret="GATEWAY_TOKEN")
    no_aws_key = "aws_access_key_id: No secret named 'AWS_KEY'."
    no_token = "Header Authorization: No secret named 'GATEWAY_TOKEN'."

    assert _review(client, url, config) == (True, [no_token, no_aws_key])

    token = secret_service.create(text="token", org=acme, name="GATEWAY_TOKEN")
    assert _review(client, url, config) == (True, [no_aws_key])

    secret_service.create(text="AKIA", org=acme, name="AWS_KEY")
    assert _review(client, url, config) == (False, [])

    token.delete()
    assert _review(client, url, config) == (True, [no_token])


def test_a_decision_config_cannot_run_while_its_connection_secret_is_missing(
    client, acme, beta, typesafe_key, decision_access_key_field
):
    secret_service.create(text="beta-key", org=beta, name="ACCESS_KEY")
    config = _decision_config(acme, typesafe_key)
    reason = "access_key: No secret named 'ACCESS_KEY'."

    assert _review(client, DECISION_CONFIGS, config) == (True, [reason])
    assert DecisionConfigReviewService().run_problems(config) == [reason]

    secret_service.create(text="key", org=acme, name="ACCESS_KEY")

    assert _review(client, DECISION_CONFIGS, config) == (False, [])
    assert DecisionConfigReviewService().run_problems(config) == []


def test_a_missing_secret_of_a_linked_llm_config_is_not_the_decision_config_s_own_run_problem(client, acme):
    llm_config = _model_config(LLM_CONFIGS, acme, name="gateway", header_secret="GATEWAY_TOKEN")
    config = DecisionConfig.objects.create(
        custom_name="decision", provider="llm", llm_config=llm_config, org=acme
    )

    assert _review(client, DECISION_CONFIGS, config) == (
        True,
        [
            'Linked LLM configuration "gateway": '
            "Header Authorization: No secret named 'GATEWAY_TOKEN'."
        ],
    )
    assert DecisionConfigReviewService().run_problems(config) == []


def _listed(client, url):
    """Return the listed configs' `needs_review` and how many queries read the secrets table."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200, response.json()
    secret_reads = [
        query for query in queries.captured_queries if f'FROM "{Secret._meta.db_table}"' in query["sql"]
    ]
    return [row["needs_review"] for row in response.json()["results"]], len(secret_reads)


@MODEL_CONFIGS
def test_a_list_reads_the_secret_names_once_and_only_when_a_config_holds_a_marker(client, acme, url):
    for number in range(2):
        _model_config(url, acme, name=f"plain-{number}")
    assert _listed(client, url) == ([False] * 2, 0)

    for number in range(3):
        _model_config(
            url, acme, name=f"marked-{number}", connection_secret=f"KEY_{number}", header_secret=f"TOKEN_{number}"
        )
    needs_review, secret_reads = _listed(client, url)

    assert (sorted(needs_review), secret_reads) == ([False] * 2 + [True] * 3, 1)


def test_a_decision_list_reads_the_secret_names_once_for_its_own_and_linked_markers(
    client, acme, typesafe_key, decision_access_key_field
):
    for number in range(2):
        _decision_config(acme, typesafe_key, name=f"own-{number}", access_key=f"KEY_{number}")
        DecisionConfig.objects.create(
            custom_name=f"linked-{number}",
            provider="llm",
            llm_config=_model_config(LLM_CONFIGS, acme, name=f"llm-{number}", header_secret=f"TOKEN_{number}"),
            org=acme,
        )

    # One read for the names the markers give, however many configs hold one. The other two
    # are for the configs' own key: its name, and whether the caller may view it.
    assert _listed(client, DECISION_CONFIGS) == ([True] * 4, 3)
