"""An imported LLM or embedding config is fitted to the model catalog, not refused by it.

Settings a model of the catalog does not take and connection fields the provider does not
declare are dropped, values are kept as they are (a config that no longer fits shows "needs
review"), and required connection fields are not demanded, since older export files cannot
hold them. For a model the catalog does not know every setting is kept, and the unsupported
ones block a run until a user edits the config. A secret field takes only a marker and a
marker sits only in a secret field, as on any write, but the secret it names may be missing:
the config is imported as it is and shows "needs review". Re-importing a file reuses the config whose
fitted `parameters` and `connection` are equal to the file's.
"""

import copy

import pytest
from agents.models import AgentDefinition
from ai_models.domain.specs import ModelKind
from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel, Provider
from ai_models.services.config_review import config_review_reasons
from ai_models.services.config_validation import ConfigValidationService
from ai_models.services.model_access import ModelAccessService
from tables.exceptions import ConfigValidationError
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.registry import entity_registry
from import_export.services.import_service import ImportService
from import_export.version_conversions.base import VersionConverter
from tables.services.secrets import secret_service

from tests.import_export_tests.linked_secret_sites import export_beside_a_flow
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

GATEWAY = "https://gateway.example/openai"
AWS_KEY_MARKER = "epicstaff_secret(AWS_KEY)"


def _v5_file(main_entity, **entities) -> dict:
    return {"version": 5, "main_entity": main_entity, **entities}


def _imported(file: dict, main_entity, org, user):
    id_mapper, _ = ImportService(entity_registry).import_data(
        VersionConverter.convert(file), main_entity, org_id=org.id, user=user
    )
    return id_mapper


def test_a_version_5_llm_config_imports_with_parameters_and_its_custom_model_s_endpoint(
    acme, admin_acme
):
    Provider.objects.create(name="azure")
    file = _v5_file(
        EntityType.LLM_CONFIG,
        LLMModel=[
            {
                "id": 7,
                "name": "gateway-gpt",
                "provider_name": "azure",
                "is_custom": True,
                "predefined": False,
                "base_url": GATEWAY,
                "api_version": "2024-06-01",
                "deployment_id": "prod-gpt",
                "tags": [],
            }
        ],
        LLMConfig=[
            {
                "id": 70,
                "custom_name": "gateway config",
                "model": 7,
                "temperature": 0.3,
                "max_tokens": 1000,
                "logprobs": None,
                # A custom model takes its provider's common settings; Azure's include it.
                "reasoning_effort": "high",
                "base_url": None,
                "api_version": None,
                "extra_headers": {},
                "tags": [],
            }
        ],
    )

    id_mapper = _imported(file, EntityType.LLM_CONFIG, acme, admin_acme)

    config = LLMConfig.objects.get(pk=id_mapper.get(EntityType.LLM_CONFIG, 70))
    assert config.org_id == acme.id
    assert config.parameters == {
        "temperature": 0.3,
        "max_tokens": 1000,
        "reasoning_effort": "high",
    }
    assert config.connection == {
        "base_url": GATEWAY,
        "api_version": "2024-06-01",
        "deployment_id": "prod-gpt",
    }
    assert (config.model.name, config.model.org_id) == ("gateway-gpt", acme.id)


def test_a_version_5_embedding_config_imports_with_parameters_and_its_custom_model_s_endpoint(
    acme, admin_acme
):
    Provider.objects.create(name="gemini")
    file = _v5_file(
        EntityType.EMBEDDING_CONFIG,
        EmbeddingModel=[
            {
                "id": 3,
                "name": "gateway-embedder",
                "provider_name": "gemini",
                "is_custom": True,
                "predefined": False,
                "base_url": GATEWAY,
                # Gemini declares no deployment field, so the import drops it.
                "deployment": "embed-prod",
                "tags": [],
            }
        ],
        EmbeddingConfig=[
            {"id": 30, "custom_name": "embedder", "model": 3, "task_type": "retrieval_document"}
        ],
    )

    id_mapper = _imported(file, EntityType.EMBEDDING_CONFIG, acme, admin_acme)

    config = EmbeddingConfig.objects.get(pk=id_mapper.get(EntityType.EMBEDDING_CONFIG, 30))
    assert config.parameters == {"task_type": "retrieval_document"}
    assert config.connection == {"base_url": GATEWAY}


