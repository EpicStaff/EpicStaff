"""Tests for app.logging_utils — redaction of payloads, messages and exceptions."""

from __future__ import annotations

import copy
import logging
import re
import time

import httpx2
import pytest
from app import logging_utils
from app.logging_utils import (
    format_exception_for_log,
    redact,
    redact_messages,
    redact_payload,
    redact_secrets_in_text,
    redact_urls,
    redact_value,
    route_mcp_sdk_logs_to_loguru,
    summarize_validation_error,
    url_origin,
)
from loguru import logger
from pydantic import BaseModel, ValidationError

from tests.log_capture import assert_masked_exception, capture_logs_at, log_line_starting_with

_DIGEST_PATTERN = re.compile(r"^<redacted len=(\d+) digest=[0-9a-f]{12}>$")
_TEST_DIGEST_KEY = b"deterministic-test-key"

# Every substring pydantic adds to a rendered error that can echo the rejected input.
_PYDANTIC_LEAK_MARKERS = ("input_value", "input_type", "msg", "ctx", "url", "Input should")


@pytest.fixture
def fixed_digest_key(monkeypatch):
    monkeypatch.setattr(logging_utils, "_DIGEST_KEY", _TEST_DIGEST_KEY)


def test_redact_masks_nested_secrets():
    data = {
        "agents": [{"llm": {"config": {"api_key": "sk-secret", "model": "gpt-4o"}}}],
        "tools": [{"data": {"auth": "tok", "tool_name": "x"}}],
    }
    result = redact(data)

    assert result["agents"][0]["llm"]["config"]["api_key"] == "***"
    assert result["agents"][0]["llm"]["config"]["model"] == "gpt-4o"
    assert result["tools"][0]["data"]["auth"] == "***"
    assert result["tools"][0]["data"]["tool_name"] == "x"


def test_redact_preserves_non_secrets():
    data = {"name": "alice", "values": [1, 2, 3], "nested": {"count": 42}}
    result = redact(data)

    assert result == {"name": "alice", "values": [1, 2, 3], "nested": {"count": 42}}


def test_redact_none_secret_not_masked():
    data = {"api_key": None, "token": None, "name": "visible"}
    result = redact(data)

    assert result["api_key"] is None
    assert result["token"] is None
    assert result["name"] == "visible"


def test_redact_masks_storage_credentials():
    data = {
        "storage_credentials": {
            "access_key": "AKIAEXAMPLE",
            "secret_key": "super-secret-value",
            "endpoint": "http://minio:9000",
        },
        "storage_scope": "org-1",
    }
    result = redact(data)

    assert result["storage_credentials"]["access_key"] == "***"
    assert result["storage_credentials"]["secret_key"] == "***"
    assert result["storage_credentials"]["endpoint"] == "http://minio:9000"
    assert result["storage_scope"] == "org-1"


@pytest.mark.parametrize(
    ("key", "masked"),
    [
        ("openai_api_key", True),
        ("access_token", True),
        ("github_token", True),
        ("client_secret", True),
        ("x-api-key", True),
        ("db_password", True),
        ("API-KEY", True),
        ("Authorization", True),
        ("apiKey", True),
        ("APIKey", True),
        ("accessToken", True),
        ("clientSecret", True),
        ("privateKey", True),
        ("private_key", True),
        ("bearerToken", True),
        ("PassWord", True),
        ("apikey", True),
        ("accesstoken", True),
        ("Cookie", True),
        ("credentials", True),
        ("basic_auth", True),
        ("Proxy-Authorization", True),
        ("max_tokens", False),
        ("maxTokens", False),
        ("token_usage", False),
        ("prompt_tokens", False),
        ("author", False),
        ("sort_key", False),
        ("query", False),
    ],
)
def test_redact_masks_a_value_by_its_key_name(key, masked):
    assert redact({key: "value"}) == {key: "***" if masked else "value"}


