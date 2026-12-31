import json

import pytest
from rest_framework.exceptions import APIException, ValidationError

from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from ai_models.import_export.strategies.configs import DecisionConfigStrategy
from ai_models.models import LLMConfig, OrganizationModelPolicy, DecisionConfig
from tables.models import Graph
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
)
from tables.services.secrets import secret_service
from tests.ai_models_tests.factories import make_connection_field, patch_connection_field
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, id_mapper_without_secret_binding
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.mark.django_db
def test_round_trip_carries_the_name_of_the_secret_and_never_its_value(acme):
    secret = secret_service.create(text="oa-key", org=acme, name="OA")
    config = DecisionConfig.objects.create(
        custom_name="luna", provider="openai", model_name="gpt-6-luna", api_key_secret=secret, org=acme
    )

    data = DecisionConfigStrategy().export_entity(config)

    assert data["api_key_secret_name"] == "OA"
    assert "api_key_secret" not in data and "api_key_secret_id" not in data
    assert "oa-key" not in json.dumps(data, default=str)
    data["custom_name"] = "luna-copy"
    # With no secret binding, as a version restore imports.
    created = DecisionConfigStrategy().create_entity(
        data, id_mapper_without_secret_binding(), org_id=acme.id
    )
    assert (created.provider, created.model_name) == ("openai", "gpt-6-luna")
    assert created.api_key_secret_id is None


@pytest.mark.django_db
def test_a_named_secret_nobody_chose_how_to_bind_is_refused_and_saves_nothing(acme):
    entry = {**_entry("openai", "gpt-6-luna"), "api_key_secret_name": "OA"}

    with pytest.raises(RuntimeError):
        DecisionConfigStrategy().create_entity(entry, IDMapper(), org_id=acme.id)

    assert not DecisionConfig.objects.filter(org=acme).exists()


@pytest.mark.django_db
def test_round_trip_keeps_the_connection(acme):
    connection = {"base_url": "https://laya.example"}
    config = DecisionConfig.objects.create(
        custom_name="laya", provider="laya", model_name="laya/english", connection=connection, org=acme
    )

    data = DecisionConfigStrategy().export_entity(config)
    created = DecisionConfigStrategy().create_entity(
        {**data, "custom_name": "laya-copy"}, IDMapper(), org_id=acme.id
    )

    assert data["connection"] == connection
    assert (created.provider, created.model_name, created.connection) == (
        "laya",
        "laya/english",
        connection,
    )


@pytest.mark.django_db
def test_llm_backed_config_depends_on_its_llm_config(acme):
    llm_config = LLMConfig.objects.create(custom_name="llm", org=acme)
    config = DecisionConfig.objects.create(
        custom_name="s1", provider="llm", llm_config=llm_config, org=acme
    )

    assert DecisionConfigStrategy().extract_dependencies_from_instance(config) == {
        EntityType.LLM_CONFIG: [llm_config.id]
    }


@pytest.mark.django_db
def test_import_remaps_the_llm_config_into_the_target_org(acme, beta):
    source_llm = LLMConfig.objects.create(custom_name="llm", org=beta)
    target_llm = LLMConfig.objects.create(custom_name="llm", org=acme)
    id_mapper = IDMapper()
    id_mapper.map(EntityType.LLM_CONFIG, source_llm.id, target_llm.id)

    created = DecisionConfigStrategy().create_entity(
        {"custom_name": "s1", "provider": "llm", "model_name": None, "llm_config": source_llm.id},
        id_mapper,
        org_id=acme.id,
    )

    assert (created.org_id, created.llm_config_id) == (acme.id, target_llm.id)


@pytest.mark.django_db
def test_import_drops_an_unmapped_llm_config(acme, beta):
    stray = LLMConfig.objects.create(custom_name="stray", org=beta)

    created = DecisionConfigStrategy().create_entity(
        {"custom_name": "s1", "provider": "llm", "model_name": None, "llm_config": stray.id},
        IDMapper(),
        org_id=acme.id,
    )

    assert created.llm_config_id is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("provider", "model_name", "maps_llm_config", "field"),
    [
        pytest.param("llm", "jev-1.14.0", False, "model_name", id="jev-version-on-llm"),
        pytest.param("typesafe", "jev-1.14.0", True, "llm_config", id="llm-config-on-typesafe"),
    ],
)
def test_import_refuses_an_inconsistent_config(
    acme, beta, provider, model_name, maps_llm_config, field
):
    id_mapper = IDMapper()
    source_llm_id = None
    if maps_llm_config:
        source_llm_id = LLMConfig.objects.create(custom_name="llm", org=beta).id
        target_llm = LLMConfig.objects.create(custom_name="llm", org=acme)
        id_mapper.map(EntityType.LLM_CONFIG, source_llm_id, target_llm.id)
    configs_before = DecisionConfig.objects.count()

    with pytest.raises(ValidationError) as error:
        DecisionConfigStrategy().create_entity(
            {
                "custom_name": "s1",
                "provider": provider,
                "model_name": model_name,
                "llm_config": source_llm_id,
            },
            id_mapper,
            org_id=acme.id,
        )

    assert field in error.value.detail
    assert DecisionConfig.objects.count() == configs_before


