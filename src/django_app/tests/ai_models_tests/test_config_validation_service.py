import pytest
from ai_models.domain.specs import ModelKind
from ai_models.repository import CatalogRepository
from ai_models.services.config_validation import ConfigValidationService
from tables.exceptions import ConfigValidationError
from tables.services.secrets import secret_service

from tests.ai_models_tests.factories import make_runtime_catalog
from tests.rbac_cross_org_fixtures import acme  # noqa: F401

pytestmark = pytest.mark.django_db

LLM = ModelKind.LLM
BEDROCK_REGION = {"aws_region_name": "eu-west-1"}


@pytest.fixture
def service():
    return ConfigValidationService(CatalogRepository(make_runtime_catalog()))


@pytest.fixture
def acme_secret(acme):  # noqa: F811
    return secret_service.create(text="AKIA-acme", org=acme, name="aws-key")


def _errors(service, *, kind=LLM, provider="openai", model="gpt-4o", parameters=None, connection=None, org_id=0):
    with pytest.raises(ConfigValidationError) as error_info:
        service.validate(kind, provider, model, parameters or {}, connection or {}, org_id)
    return error_info.value.detail


@pytest.mark.parametrize(("max_tokens", "rejected"), [(499, True), (500, False), (16384, False), (16385, True)])
def test_model_limit_is_enforced_on_both_sides(service, max_tokens, rejected):
    parameters = {"max_tokens": max_tokens}
    if rejected:
        assert "max_tokens" in _errors(service, parameters=parameters)["parameters"]
    else:
        assert service.validate(LLM, "openai", "gpt-4o", parameters, {}, 0) is None


def test_errors_list_each_field_by_dotted_path_without_secret_or_undeclared_values(service, acme):  # noqa: F811
    with pytest.raises(ConfigValidationError) as error_info:
        service.validate(
            LLM,
            "bedrock",
            "anthropic.claude-v2",
            {"max_tokens": 0},
            {"aws_access_key_id": "AKIAEXAMPLE", "aws_region_name": "", "region": "sk-pasted"},
            acme.id,
        )

    entries = {entry["field"]: entry for entry in error_info.value.errors}
    assert set(entries) == {
        "parameters.max_tokens",
        "connection.aws_access_key_id",
        "connection.aws_region_name",
        "connection.region",
    }
    assert entries["parameters.max_tokens"]["value"] == 0
    assert entries["connection.aws_region_name"]["value"] == ""
    # A secret field's value, and a field the provider does not declare, are never echoed.
    assert "value" not in entries["connection.aws_access_key_id"]
    assert "value" not in entries["connection.region"]
    # Nor quoted in a message: the validator's own one for a pattern does.
    assert "AKIAEXAMPLE" not in str(error_info.value.errors)
    assert "AKIAEXAMPLE" not in str(error_info.value.detail)


@pytest.mark.parametrize(
    ("provider", "model", "connection", "field"),
    [
        # A resolved marker in a plain field would put the secret's value into a URL.
        ("openai", "gpt-4o", {"base_url": "https://example.com/epicstaff_secret(aws-key)"}, "base_url"),
        ("bedrock", "anthropic.claude-v2", {"aws_region_name": "epicstaff_secret(aws-key)"}, "aws_region_name"),
    ],
    ids=["endpoint", "plain-required"],
)
def test_marker_outside_a_secret_field_is_rejected_even_for_an_own_secret(
    service, acme, acme_secret, provider, model, connection, field  # noqa: F811
):
    detail = _errors(service, provider=provider, model=model, connection=connection, org_id=acme.id)

    assert list(detail) == ["connection"]
    assert list(detail["connection"]) == [field]


def test_binned_secret_is_unknown(service, acme, acme_secret):  # noqa: F811
    acme_secret.delete()

    detail = _errors(
        service,
        provider="bedrock",
        model="anthropic.claude-v2",
        connection={"aws_access_key_id": "epicstaff_secret(aws-key)", **BEDROCK_REGION},
        org_id=acme.id,
    )

    assert list(detail["connection"]) == ["aws_access_key_id"]


