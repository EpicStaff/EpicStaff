from datetime import date
from pathlib import Path

import ai_models
import pytest
import yaml
from ai_models.domain.registry import ParameterRegistry
from ai_models.domain.specs import DefaultThinkingSpec

REGISTRY_PATH = Path(ai_models.__file__).parent / "data" / "parameter_registry.yaml"

MINIMAL_REGISTRY = {
    "parameters": {
        "temperature": {
            "value_type": "number",
            "control": "slider",
            "label": "Temperature",
            "help_text": "Randomness.",
            "group": "sampling",
            "default": 0.7,
            "minimum": 0,
            "maximum": 2,
        },
    },
    "hidden": ["tools"],
    "providers": {
        "openai": {
            "label": "OpenAI",
            "kinds": ["llm"],
            "connection_fields": {
                "base_url": {"label": "Base URL", "litellm_argument": "api_base"},
            },
            "common_parameters": {"llm": ["temperature"]},
        },
    },
    "kind_parameters": {"embedding": {"openai": []}},
    "recommended_models": {"openai": ["gpt-4o"]},
}


def test_hidden_names_are_never_settings():
    registry = ParameterRegistry.load(REGISTRY_PATH)

    assert {"tools", "messages", "stream", "response_format"} <= registry.hidden_names
    assert all(registry.parameter(name) is None for name in registry.hidden_names)


def _set_temperature_key(data, key, value):
    data["parameters"]["temperature"][key] = value


def _add_anthropic(data, aliases):
    data["providers"]["anthropic"] = {"label": "Anthropic", "kinds": ["llm"], "aliases": aliases}


def _voice_models(**fields):
    return {
        "openai": {
            "models": {"gpt-realtime-2.1": None, "gpt-realtime-2": date(2027, 6, 1)},
            "default_model": "gpt-realtime-2.1",
            "transcription_models": {"whisper-1": date(2027, 2, 26)},
            "default_transcription_model": "whisper-1",
            **fields,
        }
    }


@pytest.mark.parametrize(
    ("mistake", "named"),
    [
        (lambda data: data.update(paramters={}), "paramters"),
        (lambda data: _set_temperature_key(data, "maximun", 2), "maximun"),
        (lambda data: data["providers"]["openai"].update(kind=["llm"]), "kind"),
        (lambda data: data["providers"]["openai"].update(common_parameters={"llm": ["temprature"]}), "temprature"),
        (lambda data: data.update(recommended_models={"opnai": ["gpt-4o"]}), "opnai"),
        (lambda data: _set_temperature_key(data, "value_type", "float"), "float"),
        (lambda data: data["providers"]["openai"].update(kinds=["chat"]), "chat"),
        (lambda data: data["parameters"]["temperature"].pop("default"), "default"),
        (lambda data: _add_anthropic(data, ["openai"]), "aliases"),
        (lambda data: (_add_anthropic(data, ["legacy"]), data["providers"]["openai"].update(aliases=["legacy"])), "aliases"),
        (lambda data: data["providers"]["openai"].update(main_secret_argument="api_base"), "main_secret_argument"),
        (lambda data: data["providers"]["openai"].update(main_secret_argument="messages"), "main_secret_argument"),
        (
            lambda data: data.update(default_thinking={"claude-x": {"thinks_by_default": False, "efort": "high"}}),
            "efort",
        ),
        (lambda data: data.update(voice_models=_voice_models(default_model="gpt-typo")), "gpt-typo"),
        (
            lambda data: data.update(voice_models=_voice_models(default_transcription_model="whisper-typo")),
            "whisper-typo",
        ),
    ],
    ids=[
        "unknown-top-level-key",
        "unknown-parameter-key",
        "unknown-provider-key",
        "unknown-parameter-reference",
        "unknown-provider-reference",
        "unknown-value-type",
        "unknown-kind",
        "missing-required-key",
        "alias-naming-another-provider",
        "alias-on-two-providers",
        "secret-argument-a-connection-field-uses",
        "secret-argument-a-call-already-uses",
        "unknown-default-thinking-key",
        "default-voice-model-not-listed",
        "default-voice-transcription-model-not-listed",
    ],
)
def test_registry_file_with_a_mistake_is_refused(tmp_path, mistake, named):
    data = yaml.safe_load(yaml.safe_dump(MINIMAL_REGISTRY))
    mistake(data)
    path = tmp_path / "parameter_registry.yaml"
    path.write_text(yaml.safe_dump(data))

    with pytest.raises(ValueError, match=named):
        ParameterRegistry.load(path)