# Built from parts so CI's secret-scan (which ignores gitleaks:allow) does not flag these test inputs.
_CURL_CMD = "curl"
_FAKE_JWT = "eyJ0eXAi.e30.sig"
_FAKE_PASS = "hunter2"
_PEM_BEGIN = "-----BEGIN RSA " "PRIVATE KEY-----"
_PEM_END = "-----END RSA " "PRIVATE KEY-----"
_PEM_PLAIN_BEGIN = "-----BEGIN " "PRIVATE KEY-----"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://x.io/data?api_key=sk-abc", "https://x.io/data?api_key=***"),
        (
            f"{_CURL_CMD} -H 'Authorization: Bearer {_FAKE_JWT}' https://x.io",
            f"{_CURL_CMD} -H 'Authorization: ***' https://x.io",
        ),
        ("?token=abc&page=2", "?token=***&page=2"),
        ("deploy --api-key=abc --region=eu", "deploy --api-key=*** --region=eu"),
        ("X-Api-Key: abc", "X-Api-Key: ***"),
        ("Accept: text/plain X-Api-Key: abc", "Accept: text/plain X-Api-Key: ***"),
        ("https://user:pw@host/x", "https://***@host/x"),
        ("use Bearer eyJ0eXAi.e30.sig here", "use Bearer *** here"),
        ("OPENAI_API_KEY=sk-abc python run.py", "OPENAI_API_KEY=*** python run.py"),
        # Quoted values, spaces around the separator.
        ("export OPENAI_API_KEY='sk-abc123'", "export OPENAI_API_KEY='***'"),
        ('API_KEY = "sk-abc123"', 'API_KEY = "***"'),
        ("client = OpenAI(api_key='sk-abc123')", "client = OpenAI(api_key='***')"),
        ("params={'api_key': 'abcdef'}", "params={'api_key': '***'}"),
        ('password: "hunter2"', 'password: "***"'),
        ("Authorization: 'Bearer abcdef'", "Authorization: '***'"),
        ("password = hunter2", "password = ***"),
        # A harmless name does not swallow the pairs after it.
        ("Server=x;Password=hunter2;", "Server=x;Password=***;"),
        ("url=https://api.x.com/v1?api_key=abc123", "url=https://api.x.com/v1?api_key=***"),
        ("host=x,password=y", "host=x,password=***"),
        ("a=1;password=hunter2", "a=1;password=***"),
        # CLI flags.
        ("--password secret", "--password ***"),
        ("--password 'secret'", "--password '***'"),
        ("mysql --host db --api-key abc123 --verbose", "mysql --host db --api-key *** --verbose"),
        (f"{_CURL_CMD} -u admin:{_FAKE_PASS} https://x", f"{_CURL_CMD} -u admin:*** https://x"),
        ("curl --user 'admin:hunter2' https://x", "curl --user 'admin:***' https://x"),
        # PEM private keys.
        (f"{_PEM_BEGIN}\nMIIabc\n{_PEM_END}\nnext", "***\nnext"),
        (f"privateKey: {_PEM_PLAIN_BEGIN}\nMIIabc", "privateKey: ***"),
        # Kept as they are.
        ("max_tokens=5", "max_tokens=5"),
        ("page=2", "page=2"),
        ("https://example.com/a?page=2", "https://example.com/a?page=2"),
        ("author: Bob", "author: Bob"),
        ("what does the basic plan include?", "what does the basic plan include?"),
        ("The weather in Paris is mild today.", "The weather in Paris is mild today."),
        ('She said "it\'s fine" and left.', 'She said "it\'s fine" and left.'),
        ("--verbose --output 'file.txt'", "--verbose --output 'file.txt'"),
        ("--password --verbose", "--password --verbose"),
    ],
)
def test_redact_secrets_in_text_masks_only_the_named_secret(text, expected):
    assert redact_secrets_in_text(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("A" * 50_000 + "a" * 50_000, "A" * 50_000 + "a" * 50_000, id="unbroken-run"),
        pytest.param("k: 1, " * 5_000, "k: 1, " * 5_000, id="many-headers-on-one-line"),
        pytest.param("a:" * 50_000, "a:" * 50_000, id="many-colons"),
        pytest.param(
            "k: 1, " * 5_000 + "token: abc", "k: 1, " * 5_000 + "token: ***", id="secret-after-many-headers"
        ),
        pytest.param("a=1;" * 25_000, "a=1;" * 25_000, id="many-assignments"),
        pytest.param("a='" * 30_000, "a='" * 30_000, id="many-quoted-names"),
        pytest.param("password='" + "\\'" * 50_000, "password='***", id="unclosed-escaped-secret"),
        pytest.param("--a " * 25_000, "--a " * 25_000, id="many-flags"),
        pytest.param("-u " * 30_000, "-u " * 30_000, id="many-curl-users"),
        pytest.param("-----BEGIN " + "A" * 100_000, "-----BEGIN " + "A" * 100_000, id="unterminated-pem-header"),
        pytest.param(_PEM_PLAIN_BEGIN * 5_000, "***", id="many-pem-headers"),
    ],
)
def test_redact_secrets_in_text_scans_long_input_in_linear_time(text, expected):
    # A quadratic scan takes over a minute on these and a recursive one runs out of
    # stack; a linear one takes well under a second.
    started = time.perf_counter()
    assert redact_secrets_in_text(text) == expected
    assert time.perf_counter() - started < 3.0


