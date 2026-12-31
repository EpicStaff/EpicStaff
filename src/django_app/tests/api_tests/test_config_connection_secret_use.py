"""A config's `connection` may name extra provider secrets (e.g. the AWS access key id) by
`epicstaff_secret(<name>)` marker. Adding a marker needs secrets:USE, as choosing the
API-key secret does; keeping or removing one is free. A marker must name a secret of the
config's own organization: another organization's secret is refused exactly like a name
no secret has. The API returns the markers as stored, never the values they name.
"""

import pytest
from ai_models.models import LLMConfig, LLMModel, Provider, DecisionConfig
from rbac.access.entity_permissions.errors import EntityPermissionDeniedError
from rbac.models.enums import Permission, ResourceType
from tables.services.secrets import secret_service
from tables.services.secrets.secret_use_checks import check_decision_config_write
from tables.services.secrets.secret_use_service import SecretActor

from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.entity_permission_fixtures import assert_use_denied
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.error_envelope import error_codes, error_text

pytestmark = pytest.mark.django_db

CONFIGS = "/api/llm-configs/"
REGION = {"aws_region_name": "eu-west-1"}
DENIED = 'Changing the secrets referenced here requires the "Use" permission'
LLM_CONFIGS_CRUD = Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE


def _marker(name):
    return f"epicstaff_secret({name})"


@pytest.fixture
def aws_key(acme):
    return secret_service.create(text="AKIA-ACME-PLAINTEXT", org=acme, name="AWS_KEY")


@pytest.fixture
def other_aws_key(acme):
    return secret_service.create(text="AKIA-ACME-OTHER", org=acme, name="OTHER_AWS_KEY")


@pytest.fixture
def bedrock_model(db):
    provider = Provider.objects.get_or_create(name="bedrock")[0]
    return LLMModel.objects.create(name="ai21.j2-mid-v1", llm_provider=provider, predefined=True)


@pytest.fixture
def gpt_4o(db):
    provider = Provider.objects.get_or_create(name="openai")[0]
    return LLMModel.objects.create(name="gpt-4o", llm_provider=provider, predefined=True)


def _client(org_client_as, custom_role_user, acme, email, secrets_permission):
    user = custom_role_user(
        acme,
        email,
        {ResourceType.SECRETS: secrets_permission, ResourceType.LLM_CONFIGS: LLM_CONFIGS_CRUD},
    )
    return org_client_as(user, acme)


@pytest.fixture
def no_use_client(org_client_as, custom_role_user, acme):
    return _client(org_client_as, custom_role_user, acme, "connection-nouse@example.com", Permission.READ)


@pytest.fixture
def use_client(org_client_as, custom_role_user, acme):
    return _client(
        org_client_as, custom_role_user, acme, "connection-use@example.com", Permission.READ | Permission.USE
    )


def _create(client, model, connection, name="bedrock-config"):
    return client.post(
        CONFIGS, {"custom_name": name, "model": model.pk, "connection": connection}, format="json"
    )


def _stored_config(acme, model, connection):
    return LLMConfig.objects.create(custom_name="stored", model=model, connection=connection, org=acme)


def _usage_item_names(usage):
    return [item["name"] for category in usage["categories"] for item in category["items"]]


def _without_item_identity(usage):
    return {
        **usage,
        "categories": [
            {**category, "items": [{**item, "id": None, "name": None} for item in category["items"]]}
            for category in usage["categories"]
        ],
    }


def test_creating_with_a_connection_marker_without_use_is_refused(no_use_client, bedrock_model, aws_key):
    response = _create(no_use_client, bedrock_model, {"aws_access_key_id": _marker("AWS_KEY"), **REGION})

    assert_use_denied(response, aws_key)
    assert not LLMConfig.objects.exists()


def test_a_use_holder_creates_with_a_marker_and_reads_back_the_marker_never_the_value(
    use_client, bedrock_model, aws_key
):
    connection = {"aws_access_key_id": _marker("AWS_KEY"), **REGION}

    created = _create(use_client, bedrock_model, connection)
    read = use_client.get(f"{CONFIGS}{created.data['id']}/")

    assert created.status_code == 201, created.data
    assert created.data["connection"] == connection
    assert read.data["connection"] == connection
    assert b"AKIA-ACME-PLAINTEXT" not in created.content + read.content
    assert LLMConfig.objects.get(pk=created.data["id"]).connection == connection