@pytest.fixture
def gpt_4o(db):
    provider = Provider.objects.get_or_create(name="openai")[0]
    return LLMModel.objects.create(name="gpt-4o", llm_provider=provider, predefined=True)


@pytest.fixture
def bedrock_model(db):
    provider = Provider.objects.create(name="bedrock")
    return LLMModel.objects.create(
        name="anthropic.claude-v2", llm_provider=provider, predefined=True
    )


def _model_mapper(model) -> IDMapper:
    id_mapper = IDMapper()
    id_mapper.map(EntityType.LLM_MODEL, model.id, model.id, was_created=False)
    return id_mapper


def _entry(model, **fields) -> dict:
    return {
        "id": 500,
        "custom_name": "imported config",
        "model": model.id,
        "parameters": {},
        "connection": {},
        "extra_headers": {},
        "tags": [],
        **fields,
    }


def _import_llm_config(entry: dict, model, org, user):
    return entity_registry.get_strategy(EntityType.LLM_CONFIG).import_entity(
        dict(entry), _model_mapper(model), is_main=False, org_id=org.id, user=user
    )


def test_unsupported_keys_are_dropped_and_values_kept_as_they_are(gpt_4o, acme, admin_acme):
    entry = _entry(
        gpt_4o,
        parameters={"temperature": 5, "made_up_setting": 1},
        connection={"base_url": GATEWAY, "region": "eu-west-1"},
    )

    config = _import_llm_config(entry, gpt_4o, acme, admin_acme)

    config.refresh_from_db()
    # 5 is out of range: kept as it is, the config shows "needs review".
    assert config.parameters == {"temperature": 5}
    assert config.connection == {"base_url": GATEWAY}


@pytest.mark.parametrize(
    "changes, reused",
    [
        ({}, True),
        ({"parameters": {"temperature": 0.9}}, False),
        ({"connection": {"base_url": "https://other.example"}}, False),
    ],
    ids=["same-file", "other-parameters", "other-connection"],
)
def test_re_import_reuses_the_config_only_when_fitted_values_are_equal(
    gpt_4o, acme, admin_acme, changes, reused
):
    # made_up_setting is dropped by fitting, so it must not stop the reuse.
    entry = _entry(
        gpt_4o,
        parameters={"temperature": 0.2, "made_up_setting": 1},
        connection={"base_url": GATEWAY},
    )
    first = _import_llm_config(entry, gpt_4o, acme, admin_acme)

    second = _import_llm_config({**entry, **changes}, gpt_4o, acme, admin_acme)

    assert (second.pk == first.pk) is reused
    assert LLMConfig.objects.filter(org=acme).count() == (1 if reused else 2)


def _unknown_model(kind, provider_name, org):
    """A custom model the catalog does not know."""
    provider = Provider.objects.get_or_create(name=provider_name)[0]
    fields = {"name": "house-model", "is_custom": True, "org": org}
    if kind == ModelKind.LLM:
        return LLMModel.objects.create(llm_provider=provider, **fields)
    return EmbeddingModel.objects.create(embedding_provider=provider, **fields)


def _import_config(kind, entry: dict, model, org, user):
    config_type, model_type = {
        ModelKind.LLM: (EntityType.LLM_CONFIG, EntityType.LLM_MODEL),
        ModelKind.EMBEDDING: (EntityType.EMBEDDING_CONFIG, EntityType.EMBEDDING_MODEL),
    }[kind]
    id_mapper = IDMapper()
    id_mapper.map(model_type, model.id, model.id, was_created=False)
    return entity_registry.get_strategy(config_type).import_entity(
        dict(entry), id_mapper, is_main=False, org_id=org.id, user=user
    )


def _setting_names(problems: list[str]) -> set[str]:
    return {problem.split(":")[0] for problem in problems}