def test_redact_value_reports_length_and_digest_format():
    match = _DIGEST_PATTERN.match(redact_value("test"))

    assert match is not None
    assert match.group(1) == "4"


def test_redact_value_none():
    assert redact_value(None) == "<none>"


@pytest.mark.parametrize(
    "value",
    [
        "sk-live-abcdef",
        {"api_key": "sk-live-abcdef"},
        ["sk-live-abcdef"],
        123,
        b"sk-live-abcdef",
        ("sk-live-abcdef",),
    ],
)
def test_redact_value_never_leaks_the_value(value, fixed_digest_key):
    summary = redact_value(value)

    assert _DIGEST_PATTERN.match(summary) is not None
    assert str(value) not in summary


def test_redact_value_is_stable_for_equal_input():
    assert redact_value("secret") == redact_value("secret")
    assert redact_value("secret") != redact_value("secrez")


def test_redact_value_digest_depends_on_the_key(monkeypatch):
    with_one_key = redact_value("a longer piece of content")
    monkeypatch.setattr(logging_utils, "_DIGEST_KEY", _TEST_DIGEST_KEY)

    assert redact_value("a longer piece of content") != with_one_key


def test_redact_value_key_never_appears_in_output(fixed_digest_key):
    assert _TEST_DIGEST_KEY.decode() not in redact_value(_TEST_DIGEST_KEY.decode())


def test_redact_messages_redacts_content_and_tool_arguments():
    system_prompt = "You are a helpful agent for ACME."
    tool_arguments = '{"query": "patient record 42"}'
    messages = [
        {"role": "system", "content": system_prompt},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "search",
                        "arguments": tool_arguments,
                    },
                }
            ],
        },
    ]

    result = redact_messages(messages)

    assert result[0]["content"] == redact_value(system_prompt)
    assert result[1]["content"] == "<none>"
    tool_call = result[1]["tool_calls"][0]
    assert tool_call["function"]["name"] == "search"
    assert tool_call["function"]["arguments"] == redact_value(tool_arguments)
    assert tool_arguments not in str(result)
    assert system_prompt not in str(result)


def test_redact_messages_digests_a_nested_dict_value():
    messages = [{"role": "user", "content": "hi", "headers": {"Authorization": "Bearer x"}}]

    result = redact_messages(messages)

    assert result[0]["headers"] == redact_value({"Authorization": "Bearer x"})
    assert "Bearer x" not in str(result)


def test_redact_messages_does_not_mutate_input():
    messages = [
        {
            "role": "assistant",
            "content": "original text",
            "tool_calls": [
                {"function": {"name": "search", "arguments": '{"query": "q"}'}}
            ],
        }
    ]
    snapshot = copy.deepcopy(messages)

    redact_messages(messages)

    assert messages == snapshot


def test_redact_messages_masks_an_unrecognized_key_by_default():
    sensitive_value = "patient record 42"
    messages = [{"role": "user", "content": "hi", "some_new_field": sensitive_value}]

    result = redact_messages(messages)

    assert result[0]["some_new_field"] == redact_value(sensitive_value)
    assert sensitive_value not in str(result)


