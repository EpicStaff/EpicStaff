from dataclasses import replace

import pytest
from ai_models.domain.catalog import Catalog
from ai_models.domain.specs import ModelKind
from ai_models.management.commands import build_model_catalog
from django.core.management import call_command


def test_committed_catalog_is_complete_and_current():
    with pytest.raises(SystemExit) as exit_info:
        call_command("build_model_catalog", "--check")
    assert exit_info.value.code in (None, 0)


def test_check_fails_on_a_stale_catalog_and_leaves_it_as_it_is(tmp_path, monkeypatch, capsys):
    committed = Catalog.from_json(build_model_catalog.CATALOG_PATH.read_text())
    stale_text = replace(committed, litellm_version="0.0.1").to_json() + "\n"
    stale_path = tmp_path / "catalog.json"
    stale_path.write_text(stale_text)
    monkeypatch.setattr(build_model_catalog, "CATALOG_PATH", stale_path)

    with pytest.raises(SystemExit) as exit_info:
        call_command("build_model_catalog", "--check")

    assert exit_info.value.code == 1
    assert "CatalogUpToDateRule" in capsys.readouterr().err
    assert stale_path.read_text() == stale_text


@pytest.mark.parametrize(
    ("provider", "model_name"),
    [
        ("typesafe", "typesafe/jev-1.14.0"),
        ("typesafe", "typesafe/jev-1.13.0"),
        ("openai", "gpt-6-luna"),
    ],
)
def test_every_model_system_one_runs_is_a_decision_model_without_settings(provider, model_name):
    committed = Catalog.from_json(build_model_catalog.CATALOG_PATH.read_text())

    assert committed.models[ModelKind.DECISION][provider][model_name].parameter_names == ()


def _llm_parameter_names(provider: str, model_name: str) -> set[str]:
    committed = Catalog.from_json(build_model_catalog.CATALOG_PATH.read_text())
    return set(committed.models[ModelKind.LLM][provider][model_name].parameter_names)


@pytest.mark.parametrize(
    ("provider", "model_name", "offered"),
    [
        ("anthropic", "claude-sonnet-4-5", True),
        ("vertex_ai", "vertex_ai/claude-sonnet-4-5", True),
        ("azure_ai", "azure_ai/claude-sonnet-4-5", True),
        ("bedrock", "anthropic.claude-sonnet-4-5-20250929-v1:0", True),
        ("bedrock", "us.anthropic.claude-opus-4-7", True),
        ("bedrock", "meta.llama3-3-70b-instruct-v1:0", False),
        ("bedrock", "amazon.nova-pro-v1:0", False),
        ("openai", "gpt-4o", False),
        # Claude behind a gateway does not take Anthropic's cache_control.
        ("databricks", "databricks/databricks-claude-sonnet-4-5", False),
        ("github_copilot", "github_copilot/claude-sonnet-4.6", False),
        # Older Claude litellm lists the parameter for but does not flag supports_prompt_caching.
        ("bedrock", "anthropic.claude-3-5-sonnet-20240620-v1:0", False),
        ("bedrock", "anthropic.claude-v2:1", False),
        ("vertex_ai", "vertex_ai/claude-3-5-sonnet", False),
    ],
)
def test_prompt_caching_is_offered_exactly_on_claude_that_takes_it(provider, model_name, offered):
    assert ("cache_control" in _llm_parameter_names(provider, model_name)) is offered


@pytest.mark.parametrize(
    ("model_name", "settings_before_prompt_caching"),
    [
        # Opus 4.7 refuses sampling, on the Invoke route as on Converse.
        ("us.anthropic.claude-opus-4-7", {"max_tokens", "reasoning_effort", "stop"}),
        (
            "anthropic.claude-sonnet-4-5-20250929-v1:0",
            {"max_tokens", "reasoning_effort", "stop", "temperature", "top_p"},
        ),
    ],
)
def test_bedrock_claude_gains_no_setting_but_prompt_caching(model_name, settings_before_prompt_caching):
    parameter_names = _llm_parameter_names("bedrock", model_name)

    assert parameter_names - {"cache_control"} <= settings_before_prompt_caching
