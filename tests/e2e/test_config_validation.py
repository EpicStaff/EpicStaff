"""LLM config validation against the model catalog.

A config's `parameters` (temperature, max_tokens, ...) and `connection` (base_url, ...) are
checked on write against the JSON Schemas the catalog serves at `/api/ai-models/schemas/`
(ai_models/services/config_validation.py). A write the catalog does not allow is a 400 whose
`errors` name each field by its dotted path (`parameters.temperature`); nothing is stored.

The limits are read from the schema endpoint, not hardcoded, so a catalog update does not
break the tests: the range of `temperature`, the cap of `max_tokens` (the model's output
limit), the choices of `reasoning_effort`. The same schemas must also reject, so the schema
and the check cannot drift apart.

A config on a catalog model past its deprecation date is still accepted (a write checks the
settings, not the date) but is reported as "needs review".
"""

from datetime import UTC, datetime

import pytest

from helpers.api import ApiClient, assert_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.model_catalog import (
    DEPRECATED_REASON,
    LLM_KIND,
    REQUIRED_REASON,
    UNKNOWN_KEY_REASON,
    assert_config_rejected,
    catalog_models,
    catalog_schemas,
    error_reasons,
)

GPT_4O = {"provider": "openai", "model_name": "gpt-4o"}
GPT_5 = {"provider": "openai", "model_name": "gpt-5"}


def llm_config_body(model_fields: dict, **fields: object) -> dict:
    return {"custom_name": f"e2e-validated-{unique_suffix()}", **model_fields, **fields}


def post_llm_config(client: ApiClient, body: dict):
    return client.post("/api/llm-configs/", json=body, expect=None)


@pytest.fixture(scope="module")
def gpt_4o_parameter_schema(user_client: ApiClient) -> dict:
    return catalog_schemas(user_client, LLM_KIND, "openai", "gpt-4o")["parameters"]["properties"]


@pytest.fixture(scope="module")
def valid_config(user_client: ApiClient) -> dict:
    """A config on the catalog model gpt-4o with parameters the catalog allows."""
    return user_client.post(
        "/api/llm-configs/",
        json=llm_config_body(GPT_4O, parameters={"temperature": 0.3, "max_tokens": 2000, "top_p": 0.9}),
        expect=201,
    ).json()


# Valid


def test_valid_config_is_created_with_its_parameters_as_sent(valid_config: dict) -> None:
    assert valid_config["parameters"] == {"temperature": 0.3, "max_tokens": 2000, "top_p": 0.9}
    assert valid_config["provider"] == "openai"
    assert valid_config["model_name"] == "gpt-4o"
    assert valid_config["connection"] == {}
    assert valid_config["needs_review"] is False
    assert valid_config["review_reasons"] == []


def test_valid_config_reads_back_the_same(user_client: ApiClient, valid_config: dict) -> None:
    read_back = user_client.get(f"/api/llm-configs/{valid_config['id']}/").json()
    assert read_back["parameters"] == valid_config["parameters"]
    assert read_back["model"] == valid_config["model"]


def test_config_without_parameters_stores_the_catalog_defaults(user_client: ApiClient) -> None:
    defaults = catalog_schemas(user_client, LLM_KIND, "openai", "gpt-4o")["defaults"]
    assert defaults, "the catalog gives gpt-4o no defaults"
    created = user_client.post("/api/llm-configs/", json=llm_config_body(GPT_4O), expect=201).json()
    assert created["parameters"] == defaults


def test_config_on_a_model_row_id_is_checked_like_one_named_by_pair(
    user_client: ApiClient, builtin_llm_models: list[dict]
) -> None:
    [gpt_4o] = [model for model in builtin_llm_models if model["name"] == "gpt-4o"]
    body = {"custom_name": f"e2e-validated-{unique_suffix()}", "model": gpt_4o["id"], "parameters": {"temperature": 99}}
    assert_config_rejected(post_llm_config(user_client, body), "parameters.temperature")