def test_redact_messages_handles_multimodal_content_blocks():
    text_block = "describe this invoice"
    image_url = "https://x/secret.png"
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": text_block},
                {"type": "image_url", "image_url": {"url": image_url}},
            ],
        }
    ]

    result = redact_messages(messages)

    assert isinstance(result[0]["content"], str)
    assert text_block not in result[0]["content"]
    assert image_url not in result[0]["content"]


def test_redact_messages_tool_call_id_type_pass_through():
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_abc123",
                    "type": "function",
                    "function": {
                        "name": "search",
                        "arguments": '{"query": "secret_data"}',
                    },
                }
            ],
        }
    ]

    result = redact_messages(messages)

    tool_call = result[0]["tool_calls"][0]
    assert tool_call["id"] == "call_abc123"
    assert tool_call["type"] == "function"


def test_redact_messages_tool_call_unrecognized_key_masked():
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "metadata": "internal tracking code",
                    "function": {
                        "name": "search",
                        "arguments": "{}",
                    },
                }
            ],
        }
    ]

    result = redact_messages(messages)

    tool_call = result[0]["tool_calls"][0]
    assert tool_call["id"] == "call_1"
    assert tool_call["type"] == "function"
    assert tool_call["metadata"] == redact_value("internal tracking code")
    assert "internal tracking code" not in str(result)


def test_redact_messages_message_not_a_dict_is_digested():
    sensitive_value = "patient record 42"
    messages = [sensitive_value]

    result = redact_messages(messages)

    assert result[0] == redact_value(sensitive_value)
    assert sensitive_value not in str(result)


def test_redact_messages_tool_calls_not_a_list_is_digested():
    sensitive_value = "patient record 42"
    messages = [{"role": "assistant", "content": None, "tool_calls": sensitive_value}]

    result = redact_messages(messages)

    assert result[0]["tool_calls"] == redact_value(sensitive_value)
    assert sensitive_value not in str(result)


def test_redact_messages_tool_call_entry_not_a_dict_is_digested():
    sensitive_value = "patient record 42"
    messages = [{"role": "assistant", "content": None, "tool_calls": [sensitive_value]}]

    result = redact_messages(messages)

    assert result[0]["tool_calls"][0] == redact_value(sensitive_value)
    assert sensitive_value not in str(result)


def test_redact_messages_tool_call_function_only_name_passes_through():
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "search",
                        "role": "leaked-role",
                        "tool_call_id": "leaked-tcid",
                    },
                }
            ],
        }
    ]

    result = redact_messages(messages)

    function = result[0]["tool_calls"][0]["function"]
    assert function["name"] == "search"
    assert function["role"] == redact_value("leaked-role")
    assert function["tool_call_id"] == redact_value("leaked-tcid")
    assert "leaked-role" not in str(result)
    assert "leaked-tcid" not in str(result)


def test_redact_messages_tool_call_missing_function_is_digested_wholesale():
    messages = [{"role": "assistant", "content": None, "tool_calls": [{"id": "call_1"}]}]

    result = redact_messages(messages)

    assert result[0]["tool_calls"][0] == redact_value({"id": "call_1"})


def test_redact_messages_tool_call_function_not_a_dict_is_digested():
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "call_1", "type": "function", "function": '{"query": "secret"}'}
            ],
        }
    ]

    result = redact_messages(messages)

    tool_call = result[0]["tool_calls"][0]
    assert tool_call == redact_value(
        {"id": "call_1", "type": "function", "function": '{"query": "secret"}'}
    )
    assert "secret" not in str(result)