BASE_URL = {"base_url": "https://gateway.example"}
# LiteLLM signs a request to this address with the server's own AWS credentials.
AWS_ADDRESS = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/decider"


def _entry(provider, model_name, connection=None, name="s1"):
    return {
        "custom_name": name,
        "provider": provider,
        "model_name": model_name,
        "llm_config": None,
        "connection": connection or {},
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("entry", "stored"),
    [
        pytest.param(
            _entry("safe", "rainbow", {"base_url": AWS_ADDRESS}), ("", None, {}), id="unknown-provider"
        ),
        # The catalog has it for LLM configurations only.
        pytest.param(
            _entry("anthropic", "claude-sonnet-4-5", BASE_URL), ("", None, {}), id="llm-only-provider"
        ),
        # LiteLLM lists its models but cannot call them, so the catalog does not offer it.
        pytest.param(_entry("nace", "nace/drex-v1.0"), ("", None, {}), id="unregistered-provider"),
        pytest.param(
            _entry("typesafe", "rainbow", BASE_URL), ("typesafe", None, BASE_URL), id="unknown-model"
        ),
        pytest.param(
            _entry("openai", "jev-1.14.0"), ("openai", None, {}), id="another-provider-s-model"
        ),
        pytest.param(
            _entry("typesafe", "typesafe/jev-1.14.0", {**BASE_URL, "region": "eu"}),
            ("typesafe", "typesafe/jev-1.14.0", BASE_URL),
            id="undeclared-connection-field",
        ),
    ],
)
def test_import_clears_what_the_catalog_does_not_know(acme, entry, stored):
    created = DecisionConfigStrategy().create_entity(entry, IDMapper(), org_id=acme.id)

    created.refresh_from_db()
    assert created.custom_name == "s1"
    assert (created.provider, created.model_name, created.connection) == stored


@pytest.mark.django_db
def test_a_flow_keeps_its_link_to_a_config_whose_provider_was_cleared(
    acme, beta, export_service, import_service
):
    graph = Graph.objects.create(name="decision-flow", org=beta)
    config = DecisionConfig.objects.create(
        custom_name="jev", provider="typesafe", model_name="jev-1.14.0", org=beta
    )
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=ClassificationDecisionTableNode.objects.create(graph=graph, node_name="cdt"),
        prompt_key="check",
        kind="decision",
        decision_config=config,
        questions={"is_engineering": {"type": "noul", "instructions": "Engineering?"}},
    )
    data = export_service.export_entities(
        EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    data[EntityType.DECISION_CONFIG][0].update(provider="safe", model_name="rainbow")

    import_service.import_data(data, EntityType.GRAPH, org_id=acme.id)

    prompt = ClassificationDecisionTablePrompt.objects.get(cdt_node__graph__org=acme)
    imported = prompt.decision_config
    assert (imported.org_id, imported.custom_name, imported.provider) == (acme.id, "jev", "")


@pytest.mark.django_db
def test_import_keeps_the_values_of_a_config_the_organization_does_not_allow(acme):
    OrganizationModelPolicy.objects.create(
        org=acme, enabled_decision_models=[], decision_llm_allowed=False
    )

    jev = DecisionConfigStrategy().create_entity(
        _entry("typesafe", "typesafe/jev-1.14.0"), IDMapper(), org_id=acme.id
    )
    llm_backed = DecisionConfigStrategy().create_entity(
        _entry("llm", None, name="llm-decision"), IDMapper(), org_id=acme.id
    )

    assert (jev.provider, jev.model_name) == ("typesafe", "typesafe/jev-1.14.0")
    assert llm_backed.provider == "llm"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "base_url",
    [
        pytest.param(AWS_ADDRESS, id="aws-address"),
        pytest.param("https://gateway.example/epicstaff_secret(KEY)", id="secret-marker"),
    ],
)
def test_import_refuses_an_unsafe_base_url(acme, base_url):
    entry = _entry(
        "strands_decider",
        "strands_decider/strands-decider-2B-hobson-v19",
        {"base_url": base_url},
    )

    with pytest.raises(APIException) as error:
        DecisionConfigStrategy().create_entity(entry, IDMapper(), org_id=acme.id)

    assert error.value.status_code == 400
    assert "base_url" in str(error.value.detail)
    assert not DecisionConfig.objects.filter(org=acme).exists()


