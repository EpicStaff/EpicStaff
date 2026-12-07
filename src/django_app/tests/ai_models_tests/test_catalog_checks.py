from dataclasses import replace

import pytest
from ai_models.domain.checks import (
    CatalogCheckFinding,
    ChoiceOptionsRequiredRule,
    ConnectionFieldsRequiredRule,
    NoDraftParametersRule,
    NumberRangeRequiredRule,
    UnclassifiedThinkingModelRule,
    UnusedRegistryEntryRule,
)
from ai_models.domain.specs import DefaultThinkingSpec, ModelKind

from tests.ai_models_tests.factories import (
    FakeLiteLLMAdapter,
    make_catalog,
    make_model,
    make_parameter,
    make_provider,
    make_registry,
)


def _with_parameter(catalog, parameter):
    return replace(catalog, parameters={**catalog.parameters, parameter.name: parameter})


def _with_provider(catalog, provider):
    return replace(catalog, providers={**catalog.providers, provider.name: provider})


def _draft_catalog():
    return _with_parameter(make_catalog(), make_parameter("verbosity", value_type="choice", draft=True))


def _number_without_maximum_catalog():
    return _with_parameter(make_catalog(), make_parameter("top_k", value_type="integer", minimum=1))


def _number_without_minimum_catalog():
    return _with_parameter(make_catalog(), make_parameter("top_k", value_type="integer", maximum=100))


def _choice_without_options_catalog():
    return _with_parameter(make_catalog(), make_parameter("verbosity", value_type="choice", control="select"))


def _provider_without_connection_fields_catalog():
    return _with_provider(make_catalog(), make_provider(name="watsonx", label="watsonx", connection_fields=()))


@pytest.mark.parametrize(
    ("rule", "bad_catalog", "named"),
    [
        (NoDraftParametersRule(), _draft_catalog(), "verbosity"),
        (NumberRangeRequiredRule(), _number_without_maximum_catalog(), "top_k"),
        (NumberRangeRequiredRule(), _number_without_minimum_catalog(), "top_k"),
        (ChoiceOptionsRequiredRule(), _choice_without_options_catalog(), "verbosity"),
        (ConnectionFieldsRequiredRule(), _provider_without_connection_fields_catalog(), "watsonx"),
    ],
)
def test_rule_reports_one_error_naming_the_culprit(rule, bad_catalog, named):
    findings = rule.check(bad_catalog, bad_catalog, make_registry())

    assert len(findings) == 1
    assert findings[0].is_error is True
    assert named in findings[0].message


@pytest.mark.parametrize(
    ("rule", "catalog"),
    [
        # The range may come from a model limit instead.
        (
            NumberRangeRequiredRule(),
            _with_parameter(
                make_catalog(),
                make_parameter("max_tokens", value_type="integer", minimum=1, limit_from="max_output_tokens"),
            ),
        ),
        # A provider the runtime cannot run needs no connection fields.
        (
            ConnectionFieldsRequiredRule(),
            _with_provider(make_catalog(), make_provider(name="voyage", kinds=(), connection_fields=())),
        ),
    ],
    ids=["range-from-model-limit", "provider-not-run"],
)
def test_rule_exemption_passes(rule, catalog):
    assert rule.check(catalog, catalog, make_registry()) == []


def _with_llm_models(catalog, provider, *models):
    llm_models = {**catalog.models[ModelKind.LLM], provider: {model.name: model for model in models}}
    return replace(catalog, models={**catalog.models, ModelKind.LLM: llm_models})


_THINKING_MODELS = ("claude-new", "us.anthropic.claude-new-fast", "claude-asks")
_ADAPTIVE = FakeLiteLLMAdapter(adaptive_thinking=frozenset({*_THINKING_MODELS, "other-thinker"}))


def test_adaptive_thinking_model_no_entry_classifies_is_an_error_naming_it():
    catalog = _with_llm_models(make_catalog(), "openai", *(make_model(name=name) for name in _THINKING_MODELS))
    registry = make_registry(default_thinking={"claude-asks": None})

    findings = UnclassifiedThinkingModelRule(_ADAPTIVE).check(catalog, catalog, registry)

    assert [finding.is_error for finding in findings] == [True, True]
    assert [finding.message.split(":")[0] for finding in findings] == ["claude-new", "us.anthropic.claude-new-fast"]


def test_classified_adaptive_thinking_models_pass():
    catalog = _with_llm_models(make_catalog(), "openai", *(make_model(name=name) for name in _THINKING_MODELS))
    registry = make_registry(
        default_thinking={"claude-new": DefaultThinkingSpec("high", "disabled"), "claude-asks": None}
    )

    assert UnclassifiedThinkingModelRule(_ADAPTIVE).check(catalog, catalog, registry) == []


def test_adaptive_thinking_model_of_a_provider_no_config_can_use_is_not_checked():
    catalog = _with_llm_models(make_catalog(), "tencent", make_model(name="other-thinker", provider="tencent"))

    assert UnclassifiedThinkingModelRule(_ADAPTIVE).check(catalog, catalog, make_registry()) == []


def test_default_thinking_entry_no_model_matches_is_a_warning():
    catalog = _with_llm_models(make_catalog(), "openai", make_model(name="vertex_ai/claude-new@default"))
    registry = make_registry(default_thinking={"claude-new": None, "claude-gone": None})

    findings = UnusedRegistryEntryRule().check(catalog, catalog, registry)

    assert findings == [
        CatalogCheckFinding(
            rule="UnusedRegistryEntryRule",
            message="claude-gone: in parameter_registry.yaml, but LiteLLM has no model of it.",
            is_error=False,
        )
    ]