@pytest.mark.parametrize(
    "kind, supported",
    [(ModelKind.LLM, {"temperature": 0.3}), (ModelKind.EMBEDDING, {"dimensions": 256})],
    ids=["llm", "embedding"],
)
@pytest.mark.parametrize(
    "provider_name, connection, takes_supported",
    [
        ("openai", {"base_url": GATEWAY}, True),
        # Such a provider takes no setting and declares no connection field.
        ("provider-outside-the-catalog", {}, False),
    ],
    ids=["known-provider", "unknown-provider"],
)
def test_every_setting_of_an_unknown_model_is_kept_and_the_unsupported_ones_block_a_run(
    acme, admin_acme, kind, supported, provider_name, connection, takes_supported
):
    model = _unknown_model(kind, provider_name, acme)
    parameters = {**supported, "made_up_setting": 1}
    entry = _entry(
        model, parameters=parameters, connection={"base_url": GATEWAY, "region": "eu-west-1"}
    )

    config = _import_config(kind, entry, model, acme, admin_acme)

    config.refresh_from_db()
    assert config.connection == connection
    assert config.parameters == parameters
    unsupported = {"made_up_setting"} if takes_supported else set(parameters)
    blocking = ConfigValidationService().parameter_problems(
        kind, provider_name, model.name, config.parameters
    )
    assert _setting_names(blocking) == unsupported
    reasons = config_review_reasons(kind, config, ModelAccessService())
    assert unsupported <= _setting_names(reasons)


@pytest.mark.parametrize("second_value, reused", [(1, True), (2, False)], ids=["same", "changed"])
def test_re_import_of_an_unknown_model_s_config_compares_its_unsupported_settings(
    acme, admin_acme, second_value, reused
):
    model = _unknown_model(ModelKind.LLM, "provider-outside-the-catalog", acme)
    # The connection is dropped on import, so it must not stop the reuse.
    first, second = (
        _import_config(
            ModelKind.LLM,
            _entry(model, parameters={"made_up_setting": value}, connection={"base_url": GATEWAY}),
            model,
            acme,
            admin_acme,
        )
        for value in (1, second_value)
    )

    assert (second.pk == first.pk) is reused


def test_a_stale_config_is_reused_by_its_own_export(gpt_4o, acme, admin_acme):
    # A catalog update left this config with a setting its model no longer takes.
    stale = LLMConfig.objects.create(
        custom_name="imported config",
        model=gpt_4o,
        parameters={"temperature": 0.2, "made_up_setting": 1},
        org=acme,
    )
    entry = _entry(gpt_4o, parameters={"temperature": 0.2, "made_up_setting": 1})

    assert _import_llm_config(entry, gpt_4o, acme, admin_acme).pk == stale.pk


def test_required_connection_fields_are_not_demanded(bedrock_model, acme, admin_acme):
    # An export older than version 6 cannot hold the region Bedrock now requires.
    config = _import_llm_config(_entry(bedrock_model), bedrock_model, acme, admin_acme)

    assert config.connection == {}


def test_a_marker_resolves_against_the_importing_organization(
    bedrock_model, acme, beta, admin_acme
):
    secret_service.create(text="AKIA-acme", org=acme, name="AWS_KEY")
    secret_service.create(text="AKIA-beta", org=beta, name="AWS_KEY")
    connection = {"aws_access_key_id": AWS_KEY_MARKER, "aws_region_name": "eu-west-1"}

    config = _import_llm_config(
        _entry(bedrock_model, connection=connection), bedrock_model, acme, admin_acme
    )

    assert (config.org_id, config.connection) == (acme.id, connection)


@pytest.mark.parametrize(
    "connection, refused_field",
    [
        ({"aws_region_name": AWS_KEY_MARKER}, "aws_region_name"),
        ({"aws_access_key_id": "AKIAEXAMPLE"}, "aws_access_key_id"),
    ],
    ids=["marker-outside-secret-field", "plaintext-in-secret-field"],
)
def test_a_bad_secret_reference_is_refused_and_nothing_is_written(
    bedrock_model, acme, admin_acme, connection, refused_field
):
    secret_service.create(text="AKIA", org=acme, name="AWS_KEY")

    with pytest.raises(ConfigValidationError) as refusal:
        _import_llm_config(_entry(bedrock_model, connection=connection), bedrock_model, acme, admin_acme)

    assert list(refusal.value.detail["connection"]) == [refused_field]
    assert not LLMConfig.objects.filter(org=acme).exists()