@pytest.mark.parametrize(
    ("stored_connection", "connection"),
    [
        (None, {"api_version": "2024-06-01"}),
        ({"api_version": "2024-06-01"}, {"api_version": "2025-01-01"}),
        ({}, {"api_version": "2024-06-01"}),
    ],
    ids=["create", "update-changes-it", "update-adds-it"],
)
def test_an_undeclared_field_a_write_sets_is_refused(service, stored_connection, connection):
    with pytest.raises(ConfigValidationError) as error_info:
        service.validate(LLM, "openai", "gpt-4o", {}, connection, 0, stored_connection=stored_connection)

    assert list(error_info.value.detail) == ["connection"]
    assert list(error_info.value.detail["connection"]) == ["api_version"]


@pytest.mark.parametrize(
    ("model", "max_tokens"),
    [("gpt-4o-mini", 2048), ("claude-sonnet", 4096), ("my-fine-tune", 4096)],
)
def test_default_above_the_model_limit_is_clamped_to_it(service, model, max_tokens):
    provider = "anthropic" if model.startswith("claude") else "openai"

    assert service.defaults(LLM, provider, model)["max_tokens"] == max_tokens


def test_defaults_pass_validation(service):
    for provider, model in [("openai", "gpt-4o"), ("openai", "gpt-4o-mini"), ("anthropic", "claude-sonnet")]:
        assert service.validate(LLM, provider, model, service.defaults(LLM, provider, model), {}, 0) is None


def test_review_reasons_skip_a_setting_stored_as_null_as_the_run_does(service):
    # claude-sonnet does not take frequency_penalty; a null one is "not set" and never sent.
    assert service.review_reasons(
        LLM, "anthropic", "claude-sonnet", {"temperature": 0.3, "frequency_penalty": None}, {}
    ) == []


def test_review_reasons_name_a_stored_marker_outside_a_secret_field(service):
    # A marker stored before markers were checked: the run drops it.
    reasons = service.review_reasons(
        LLM, "openai", "gpt-4o", {}, {"base_url": "https://attacker.test/?k=epicstaff_secret(PROD_DB_PASSWORD)"}
    )

    assert len(reasons) == 1 and reasons[0].startswith("base_url: ")


@pytest.mark.parametrize(
    ("provider", "model", "custom_model", "expected"),
    [
        ("openai", "gpt-3.5-turbo-0301", False, ["Deprecated model."]),
        ("mystery", "mystery-1", False, ["Model left the catalog."]),
        # A predefined model the catalog dropped, of a provider that takes custom models.
        ("openai", "my-fine-tune", False, ["Model left the catalog."]),
        # A custom model the catalog does know is checked like any catalog model.
        ("openai", "gpt-3.5-turbo-0301", True, ["Deprecated model."]),
    ],
)
def test_review_reasons_flag_the_model(service, provider, model, custom_model, expected):
    assert service.review_reasons(LLM, provider, model, {}, {}, custom_model=custom_model) == expected


@pytest.mark.parametrize(
    ("parameters", "expected"),
    [
        # Above the model's own limit (max output 16384) and below the registry minimum (500).
        ({"max_tokens": 100000}, {"max_tokens": 16384}),
        ({"max_tokens": 10}, {"max_tokens": 500}),
        # In range and offered: sent as stored; "not set" and a setting the model does not take are left out.
        (
            {"temperature": 0.4, "reasoning_effort": "high", "top_p": None, "frequency_penalty": 0.0},
            {"temperature": 0.4, "reasoning_effort": "high"},
        ),
        # A choice the model no longer offers is left out, like "not set".
        ({"reasoning_effort": "medium"}, {}),
    ],
)
def test_allowed_parameters_fit_stored_values_to_the_model(service, parameters, expected):
    assert service.allowed_parameters(LLM, "openai", "gpt-4o", parameters) == expected


@pytest.mark.parametrize("provider", ["bedrock", "sagemaker", "vertex_ai"])
def test_committed_catalog_takes_a_migrated_config_with_an_empty_connection(provider):
    # Migrated configs have no key id, region, project or location: the service environment supplies them.
    assert ConfigValidationService().validate(LLM, provider, "some-custom-model", {}, {}, 0) is None