def _load_variant(tmp_path: Path, data: dict) -> ParameterRegistry:
    path = tmp_path / "parameter_registry.yaml"
    path.write_text(yaml.safe_dump(data))
    return ParameterRegistry.load(path)


def _variant(**top_level_keys) -> dict:
    return {**yaml.safe_load(yaml.safe_dump(MINIMAL_REGISTRY)), **top_level_keys}


def _thinking_entry(**fields) -> dict:
    return {"thinks_by_default": True, "default_effort": "high", "thinking_type_to_turn_off": "disabled", **fields}


def test_default_thinking_entries_load(tmp_path):
    data = _variant(
        default_thinking={
            "claude-turned-off": _thinking_entry(),
            "claude-always": _thinking_entry(default_effort="medium", thinking_type_to_turn_off=None),
            "claude-asks": {"thinks_by_default": False},
        }
    )

    registry = _load_variant(tmp_path, data)

    assert registry.default_thinking("claude-turned-off") == DefaultThinkingSpec("high", "disabled")
    assert registry.default_thinking("claude-always") == DefaultThinkingSpec("medium", None)
    assert registry.default_thinking("claude-asks") is None


@pytest.mark.parametrize(
    ("entry", "named"),
    [
        ({"thinks_by_default": "yes"}, "thinks_by_default"),
        ({"thinks_by_default": False, "default_effort": "high"}, "default_effort"),
        ({"thinks_by_default": True, "default_effort": "high"}, "thinking_type_to_turn_off"),
        ({"thinks_by_default": True, "thinking_type_to_turn_off": None}, "default_effort"),
        (_thinking_entry(default_effort="none"), "unknown effort: none"),
        (_thinking_entry(default_effort="extreme"), "extreme"),
        (_thinking_entry(thinking_type_to_turn_off="off"), "unknown type: off"),
    ],
)
def test_bad_default_thinking_entry_raises(tmp_path, entry, named):
    with pytest.raises(ValueError, match=f"default_thinking.claude-x.*{named}"):
        _load_variant(tmp_path, _variant(default_thinking={"claude-x": entry}))


@pytest.mark.parametrize(
    ("model_name", "base_name"),
    [
        ("claude-opus-5", "claude-opus-5"),
        ("claude-opus-5-5", "claude-opus-5-5"),
        ("us.anthropic.claude-opus-5-5", "claude-opus-5-5"),
        ("bedrock/us-gov-west-1/anthropic.claude-opus-5", "claude-opus-5"),
        ("vertex_ai/claude-opus-5-5@default", "claude-opus-5-5"),
        ("azure_ai/claude-opus-5-5-fast", "claude-opus-5-5"),
        ("databricks/databricks-claude-opus-5", "claude-opus-5"),
        ("anthropic.claude-opus-5-v1", "claude-opus-5"),
        # A later version or a dated snapshot is another model.
        ("claude-opus-5-7", None),
        ("claude-opus-5-20270101", None),
        ("github_copilot/claude-opus-5.7", None),
        ("myclaude-opus-5", None),
        ("gpt-4o", None),
    ],
)
def test_model_name_matches_the_longest_base_name_it_is_a_variant_of(tmp_path, model_name, base_name):
    data = _variant(
        default_thinking={"claude-opus-5": _thinking_entry(), "claude-opus-5-5": {"thinks_by_default": False}}
    )

    assert _load_variant(tmp_path, data).thinking_base_name(model_name) == base_name