@pytest.mark.parametrize("kind", [ModelKind.LLM, ModelKind.EMBEDDING], ids=["llm", "embedding"])
@pytest.mark.parametrize(
    "marked",
    [
        {"connection": {"aws_access_key_id": AWS_KEY_MARKER, "aws_region_name": "eu-west-1"}},
        {"extra_headers": {"Authorization": f"Bearer {AWS_KEY_MARKER}", "X-Trace": "plain"}},
    ],
    ids=["connection", "extra-headers"],
)
@pytest.mark.parametrize("in_another_org", [False, True], ids=["no-secret", "secret-of-another-org"])
def test_a_config_whose_marker_names_a_missing_secret_is_imported_as_it_is(
    acme, beta, admin_acme, kind, marked, in_another_org
):
    if in_another_org:
        secret_service.create(text="AKIA-beta", org=beta, name="AWS_KEY")
    model = _unknown_model(kind, "bedrock", acme)

    config = _import_config(kind, _entry(model, **marked), model, acme, admin_acme)

    config.refresh_from_db()
    assert config.org_id == acme.id
    [(field, stored)] = marked.items()
    assert getattr(config, field) == stored


# ── a config without a model ─────────────────────────────────────────────────

CONFIG_CLASSES = {ModelKind.LLM: LLMConfig, ModelKind.EMBEDDING: EmbeddingConfig}
each_config_kind = pytest.mark.parametrize(
    "kind", [ModelKind.LLM, ModelKind.EMBEDDING], ids=["llm", "embedding"]
)


def _config(kind, org, model=None):
    return CONFIG_CLASSES[kind].objects.create(
        custom_name="no model yet", model=model, extra_headers={"X-Trace": "plain"}, org=org
    )


def _file_with_a_config_without_a_model(kind, org) -> dict:
    """A flow file; an LLM config comes with the agent that uses it."""
    config = _config(kind, org)
    if kind == ModelKind.EMBEDDING:
        return export_beside_a_flow(EntityType.EMBEDDING_CONFIG, config)
    agent = AgentDefinition.objects.create(name="Writer", llm_config=config, org=org)
    return export_beside_a_flow(EntityType.AGENT_DEFINITION, agent)


@each_config_kind
def test_a_config_without_a_model_travels_and_a_second_import_reuses_it(
    acme, beta, admin_acme, kind
):
    config_type, model_type = {
        ModelKind.LLM: (EntityType.LLM_CONFIG, EntityType.LLM_MODEL),
        ModelKind.EMBEDDING: (EntityType.EMBEDDING_CONFIG, EntityType.EMBEDDING_MODEL),
    }[kind]

    file = _file_with_a_config_without_a_model(kind, beta)

    assert [entry["model"] for entry in file[config_type]] == [None]
    assert not file.get(model_type)

    for _ in range(2):
        _imported(copy.deepcopy(file), EntityType.GRAPH, acme, admin_acme)

    [config] = CONFIG_CLASSES[kind].objects.filter(org=acme)
    assert (config.custom_name, config.model_id, config.extra_headers) == (
        "no model yet",
        None,
        {"X-Trace": "plain"},
    )
    if kind == ModelKind.LLM:
        assert AgentDefinition.objects.get(org=acme).llm_config_id == config.pk


@each_config_kind
def test_a_config_with_a_model_is_not_reused_for_one_without(acme, beta, admin_acme, kind):
    with_model = _config(kind, acme, model=_unknown_model(kind, "openai", acme))
    file = _file_with_a_config_without_a_model(kind, beta)

    _imported(file, EntityType.GRAPH, acme, admin_acme)

    [created] = CONFIG_CLASSES[kind].objects.filter(org=acme).exclude(pk=with_model.pk)
    assert created.model_id is None
