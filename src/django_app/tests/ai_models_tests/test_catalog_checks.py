from dataclasses import replace

import pytest
from ai_models.domain.checks import (
    ChoiceOptionsRequiredRule,
    ConnectionFieldsRequiredRule,
    NoDraftParametersRule,
    NumberRangeRequiredRule,
)

from tests.ai_models_tests.factories import (
    make_catalog,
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