# Parameters


def test_parameter_above_the_range_is_refused(user_client: ApiClient, gpt_4o_parameter_schema: dict) -> None:
    maximum = gpt_4o_parameter_schema["temperature"]["maximum"]
    response = post_llm_config(user_client, llm_config_body(GPT_4O, parameters={"temperature": maximum + 1}))
    assert_config_rejected(response, "parameters.temperature")


def test_parameter_below_the_range_is_refused(user_client: ApiClient, gpt_4o_parameter_schema: dict) -> None:
    minimum = gpt_4o_parameter_schema["temperature"]["minimum"]
    response = post_llm_config(user_client, llm_config_body(GPT_4O, parameters={"temperature": minimum - 1}))
    assert_config_rejected(response, "parameters.temperature")


def test_max_tokens_above_the_models_output_limit_is_refused(
    user_client: ApiClient, gpt_4o_parameter_schema: dict
) -> None:
    # The cap is the model's own `max_output_tokens`, so it differs per model.
    maximum = gpt_4o_parameter_schema["max_tokens"]["maximum"]
    response = post_llm_config(user_client, llm_config_body(GPT_4O, parameters={"max_tokens": maximum + 1}))
    assert_config_rejected(response, "parameters.max_tokens")
    allowed = user_client.post(
        "/api/llm-configs/", json=llm_config_body(GPT_4O, parameters={"max_tokens": maximum}), expect=201
    ).json()
    assert allowed["parameters"] == {"max_tokens": maximum}


def test_parameter_of_the_wrong_type_is_refused(user_client: ApiClient) -> None:
    response = post_llm_config(user_client, llm_config_body(GPT_4O, parameters={"temperature": "hot"}))
    assert_config_rejected(response, "parameters.temperature")


def test_every_invalid_parameter_is_named(user_client: ApiClient, gpt_4o_parameter_schema: dict) -> None:
    parameters = {
        "temperature": gpt_4o_parameter_schema["temperature"]["maximum"] + 1,
        "top_p": gpt_4o_parameter_schema["top_p"]["maximum"] + 1,
    }
    response = post_llm_config(user_client, llm_config_body(GPT_4O, parameters=parameters))
    assert_config_rejected(response, "parameters.temperature", "parameters.top_p")


def test_choice_the_model_does_not_offer_is_refused(user_client: ApiClient) -> None:
    schema = catalog_schemas(user_client, LLM_KIND, "openai", "gpt-5")["parameters"]["properties"]
    if "enum" not in schema.get("reasoning_effort", {}):
        pytest.skip("the catalog gives gpt-5 no reasoning_effort choices")
    offered = [choice for choice in schema["reasoning_effort"]["enum"] if choice is not None]
    assert offered
    response = post_llm_config(user_client, llm_config_body(GPT_5, parameters={"reasoning_effort": "no-such-effort"}))
    assert_config_rejected(response, "parameters.reasoning_effort")
    accepted = user_client.post(
        "/api/llm-configs/", json=llm_config_body(GPT_5, parameters={"reasoning_effort": offered[0]}), expect=201
    ).json()
    assert accepted["parameters"] == {"reasoning_effort": offered[0]}


def test_unknown_parameter_is_refused(user_client: ApiClient) -> None:
    response = post_llm_config(user_client, llm_config_body(GPT_4O, parameters={"not_a_parameter": 1}))
    envelope = assert_config_rejected(response, "parameters.not_a_parameter")
    assert error_reasons(envelope, "parameters.not_a_parameter") == [UNKNOWN_KEY_REASON]


