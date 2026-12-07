from pathlib import Path

import ai_models
import pytest
import yaml
from ai_models.domain.registry import ParameterRegistry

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
    ],
)
def test_registry_file_with_a_mistake_is_refused(tmp_path, mistake, named):
    data = yaml.safe_load(yaml.safe_dump(MINIMAL_REGISTRY))
    mistake(data)
    path = tmp_path / "parameter_registry.yaml"
    path.write_text(yaml.safe_dump(data))

    with pytest.raises(ValueError, match=named):
        ParameterRegistry.load(path)