@pytest.mark.parametrize(
    ("payload", "passthrough", "expected_kept", "expected_masked"),
    [
        (
            {"request_key": "sensitive data", "other": "data"},
            {"request_key"},
            ["request_key"],
            ["other"],
        ),
        (
            {"key1": "value1", "key2": "value2", "secret": "hidden"},
            {"key1", "key2"},
            ["key1", "key2"],
            ["secret"],
        ),
        (
            {"data": "sensitive", "info": "confidential"},
            set(),
            [],
            ["data", "info"],
        ),
        (
            {"key": None, "other": "data"},
            {"key"},
            ["key"],
            ["other"],
        ),
        (
            {"id": "req_123", "missing": None, "config": {"api_key": "sk-secret"}},
            {"id"},
            ["id"],
            ["missing", "config"],
        ),
        (
            {
                "id": "req_123",
                "config": {"api_key": "sk-secret", "debug": False},
                "data": [1, 2, 3],
            },
            {"id"},
            ["id"],
            ["config", "data"],
        ),
    ],
    ids=[
        "one_passthrough_key",
        "multiple_passthrough_keys",
        "empty_passthrough_masks_everything",
        "none_under_a_passthrough_key_stays_none",
        "none_under_a_masked_key_becomes_none_marker",
        "complex_values_are_digested",
    ],
)
def test_redact_payload_keeps_passthrough_keys_and_masks_the_rest(
    payload, passthrough, expected_kept, expected_masked
):
    result = redact_payload(payload, passthrough=passthrough)

    assert set(result) == set(payload)
    for key in expected_kept:
        assert result[key] == payload[key]
    for key in expected_masked:
        assert result[key] == redact_value(payload[key])
        if payload[key] is not None:
            assert str(payload[key]) not in result[key]


def test_redact_payload_does_not_mutate_input():
    payload = {"key": "value", "secret": "hidden"}
    snapshot = copy.deepcopy(payload)

    redact_payload(payload, passthrough={"key"})

    assert payload == snapshot


def test_redact_payload_non_dict_input_is_digested():
    sensitive_value = "not a dictionary"

    result = redact_payload(sensitive_value, passthrough={"key"})

    assert result == redact_value(sensitive_value)
    assert sensitive_value not in result


class _CodeTask(BaseModel):
    venv_id: str
    secrets: dict[str, str]
    storage_credentials: dict[str, str] | None = None


def _validation_error(**overrides) -> ValidationError:
    payload = {"venv_id": "venv-1", "secrets": {}}
    payload.update(overrides)
    with pytest.raises(ValidationError) as raised:
        _CodeTask(**payload)
    return raised.value


def test_summarize_validation_error_reports_type_and_location():
    error = _validation_error(secrets="sk-live-abcdef")

    summary = summarize_validation_error(error)

    assert summary.startswith("ValidationError:")
    assert "dict_type at secrets" in summary
    assert "1 error(s)" in summary


def test_summarize_validation_error_does_not_leak_the_rejected_input():
    secret_value = "sk-live-abcdef-super-secret"

    summary = summarize_validation_error(_validation_error(secrets=secret_value))

    assert secret_value not in summary
    assert "sk-live" not in summary


def test_summarize_validation_error_omits_pydantic_rendering_markers():
    summary = summarize_validation_error(
        _validation_error(secrets="sk-live-abcdef", storage_credentials=["not", "a", "dict"])
    )

    for marker in _PYDANTIC_LEAK_MARKERS:
        assert marker not in summary


def test_summarize_validation_error_reports_every_failure():
    summary = summarize_validation_error(
        _validation_error(venv_id=42, secrets="sk-live-abcdef")
    )

    assert "2 error(s)" in summary
    assert "at venv_id" in summary
    assert "at secrets" in summary


def test_summarize_validation_error_joins_a_nested_location():
    summary = summarize_validation_error(_validation_error(secrets={"OPENAI_API_KEY": 123}))

    assert "at secrets.OPENAI_API_KEY" in summary


def test_summarize_validation_error_locations_name_the_secret_key_not_its_value():
    """Accepted limitation: a dict field's key reaches the log, its value never does."""
    summary = summarize_validation_error(
        _validation_error(secrets={"OPENAI_API_KEY": ["sk-live-abcdef"]})
    )

    assert "OPENAI_API_KEY" in summary
    assert "sk-live-abcdef" not in summary


class _UnreadableValidationError(Exception):
    """Stands in for a validation error whose entries cannot be read."""

    def errors(self):
        raise RuntimeError("entries unavailable")

    def __str__(self):
        raise RuntimeError("str is broken too")