def test_parameter_the_model_does_not_take_is_refused(user_client: ApiClient, gpt_4o_parameter_schema: dict) -> None:
    # reasoning_effort is a catalog setting, but not one of gpt-4o's.
    assert "reasoning_effort" not in gpt_4o_parameter_schema
    response = post_llm_config(user_client, llm_config_body(GPT_4O, parameters={"reasoning_effort": "low"}))
    envelope = assert_config_rejected(response, "parameters.reasoning_effort")
    assert error_reasons(envelope, "parameters.reasoning_effort") == [UNKNOWN_KEY_REASON]


def test_parameters_that_are_not_an_object_are_refused(user_client: ApiClient) -> None:
    assert_config_rejected(post_llm_config(user_client, llm_config_body(GPT_4O, parameters=[1, 2])), "parameters")


def test_refused_config_is_not_stored(user_client: ApiClient) -> None:
    body = llm_config_body(GPT_4O, parameters={"not_a_parameter": 1})
    assert post_llm_config(user_client, body).status_code == 400
    stored = user_client.get("/api/llm-configs/", params={"custom_name": body["custom_name"]}).json()
    assert page_results(stored) == []


# Connection


def test_unknown_connection_field_is_refused(user_client: ApiClient) -> None:
    response = post_llm_config(user_client, llm_config_body(GPT_4O, connection={"bogus_field": "x"}))
    envelope = assert_config_rejected(response, "connection.bogus_field")
    assert error_reasons(envelope, "connection.bogus_field") == [UNKNOWN_KEY_REASON]


def test_connection_field_of_the_wrong_type_is_refused(user_client: ApiClient) -> None:
    assert_config_rejected(
        post_llm_config(user_client, llm_config_body(GPT_4O, connection={"base_url": 5})), "connection.base_url"
    )


def test_required_connection_field_is_asked_for(user_client: ApiClient) -> None:
    # azure is the provider that needs `base_url` (and takes any model name).
    azure_model = {"provider": "azure", "model_name": f"e2e-azure-{unique_suffix()}"}
    response = post_llm_config(user_client, llm_config_body(azure_model, connection={}))
    envelope = assert_config_rejected(response, "connection.base_url")
    assert error_reasons(envelope, "connection.base_url") == [REQUIRED_REASON]
    assert_config_rejected(
        post_llm_config(user_client, llm_config_body(azure_model, connection={"base_url": ""})), "connection.base_url"
    )


def test_required_connection_field_given_is_stored_as_sent(user_client: ApiClient) -> None:
    azure_model = {"provider": "azure", "model_name": f"e2e-azure-{unique_suffix()}"}
    connection = {"base_url": "https://example.invalid/openai", "api_version": "2024-02-01"}
    body = llm_config_body(azure_model, connection=connection)
    created = user_client.post("/api/llm-configs/", json=body, expect=201).json()
    assert created["connection"] == connection
    assert created["needs_review"] is False


# Model naming and flat fields


def test_unknown_provider_is_refused(user_client: ApiClient) -> None:
    response = post_llm_config(
        user_client, llm_config_body({"provider": "no-such-provider", "model_name": "any-model"})
    )
    envelope = assert_error(response, 400, "invalid")
    assert "provider" in envelope["message"]


def test_unknown_model_of_a_provider_without_custom_models_is_refused(user_client: ApiClient) -> None:
    response = post_llm_config(user_client, llm_config_body({"provider": "anthropic", "model_name": "no-such-model"}))
    envelope = assert_error(response, 400, "invalid")
    assert "model_name" in envelope["message"]


def test_pair_naming_another_model_than_model_is_refused(
    user_client: ApiClient, builtin_llm_models: list[dict]
) -> None:
    [gpt_4o] = [model for model in builtin_llm_models if model["name"] == "gpt-4o"]
    body = llm_config_body({"provider": "openai", "model_name": "gpt-4o-mini"}, model=gpt_4o["id"])
    envelope = assert_error(post_llm_config(user_client, body), 400, "invalid")
    assert "model" in envelope["message"]