@pytest.mark.django_db
def test_a_config_whose_marker_names_a_missing_secret_is_imported_as_it_is(monkeypatch, acme, admin_acme, beta):
    # No decision provider of the committed catalog has a secret connection field.
    patch_connection_field(monkeypatch, "typesafe", make_connection_field("access_key", secret=True))
    secret_service.create(text="beta-key", org=beta, name="ACCESS_KEY")
    connection = {"access_key": "epicstaff_secret(ACCESS_KEY)"}

    created = DecisionConfigStrategy().create_entity(
        _entry("typesafe", "typesafe/jev-1.14.0", connection), IDMapper(), org_id=acme.id, user=admin_acme
    )

    created.refresh_from_db()
    assert (created.org_id, created.connection) == (acme.id, connection)


@pytest.mark.django_db
def test_import_renames_a_clashing_name_in_the_target_org(acme):
    DecisionConfig.objects.create(
        custom_name="jev", provider="typesafe", model_name="jev-1.13.0", org=acme
    )

    created = DecisionConfigStrategy().create_entity(
        {"custom_name": "jev", "provider": "typesafe", "model_name": "jev-1.14.0", "llm_config": None},
        IDMapper(),
        org_id=acme.id,
    )

    assert created.custom_name != "jev"
    assert DecisionConfig.objects.filter(org=acme).count() == 2


@pytest.mark.django_db
def test_find_existing_never_reuses_another_orgs_config(acme, beta):
    DecisionConfig.objects.create(
        custom_name="jev", provider="typesafe", model_name="jev-1.14.0", org=beta
    )
    data = {"custom_name": "jev", "provider": "typesafe", "model_name": "jev-1.14.0", "llm_config": None}

    assert DecisionConfigStrategy().find_existing(data, IDMapper(), org_id=acme.id) is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(
            _entry("typesafe", "jev-1.14.0"),
            _entry("typesafe", "typesafe/jev-1.14.0"),
            id="old-then-catalog-model-name",
        ),
        pytest.param(
            _entry("typesafe", "typesafe/jev-1.14.0"),
            _entry("typesafe", "jev-1.14.0"),
            id="catalog-then-old-model-name",
        ),
        pytest.param(
            _entry("laya", "laya/english", BASE_URL),
            _entry("laya", "laya/english", BASE_URL),
            id="same-base-url",
        ),
        pytest.param(_entry("safe", "rainbow"), _entry("safe", "rainbow"), id="cleared-provider"),
        pytest.param(
            _entry("typesafe", "rainbow"), _entry("typesafe", "rainbow"), id="cleared-model"
        ),
    ],
)
def test_a_second_import_reuses_the_config_the_first_one_made(acme, first, second):
    created = DecisionConfigStrategy().import_entity(first, IDMapper(), org_id=acme.id)
    again = DecisionConfigStrategy().import_entity(second, IDMapper(), org_id=acme.id)

    assert again == created
    assert DecisionConfig.objects.filter(org=acme).count() == 1


@pytest.mark.django_db
def test_import_reuses_a_config_whose_model_left_the_catalog(acme):
    config = DecisionConfig.objects.create(
        custom_name="jev", provider="typesafe", model_name="typesafe/jev-0.1.0", org=acme
    )
    data = DecisionConfigStrategy().export_entity(config)

    imported = DecisionConfigStrategy().import_entity(data, IDMapper(), org_id=acme.id)

    assert imported == config
    assert DecisionConfig.objects.filter(org=acme).count() == 1


@pytest.mark.django_db
def test_a_config_with_another_base_url_is_not_reused(acme):
    for connection in (BASE_URL, {"base_url": "https://elsewhere.example"}):
        DecisionConfigStrategy().import_entity(
            _entry("laya", "laya/english", connection), IDMapper(), org_id=acme.id
        )

    assert DecisionConfig.objects.filter(org=acme).count() == 2


@pytest.mark.django_db
def test_find_existing_tells_llm_backed_configs_apart_by_their_mapped_llm_config(acme, beta):
    llm_a = LLMConfig.objects.create(custom_name="a", org=acme)
    llm_b = LLMConfig.objects.create(custom_name="b", org=acme)
    config_b = DecisionConfig.objects.create(
        custom_name="s1", provider="llm", llm_config=llm_b, org=acme
    )
    source_llm = LLMConfig.objects.create(custom_name="src", org=beta)
    data = {"custom_name": "s1", "provider": "llm", "model_name": None, "llm_config": source_llm.id}

    id_mapper = IDMapper()
    id_mapper.map(EntityType.LLM_CONFIG, source_llm.id, llm_a.id)
    assert DecisionConfigStrategy().find_existing(data, id_mapper, org_id=acme.id) is None

    id_mapper = IDMapper()
    id_mapper.map(EntityType.LLM_CONFIG, source_llm.id, llm_b.id)
    assert DecisionConfigStrategy().find_existing(data, id_mapper, org_id=acme.id) == config_b