def test_summarize_validation_error_fails_closed_to_the_class_name():
    assert summarize_validation_error(_UnreadableValidationError()) == "_UnreadableValidationError"


class _EntriesMissingType(Exception):
    def errors(self):
        return [{"loc": ("secrets",), "input": "sk-live-abcdef"}]


def test_summarize_validation_error_fails_closed_when_an_entry_lacks_a_key():
    summary = summarize_validation_error(_EntriesMissingType())

    assert summary == "_EntriesMissingType"
    assert "sk-live-abcdef" not in summary


@pytest.mark.parametrize(
    ("error", "expected_class"),
    [
        (ValueError("secret-bearing message sk-live-abcdef"), "ValueError"),
        (KeyError("api_key"), "KeyError"),
        (RuntimeError(""), "RuntimeError"),
        (TimeoutError(), "TimeoutError"),
    ],
    ids=["value_error", "key_error", "empty_message", "no_message"],
)
def test_format_exception_for_log_is_the_class_name_and_a_digest(error, expected_class):
    assert format_exception_for_log(error) == f"{expected_class}: {redact_value(str(error))}"


def test_format_exception_for_log_digest_follows_the_class_name():
    formatted = format_exception_for_log(ValueError("sk-live-abcdef"))

    class_name, _, digest = formatted.partition(": ")
    assert class_name == "ValueError"
    assert _DIGEST_PATTERN.match(digest) is not None


def test_format_exception_for_log_does_not_leak_the_message():
    secret_value = "Bearer sk-live-abcdef"

    formatted = format_exception_for_log(RuntimeError(f"request failed: {secret_value}"))

    assert secret_value not in formatted
    assert "sk-live" not in formatted


def test_format_exception_for_log_carries_no_stack_frames():
    try:
        raise ValueError("sk-live-abcdef")
    except ValueError as error:
        formatted = format_exception_for_log(error)

    assert "Traceback" not in formatted
    assert __file__ not in formatted
    assert "line " not in formatted


class _BrokenStr(Exception):
    def __str__(self):
        raise RuntimeError("cannot stringify")


def test_format_exception_for_log_fails_closed_on_a_broken_str():
    assert format_exception_for_log(_BrokenStr()) == "_BrokenStr"


def test_format_exception_for_log_reports_a_validation_error_class():
    formatted = format_exception_for_log(_validation_error(secrets="sk-live-abcdef"))

    assert formatted.startswith("ValidationError: ")
    assert "sk-live-abcdef" not in formatted
    for marker in _PYDANTIC_LEAK_MARKERS:
        assert marker not in formatted


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "for url 'http://agent:pw@host:8080/mcp/sk-1/sse?api_key=k#frag' failed",
            "for url 'http://host:8080 failed",
        ),
        (
            "Redirect to https://host/mcp/sk-1/ not followed",
            "Redirect to https://host not followed",
        ),
        ("http://agent:p@ss@host/sse", "http://host"),
        ("https://host/users/@me", "https://host"),
        ("http://host?api_key=k", "http://host"),
        ("HTTPS://Host/sk-1", "HTTPS://Host"),
        ("http://[::1]:8000/sse", "http://[::1]:8000"),
        ("from http://a/sk-1 to https://b/sk-2.", "from http://a to https://b"),
        ("no url here: host/sk-1", "no url here: host/sk-1"),
        ("xhttps://host/sk-1 _https://h/sk-2", "xhttps://host _https://h"),
        ("https://agent:pa'ss@host/mcp/sk-1/sse", "https://host"),
        ('https://agent:pa"ss@host/mcp/sk-1/sse', "https://host"),
        ("for url 'https://host/mcp/it's/sk-1' failed", "for url 'https://host failed"),
    ],
    ids=[
        "every-part",
        "inside-a-sentence",
        "at-sign-in-password",
        "at-sign-in-path",
        "query-only",
        "upper-case-scheme",
        "ipv6",
        "two-urls",
        "no-url",
        "scheme-glued-to-a-word",
        "single-quote-in-password",
        "double-quote-in-password",
        "single-quote-in-path",
    ],
)
def test_redact_urls_keeps_only_each_url_origin(text, expected):
    assert redact_urls(text) == expected


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://agent:pw@host:8080/mcp/sk-1/sse?api_key=k#frag", "http://host:8080"),
        ("https://agent:p@ss@host/sse", "https://host"),
        ("https://agent:pa'ss@host/mcp/sk-1/sse", "https://host"),
        ('https://agent:pa"ss@host/mcp/sk-1/sse', "https://host"),
        ("https://host/mcp/it's/sk-1", "https://host"),
        ("http://[::1]:8000/sse", "http://[::1]:8000"),
        ("https://host", "https://host"),
        (httpx2.URL("http://host:9000/mcp/sk-1?api_key=k"), "http://host:9000"),
    ],
    ids=[
        "every-part",
        "at-sign-in-password",
        "single-quote-in-password",
        "double-quote-in-password",
        "single-quote-in-path",
        "ipv6",
        "origin-only",
        "httpx2-url",
    ],
)
def test_url_origin_keeps_only_the_origin(url, expected):
    assert url_origin(url) == expected