@pytest.mark.parametrize(
    "stored",
    [REGION, {"aws_access_key_id": _marker("AWS_KEY"), **REGION}],
    ids=["no-marker-yet", "other-marker"],
)
def test_adding_a_marker_on_update_without_use_is_refused(
    no_use_client, acme, bedrock_model, aws_key, other_aws_key, stored
):
    config = _stored_config(acme, bedrock_model, stored)

    response = no_use_client.patch(
        f"{CONFIGS}{config.pk}/",
        {"connection": {"aws_access_key_id": _marker("OTHER_AWS_KEY"), **REGION}},
        format="json",
    )

    assert_use_denied(response, other_aws_key)
    config.refresh_from_db()
    assert config.connection == stored


def test_keeping_and_removing_markers_is_free(no_use_client, acme, bedrock_model, gpt_4o, aws_key):
    connection = {"aws_access_key_id": _marker("AWS_KEY"), **REGION}
    config = _stored_config(acme, bedrock_model, connection)
    url = f"{CONFIGS}{config.pk}/"

    resent = no_use_client.patch(
        url,
        {"custom_name": "renamed", "connection": {"aws_access_key_id": "epicstaff_secret( AWS_KEY )", **REGION}},
        format="json",
    )
    # Switching to a provider without that field drops the marker with it.
    removed = no_use_client.patch(url, {"model": gpt_4o.pk, "connection": {}}, format="json")

    assert resent.status_code == 200, resent.data
    assert removed.status_code == 200, removed.data
    config.refresh_from_db()
    assert (config.custom_name, config.model_id, config.connection) == ("renamed", gpt_4o.pk, {})


def test_a_marker_naming_another_orgs_secret_is_refused_like_an_unknown_name(
    use_client, bedrock_model, beta
):
    secret_service.create(text="AKIA-BETA-PLAINTEXT", org=beta, name="BETA_AWS_KEY")

    theirs = _create(use_client, bedrock_model, {"aws_access_key_id": _marker("BETA_AWS_KEY"), **REGION})
    nobodys = _create(use_client, bedrock_model, {"aws_access_key_id": _marker("NOBODY_KEY"), **REGION})

    assert (theirs.status_code, nobodys.status_code) == (400, 400)
    # Another org's name gets the same answer as a name nobody has.
    assert error_text(theirs.data) == error_text(nobodys.data).replace("NOBODY_KEY", "BETA_AWS_KEY")
    assert error_codes(theirs.data) == error_codes(nobodys.data)
    assert [error["attr"] for error in theirs.data["errors"]] == ["connection.aws_access_key_id"]
    assert b"AKIA-BETA-PLAINTEXT" not in theirs.content
    assert not LLMConfig.objects.exists()


def test_a_plain_value_in_a_secret_field_is_refused_and_never_echoed(use_client, bedrock_model):
    response = _create(use_client, bedrock_model, {"aws_access_key_id": "AKIA-TYPED-IN", **REGION})

    assert response.status_code == 400, response.data
    assert [error["attr"] for error in response.data["errors"]] == ["connection.aws_access_key_id"]
    assert b"AKIA-TYPED-IN" not in response.content
    assert not LLMConfig.objects.exists()


def test_a_marker_in_an_endpoint_field_is_refused_even_with_use(use_client, gpt_4o, aws_key):
    response = _create(use_client, gpt_4o, {"base_url": f"https://gateway.example/{_marker('AWS_KEY')}"})

    assert response.status_code == 400, response.data
    assert [error["attr"] for error in response.data["errors"]] == ["connection.base_url"]
    assert b"AKIA-ACME-PLAINTEXT" not in response.content
    assert not LLMConfig.objects.exists()


