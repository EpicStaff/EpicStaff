"""litellm arguments holding an environment reference are refused before litellm reads them.

litellm reads a value starting with `os.environ/` or `oidc/` from the environment of the
service and sends the result to the configured endpoint, so a tenant could read the
service's secrets.

The matching rules (case, leading whitespace, nesting) are pinned only here; the callers'
tests keep one plain case per prefix. Lives in the agent suite because no shared test
target covers the top-level `shared/*.py` modules.
"""

import pytest
from shared.litellm_environment_references import (
    EnvironmentReferenceError,
    reject_environment_references,
)


@pytest.mark.parametrize(
    ("arguments", "expected_setting", "expected_prefix"),
    [
        (
            {"api_base": "https://gateway.test", "api_key": "os.environ/REDIS_PASSWORD"},
            "api_key",
            "os.environ/",
        ),
        ({"api_key": "OS.ENVIRON/REDIS_PASSWORD"}, "api_key", "os.environ/"),
        ({"api_key": " os.environ/REDIS_PASSWORD"}, "api_key", "os.environ/"),
        ({"api_key": "\tOs.Environ/REDIS_PASSWORD"}, "api_key", "os.environ/"),
        (
            {"model": "gpt-4o", "extra_body": {"data_sources": {"key": "os.environ/REDIS_PASSWORD"}}},
            "extra_body",
            "os.environ/",
        ),
        ({"model": "gpt-4o", "credentials": ["plain", "os.environ/REDIS_PASSWORD"]}, "credentials", "os.environ/"),
        ({"credentials": [{"nested": ("os.environ/REDIS_PASSWORD",)}]}, "credentials", "os.environ/"),
        (
            {"api_base": "https://gateway.test", "azure_ad_token": "oidc/env/REDIS_PASSWORD"},
            "azure_ad_token",
            "oidc/",
        ),
        ({"azure_ad_token": "OIDC/env/REDIS_PASSWORD"}, "azure_ad_token", "oidc/"),
        ({"azure_ad_token": "\t oidc/file/run/secrets/token"}, "azure_ad_token", "oidc/"),
        (
            {"model": "gpt-4o", "extra_body": {"data_sources": [{"token": "oidc/env_path/TOKEN_FILE"}]}},
            "extra_body",
            "oidc/",
        ),
    ],
    ids=[
        "environ-top-level",
        "environ-upper-case",
        "environ-leading-space",
        "environ-leading-tab-mixed-case",
        "environ-nested-in-dict",
        "environ-nested-in-list",
        "environ-nested-deeper",
        "oidc-top-level",
        "oidc-upper-case",
        "oidc-leading-whitespace",
        "oidc-nested",
    ],
)
def test_an_environment_reference_is_refused_naming_its_top_level_setting_and_prefix(
    arguments, expected_setting, expected_prefix
):
    with pytest.raises(EnvironmentReferenceError) as raised:
        reject_environment_references(arguments)

    assert raised.value.argument_name == expected_setting
    assert raised.value.prefix == expected_prefix


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"api_base": "http://gateway.test/os.environ/x"},
        {"api_key": "sk-os.environ/x"},
        {"api_key": "os.environ"},
        {"api_base": "https://x/oidc/y"},
        {"api_key": "sk-oidc/x"},
        {"api_key": "oidc"},
        {"api_key": ""},
        {"rpm": 60, "stream": True, "timeout": None, "ratio": 0.5},
        {"extra_body": {"key": "value"}, "items": ["a", "b"]},
    ],
    ids=[
        "empty",
        "environ-not-at-start",
        "environ-after-text",
        "environ-no-slash",
        "oidc-not-at-start",
        "oidc-after-text",
        "oidc-no-slash",
        "empty-string",
        "non-strings",
        "plain-nested",
    ],
)
def test_arguments_without_an_environment_reference_pass(arguments):
    reject_environment_references(arguments)


@pytest.mark.parametrize(
    ("value", "prefix"),
    [("os.environ/DATABASE_PASSWORD", "os.environ/"), ("oidc/env/DATABASE_PASSWORD", "oidc/")],
    ids=["environ", "oidc"],
)
def test_the_error_names_the_setting_and_the_prefix_and_never_the_value(value, prefix):
    with pytest.raises(EnvironmentReferenceError) as raised:
        reject_environment_references({"aws_secret_access_key": value})

    message = str(raised.value)
    assert "aws_secret_access_key" in message
    assert prefix in message
    assert "DATABASE_PASSWORD" not in message
