import time
from dataclasses import replace

import pytest
from ai_models.domain.schemas import ConfigSchemaFactory
from ai_models.domain.specs import ModelKind
from ai_models.domain.value_types import ValueTypeRegistry
from ai_models.repository import CatalogRepository
from jsonschema import Draft202012Validator

from tests.ai_models_tests.factories import make_runtime_catalog, make_thinking_catalog


@pytest.fixture
def factory():
    return ConfigSchemaFactory(CatalogRepository(make_runtime_catalog()), ValueTypeRegistry())


def _valid(schema: dict, value: dict) -> bool:
    return Draft202012Validator(schema).is_valid(value)


def test_parameters_schema_lists_the_models_settings_and_refuses_others(factory):
    schema = factory.parameters_schema(ModelKind.LLM, "openai", "gpt-4o")

    assert set(schema["properties"]) == {
        "max_tokens",
        "reasoning_effort",
        "seed",
        "stop",
        "temperature",
        "top_p",
    }
    assert not _valid(schema, {"frequency_penalty": 0.0})


def test_choice_offers_only_the_models_options_and_defaults_to_not_set(factory):
    properties = factory.parameters_schema(ModelKind.LLM, "openai", "gpt-4o")["properties"]

    # The registry default "medium" is not offered, so the setting defaults to "not set".
    assert properties["reasoning_effort"]["enum"] == ["low", "high", None]
    assert properties["reasoning_effort"]["default"] is None


def test_connection_schema_marks_secret_fields_and_requires_required_ones(factory):
    schema = factory.connection_schema("bedrock")

    assert schema["required"] == ["aws_region_name"]
    secret = schema["properties"]["aws_access_key_id"]
    assert secret["x-widget"] == "secret"
    assert schema["properties"]["aws_region_name"]["x-widget"] == "text"


@pytest.mark.parametrize(
    ("access_key_id", "accepted"),
    [
        ("epicstaff_secret(aws-key)", True),
        ("epicstaff_secret(  aws-key  )", True),
        ("AKIAEXAMPLE", False),
        ("epicstaff_secret(aws-key", False),
        ("epicstaff_secret(   )", False),
        ("epicstaff_secret(one) epicstaff_secret(two)", False),
        ("prefix epicstaff_secret(aws-key)", False),
        ("epicstaff_secret(aws-key) suffix", False),
    ],
    ids=["plain", "padded", "plaintext", "unclosed", "blank", "two-markers", "text-before", "text-after"],
)
def test_secret_field_accepts_exactly_one_marker(factory, access_key_id, accepted):
    connection = {"aws_access_key_id": access_key_id, "aws_region_name": "eu-west-1"}

    assert _valid(factory.connection_schema("bedrock"), connection) is accepted


@pytest.mark.parametrize(
    "access_key_id",
    [
        "epicstaff_secret(a" + " " * 50_000,
        "epicstaff_secret(" + " " * 50_000,
        "epicstaff_secret(" + ("a" + " " * 20_000) * 5,
    ],
    ids=["name-then-spaces", "spaces-only", "words-between-long-spaces"],
)
def test_secret_field_rejects_a_long_unclosed_marker_quickly(factory, access_key_id):
    schema = factory.connection_schema("bedrock")
    connection = {"aws_access_key_id": access_key_id, "aws_region_name": "eu-west-1"}

    started = time.perf_counter()
    accepted = _valid(schema, connection)

    assert time.perf_counter() - started < 1.0
    assert accepted is False


@pytest.fixture
def committed_factory():
    return ConfigSchemaFactory(CatalogRepository.default(), ValueTypeRegistry())


def test_prompt_truncation_is_capped_by_the_models_input_window_not_its_output_limit(committed_factory):
    model = "fireworks_ai/gpt-oss-120b"
    schema = committed_factory.parameters_schema(ModelKind.LLM, "fireworks_ai", model)
    input_window = CatalogRepository.default().model(ModelKind.LLM, "fireworks_ai", model).limits[
        "max_input_tokens"
    ]

    assert schema["properties"]["prompt_truncate_len"]["maximum"] == input_window
    assert _valid(schema, {"prompt_truncate_len": input_window})
    assert not _valid(schema, {"prompt_truncate_len": input_window + 1})


_GENERIC_EFFORT_HELP = "Help for reasoning_effort."


@pytest.mark.parametrize(
    ("model_name", "description"),
    [
        ("claude-between-tools", f"{_GENERIC_EFFORT_HELP} Not set: the model thinks at its default effort (high)."),
        ("claude-always-thinks", f"{_GENERIC_EFFORT_HELP} Not set: the model thinks at its default effort (medium)."),
        ("claude-asks-to-think", _GENERIC_EFFORT_HELP),
    ],
)
def test_reasoning_effort_help_names_the_default_effort_of_a_model_that_thinks_by_default(
    model_name, description
):
    factory = ConfigSchemaFactory(CatalogRepository(make_thinking_catalog()), ValueTypeRegistry())

    properties = factory.parameters_schema(ModelKind.LLM, "anthropic", model_name)["properties"]

    assert properties["reasoning_effort"]["description"] == description


def test_gpt_reasoning_effort_keeps_the_generic_help(factory):
    properties = factory.parameters_schema(ModelKind.LLM, "openai", "gpt-4o")["properties"]

    assert properties["reasoning_effort"]["description"] == _GENERIC_EFFORT_HELP


def test_custom_model_offered_reasoning_effort_keeps_the_generic_help():
    catalog = make_thinking_catalog()
    anthropic = replace(catalog.providers["anthropic"], common_parameters={ModelKind.LLM: ("reasoning_effort",)})
    catalog = replace(catalog, providers={**catalog.providers, "anthropic": anthropic})
    factory = ConfigSchemaFactory(CatalogRepository(catalog), ValueTypeRegistry())

    properties = factory.parameters_schema(ModelKind.LLM, "anthropic", "my-claude")["properties"]

    assert properties["reasoning_effort"]["description"] == _GENERIC_EFFORT_HELP