# The mcp SDK's log records, routed as main() routes them (the root conftest does it once
# per session; routing again here is a no-op unless the idempotence breaks).


def _pydantic_error_quoting(value: str) -> ValidationError:
    class _Notification(BaseModel):
        level: int

    try:
        _Notification(level=value)
    except ValidationError as error:
        return error
    raise AssertionError("expected a ValidationError")


def test_an_sdk_exception_is_logged_as_class_name_and_digest_only():
    payload_marker = "SERVER-PAYLOAD-SECRET-1122"
    route_mcp_sdk_logs_to_loguru()

    with capture_logs_at("WARNING") as logs:
        logging.getLogger("client").warning(
            "Failed to validate notification: %s",
            "notifications/message",
            exc_info=_pydantic_error_quoting(payload_marker),
        )

    line = log_line_starting_with(logs, "Failed to validate notification: ")
    assert line.startswith("Failed to validate notification: notifications/message: ")
    assert_masked_exception(line, "ValidationError")
    assert payload_marker not in line
    assert "Traceback" not in line


def test_routing_the_sdk_logs_twice_forwards_each_record_once():
    route_mcp_sdk_logs_to_loguru()
    route_mcp_sdk_logs_to_loguru()

    with capture_logs_at("WARNING") as logs:
        logging.getLogger("mcp.client.sse").warning("endpoint refused")

    assert log_line_starting_with(logs, "endpoint refused") == "endpoint refused"


def test_sdk_debug_and_info_records_are_never_forwarded(caplog):
    # Even when something lowers the root logger's level: the SDK's DEBUG lines carry
    # tool arguments and results.
    caplog.set_level(logging.DEBUG)
    route_mcp_sdk_logs_to_loguru()

    with capture_logs_at("DEBUG") as logs:
        sdk_logger = logging.getLogger("mcp.client.streamable_http")
        sdk_logger.debug("Sending client message: TOOL-ARGUMENTS")
        sdk_logger.info("SSE message: TOOL-RESULT")

    assert logs == []


def test_an_unrenderable_sdk_record_is_logged_as_a_fixed_line():
    route_mcp_sdk_logs_to_loguru()

    with capture_logs_at("WARNING") as logs:
        logging.getLogger("mcp.client.sse").warning("%d events", "not-a-number")

    assert log_line_starting_with(logs, "unrenderable") == "unrenderable mcp.client.sse log record"


def test_a_forwarded_sdk_line_names_the_sdk_logger_and_call_site():
    route_mcp_sdk_logs_to_loguru()
    lines: list[str] = []
    sink_id = logger.add(lines.append, level="WARNING", format="{name}:{function} {message}")
    try:
        logging.getLogger("mcp.client.sse").warning("endpoint refused")
    finally:
        logger.remove(sink_id)

    assert lines == [
        "mcp.client.sse:test_a_forwarded_sdk_line_names_the_sdk_logger_and_call_site "
        "endpoint refused\n"
    ]