def test_a_connection_marker_shows_in_usage_and_delete_as_a_header_marker_does(
    org_client_as, admin_acme, acme, bedrock_model, gpt_4o
):
    # Usage and delete treat both kinds of marker alike: each secret's usage lists the
    # config whose marker names it, and the answers differ only by that name. A
    # difference means one of the two marker fields was left out where the other is
    # followed. A marker is not a foreign key, so deleting a used secret still bins it.
    header_secret = secret_service.create(text="header-value", org=acme, name="HEADER_KEY")
    connection_secret = secret_service.create(text="connection-value", org=acme, name="CONNECTION_KEY")
    LLMConfig.objects.create(
        custom_name="header-user",
        model=gpt_4o,
        extra_headers={"X-Key": _marker("HEADER_KEY")},
        org=acme,
    )
    LLMConfig.objects.create(
        custom_name="connection-user",
        model=bedrock_model,
        connection={"aws_access_key_id": _marker("CONNECTION_KEY"), **REGION},
        org=acme,
    )
    client = org_client_as(admin_acme, acme)

    usage = [client.get(f"/api/secrets/{secret.pk}/usage/") for secret in (header_secret, connection_secret)]
    deleted = [client.delete(f"/api/secrets/{secret.pk}/") for secret in (header_secret, connection_secret)]

    assert [response.status_code for response in usage] == [200, 200]
    assert [_usage_item_names(response.data) for response in usage] == [
        ["header-user"],
        ["connection-user"],
    ]
    assert _without_item_identity(usage[0].data) == _without_item_identity(usage[1].data)
    assert deleted[0].status_code == deleted[1].status_code


# ---- Decision model configs ----

DECISION_CONFIGS = "/api/decision-configs/"


# Choosing another key is covered with every other key field in test_secret_use_fk_fields.py.
@pytest.mark.parametrize(
    "change",
    [
        {"connection": {"base_url": "https://elsewhere.example"}},
        {"provider": "perplexity", "model_name": "perplexity/pplx-decider-latest"},
    ],
    ids=["base-url", "provider-keeping-the-key"],
)
def test_sending_a_decision_model_key_elsewhere_needs_use(no_use_client, use_client, acme, change):
    key = secret_service.create(text="ts-key", org=acme, name="TYPESAFE_KEY")
    config = DecisionConfig.objects.create(
        custom_name="jev", provider="typesafe", model_name="typesafe/jev-1.14.0", api_key_secret=key, org=acme
    )
    url = f"{DECISION_CONFIGS}{config.pk}/"

    refused = no_use_client.patch(url, change, format="json")
    config.refresh_from_db()
    provider_after_refusal = config.provider
    allowed = use_client.patch(url, change, format="json")

    assert_use_denied(refused, key)
    assert provider_after_refusal == "typesafe"
    assert allowed.status_code == 200, allowed.data
    assert {name: allowed.data[name] for name in change} == change
    assert allowed.data["api_key_secret_id"] == key.pk


def test_a_decision_model_base_url_without_a_key_needs_no_use(no_use_client):
    body = {
        "custom_name": "laya",
        "provider": "laya",
        "model_name": "laya/english",
        "connection": {"base_url": "https://laya.example"},
    }

    created = no_use_client.post(DECISION_CONFIGS, body, format="json")
    assert created.status_code == 201, created.data
    moved = no_use_client.patch(
        f"{DECISION_CONFIGS}{created.data['id']}/",
        {"connection": {"base_url": "https://laya-2.example"}},
        format="json",
    )

    assert moved.status_code == 200, moved.data
    assert moved.data["connection"] == {"base_url": "https://laya-2.example"}


def test_adding_a_secret_marker_to_a_decision_config_connection_needs_use(
    custom_role_user, acme, aws_key, other_aws_key
):
    # Judged on the write check itself: no decision provider of today's catalog declares a
    # secret connection field, so the endpoint and the import refuse any marker before this
    # check runs, while the run resolves a marker wherever it sits in `connection`.
    viewer = custom_role_user(
        acme, "decision-marker-viewer@example.com", {ResourceType.SECRETS: Permission.READ}
    )
    actor = SecretActor.for_user(viewer, acme.pk)
    base_url = "https://azure.example"
    config = DecisionConfig.objects.create(
        custom_name="azure decider",
        provider="azure_ai",
        connection={"base_url": base_url, "api_version": _marker("AWS_KEY")},
        org=acme,
    )

    # Keeping the stored marker is free.
    check_decision_config_write(
        actor, config, {"connection": {"base_url": base_url, "api_version": _marker("AWS_KEY")}}
    )
    with pytest.raises(EntityPermissionDeniedError) as refused:
        check_decision_config_write(
            actor,
            config,
            {"connection": {"base_url": base_url, "api_version": _marker("OTHER_AWS_KEY")}},
        )

    assert refused.value.context["denied_entities"] == [
        {"entity_type": "secret", "id": other_aws_key.id, "name": "OTHER_AWS_KEY", "action": "use"}
    ]