@pytest.mark.parametrize("flat_field", ["temperature", "max_tokens", "base_url"])
def test_flat_fields_the_catalog_replaced_are_refused_by_name(user_client: ApiClient, flat_field: str) -> None:
    response = post_llm_config(user_client, llm_config_body(GPT_4O, **{flat_field: "x"}))
    envelope = assert_error(response, 400, "invalid")
    assert flat_field in envelope["message"]


def test_config_name_is_unique_in_the_organization(user_client: ApiClient, valid_config: dict) -> None:
    duplicate = post_llm_config(user_client, llm_config_body(GPT_4O, custom_name=valid_config["custom_name"]))
    assert_error(duplicate, 400, "invalid")


# Update and delete


def test_update_is_checked_against_the_catalog_and_changes_nothing_when_refused(user_client: ApiClient) -> None:
    config = user_client.post(
        "/api/llm-configs/", json=llm_config_body(GPT_4O, parameters={"temperature": 0.5}), expect=201
    ).json()
    path = f"/api/llm-configs/{config['id']}/"
    refused = user_client.patch(path, json={"parameters": {"temperature": 99}}, expect=None)
    assert_config_rejected(refused, "parameters.temperature")
    assert user_client.get(path).json()["parameters"] == {"temperature": 0.5}

    updated = user_client.patch(path, json={"parameters": {"temperature": 1.5, "max_tokens": 1000}}).json()
    assert updated["parameters"] == {"temperature": 1.5, "max_tokens": 1000}
    assert user_client.get(path).json()["parameters"] == {"temperature": 1.5, "max_tokens": 1000}


def test_update_of_the_connection_is_checked(user_client: ApiClient) -> None:
    config = user_client.post("/api/llm-configs/", json=llm_config_body(GPT_4O), expect=201).json()
    path = f"/api/llm-configs/{config['id']}/"
    assert_config_rejected(
        user_client.patch(path, json={"connection": {"bogus_field": "x"}}, expect=None), "connection.bogus_field"
    )
    updated = user_client.patch(path, json={"connection": {"base_url": "https://example.invalid/v1"}}).json()
    assert updated["connection"] == {"base_url": "https://example.invalid/v1"}


def test_rename_does_not_recheck_the_catalog(user_client: ApiClient) -> None:
    config = user_client.post("/api/llm-configs/", json=llm_config_body(GPT_4O), expect=201).json()
    new_name = f"e2e-renamed-config-{unique_suffix()}"
    renamed = user_client.patch(f"/api/llm-configs/{config['id']}/", json={"custom_name": new_name}).json()
    assert renamed["custom_name"] == new_name
    assert renamed["parameters"] == config["parameters"]


def test_config_is_deleted(user_client: ApiClient, superadmin_client: ApiClient) -> None:
    config = user_client.post("/api/llm-configs/", json=llm_config_body(GPT_4O), expect=201).json()
    path = f"/api/llm-configs/{config['id']}/"
    # The test role has no `llm_configs:delete`.
    assert_error(user_client.delete(path, expect=None), 403, "permission_denied")
    superadmin_client.delete(path, expect=204)
    assert_error(user_client.get(path, expect=None), 404, "not_found")


def test_other_organization_does_not_see_the_config(
    user_client: ApiClient, other_org_superadmin_client: ApiClient, valid_config: dict
) -> None:
    path = f"/api/llm-configs/{valid_config['id']}/"
    assert_error(other_org_superadmin_client.get(path, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.patch(path, json={"custom_name": "stolen"}, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.delete(path, expect=None), 404, "not_found")


# Extra headers and token prices (validation; test_llm_run_settings.py runs them)


@pytest.mark.parametrize(
    "extra_headers",
    [
        {"Bad Header": "x"},
        {"X-Number": 5},
        {"X-Line": "a\nb"},
        {"X-A": "1", "x-a": "2"},
    ],
    ids=["name-with-space", "non-string-value", "line-break", "duplicate-name"],
)
def test_invalid_extra_headers_are_refused(user_client: ApiClient, extra_headers: dict) -> None:
    response = post_llm_config(user_client, llm_config_body(GPT_4O, extra_headers=extra_headers))
    envelope = assert_error(response, 400, "invalid")
    assert "extra_headers" in envelope["message"]


def test_token_prices_must_be_set_together(user_client: ApiClient) -> None:
    only_input = post_llm_config(user_client, llm_config_body(GPT_4O, input_cost_per_token=0.001))
    envelope = assert_error(only_input, 400, "invalid")
    assert "output_cost_per_token" in envelope["message"]
    only_output = post_llm_config(user_client, llm_config_body(GPT_4O, output_cost_per_token=0.001))
    envelope = assert_error(only_output, 400, "invalid")
    assert "input_cost_per_token" in envelope["message"]


def test_negative_token_price_is_refused(user_client: ApiClient) -> None:
    response = post_llm_config(
        user_client, llm_config_body(GPT_4O, input_cost_per_token=-1, output_cost_per_token=0.001)
    )
    envelope = assert_error(response, 400, "invalid")
    assert "input_cost_per_token" in envelope["message"]


def test_update_cannot_leave_one_token_price_alone(user_client: ApiClient) -> None:
    config = user_client.post(
        "/api/llm-configs/",
        json=llm_config_body(GPT_4O, input_cost_per_token=0.001, output_cost_per_token=0.002),
        expect=201,
    ).json()
    path = f"/api/llm-configs/{config['id']}/"
    # A PATCH of one price is checked against the stored other one: both set stays valid.
    updated = user_client.patch(path, json={"input_cost_per_token": 0.003}).json()
    assert (updated["input_cost_per_token"], updated["output_cost_per_token"]) == (0.003, 0.002)
    refused = user_client.patch(path, json={"input_cost_per_token": None}, expect=None)
    assert_error(refused, 400, "invalid")
    cleared = user_client.patch(path, json={"input_cost_per_token": None, "output_cost_per_token": None}).json()
    assert (cleared["input_cost_per_token"], cleared["output_cost_per_token"]) == (None, None)


# Deprecated models


def deprecated_openai_model_names(client: ApiClient, builtin_llm_models: list[dict]) -> list[str]:
    """Names of built-in openai rows the catalog no longer offers: past their deprecation date.

    The picker leaves a model out once its deprecation date has passed, but `upload_models`
    keeps its row so configs on it keep working.
    """
    offered = {model["name"] for model in catalog_models(client, LLM_KIND, "openai") if not model["custom"]}
    return sorted(model["name"] for model in builtin_llm_models if model["name"] not in offered)


def test_config_on_a_deprecated_model_is_created_and_needs_review(
    user_client: ApiClient, builtin_llm_models: list[dict]
) -> None:
    candidates = deprecated_openai_model_names(user_client, builtin_llm_models)
    if not candidates:
        pytest.skip(f"no openai catalog model is past its deprecation date on {datetime.now(UTC).date()}")
    created = None
    for model_name in candidates[:5]:
        response = post_llm_config(user_client, llm_config_body({"provider": "openai", "model_name": model_name}))
        # A write checks the settings the model takes, not its date: a deprecated model is accepted
        # unless its default settings do not fit it (then the next candidate is tried).
        if response.status_code == 201:
            created = response.json()
            break
    assert created is not None, f"no deprecated model accepted a default config: {candidates[:5]}"
    assert created["needs_review"] is True
    assert DEPRECATED_REASON in created["review_reasons"]
    read_back = user_client.get(f"/api/llm-configs/{created['id']}/").json()
    assert read_back["needs_review"] is True
    assert DEPRECATED_REASON in read_back["review_reasons"]
    listed = user_client.get("/api/llm-configs/", params={"custom_name": created["custom_name"]}).json()
    assert [config["needs_review"] for config in page_results(listed)] == [True]
