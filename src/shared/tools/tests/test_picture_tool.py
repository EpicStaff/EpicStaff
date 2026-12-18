"""Picture tool: generates an image with OpenAI and saves it to storage.

The OpenAI API key comes from the tool configuration, as a module-level global. The
path comes from the agent, and every problem with it is reported before the paid
OpenAI request is made. Storage is the real library on an in-memory S3 client.
"""

import base64
import json
from types import SimpleNamespace

import pytest

from conftest import TOOLS_ROOT, load_tool_main, seed

# picture_tool/main.py imports openai at module level.
# openai is installed into the sandbox's `builtin_tools` venv that every
# built-in tool runs in, not into any service venv -- skip cleanly
# instead of failing when running these tests outside that venv.
pytest.importorskip(
    "openai",
    reason="installed by the sandbox into its builtin_tools venv, not a service venv",
)

PROMPT = "a red cube on a white table"
PATH = "images/cube.png"
IMAGE = b"\x89PNG\r\n\x1a\n-image-bytes"
API_KEY = "sk-from-config"


class FakeOpenAI:
    """Stand-in for the `OpenAI` class: records its api_keys and the prompts and models sent."""

    def __init__(self):
        self.api_keys: list[str] = []
        self.prompts: list[str] = []
        self.models: list[str] = []
        self.error: Exception | None = None
        self.images = SimpleNamespace(generate=self._generate)

    def __call__(self, *, api_key: str):
        self.api_keys.append(api_key)
        return self

    def _generate(self, *, prompt, model, **kwargs):
        self.prompts.append(prompt)
        self.models.append(model)
        if self.error is not None:
            raise self.error
        # The image models answer with the image itself and no URL.
        return SimpleNamespace(
            data=[SimpleNamespace(b64_json=base64.b64encode(IMAGE).decode(), url=None)]
        )


@pytest.fixture
def openai_api():
    return FakeOpenAI()


@pytest.fixture
def tool(monkeypatch, openai_api):
    module = load_tool_main("picture_tool")
    module.api_key = API_KEY
    monkeypatch.setattr(module, "OpenAI", openai_api)
    return module


def test_the_image_is_saved_at_the_given_path_and_the_path_is_returned(
    tool, openai_api, patched_storage
):
    result = tool.main(PROMPT, storage_path=PATH)

    assert result == f"Image saved: {PATH}"
    assert {path: stored["Body"] for path, stored in patched_storage.objects.items()} == {PATH: IMAGE}
    assert openai_api.prompts == [PROMPT]


@pytest.mark.parametrize(
    "arguments",
    [{}, {"storage_path": "  "}, {"storage_path": "images/cube.jpg"}, {"storage_path": "images/"}],
    ids=["missing", "blank", "not-a-png", "folder"],
)
def test_an_unusable_path_is_reported_before_openai_is_called(
    tool, openai_api, patched_storage, arguments
):
    result = tool.main(PROMPT, **arguments)

    assert "storage_path" in result
    assert openai_api.api_keys == []
    assert patched_storage.objects == {}


@pytest.mark.parametrize(
    "environment",
    [
        {"STORAGE_ALLOWED_PATHS": '["reports/"]'},
        {"STORAGE_ALLOWED_PATHS": '["images/"]', "STORAGE_ALLOWED_ACTIONS": '["read"]'},
    ],
    ids=["outside-allowed-paths", "read-only"],
)
def test_a_path_the_run_may_not_write_to_is_reported_before_openai_is_called(
    tool, openai_api, patched_storage, monkeypatch, environment
):
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    result = tool.main(PROMPT, storage_path=PATH)

    assert "Access denied" in result
    assert PATH in result
    assert openai_api.api_keys == []
    assert patched_storage.objects == {}


def test_an_existing_file_is_kept_and_openai_is_not_called(tool, openai_api, patched_storage):
    seed(patched_storage, PATH, "existing")

    result = tool.main(PROMPT, storage_path=PATH)

    assert "already exists" in result
    assert openai_api.api_keys == []
    assert patched_storage.objects[PATH]["Body"] == b"existing"


def test_a_generation_failure_saves_nothing_and_leaks_no_secret(tool, openai_api, patched_storage):
    # Stands in for whatever a real SDK error might embed, such as request details.
    openai_api.error = ConnectionError(f"rate limited, key={API_KEY}")

    result = tool.main(PROMPT, storage_path=PATH)

    assert result == "Failed to generate image: ConnectionError"
    assert patched_storage.objects == {}


def test_a_save_failure_is_reported(tool, patched_storage, monkeypatch):
    def failing_put_object(**kwargs):
        raise ConnectionError("storage is down")

    monkeypatch.setattr(patched_storage, "put_object", failing_put_object)

    result = tool.main(PROMPT, storage_path=PATH)

    assert "could not be saved" in result


def test_missing_api_key_is_returned_as_an_error_string(tool, openai_api, patched_storage):
    del tool.api_key

    result = tool.main(PROMPT, storage_path=PATH)

    assert result.startswith("Error executing tool: ")
    assert "api_key" in result
    assert openai_api.api_keys == []


def test_the_configured_api_key_wins_over_a_stray_kwarg(tool, openai_api, patched_storage):
    """python_code.global_kwargs folds user_input config (api_key) into func_kwargs, so
    main() may also receive it as a kwarg: it is ignored, without a TypeError."""
    tool.main(PROMPT, storage_path=PATH, api_key="stray-kwarg-key")

    assert openai_api.api_keys == [API_KEY]


@pytest.mark.parametrize(
    ("configured", "used"),
    [
        ("gpt-image-1", "gpt-image-1"),
        (None, "gpt-image-2.6-sunburst"),
        ("", "gpt-image-2.6-sunburst"),
    ],
    ids=["configured", "not-set", "blank"],
)
def test_the_configured_model_generates_the_image_whatever_the_agent_sends(
    tool, openai_api, patched_storage, configured, used
):
    tool.model = configured

    tool.main(PROMPT, storage_path=PATH, model="model-from-agent")

    assert openai_api.models == [used]


@pytest.mark.parametrize("setting", ["api_key", "model"])
def test_the_agent_can_neither_see_nor_set_the_configuration(setting):
    schema = json.loads((TOOLS_ROOT / "picture_tool" / "args_schema.json").read_text())

    assert schema["properties"][setting]["input_type"] == "user_input"
    assert "api_key" in schema["required"]


def test_the_agent_must_choose_the_storage_path_itself():
    schema = json.loads((TOOLS_ROOT / "picture_tool" / "args_schema.json").read_text())

    assert "storage_path" in schema["required"]
    assert schema["properties"]["storage_path"].keys().isdisjoint({"input_type", "default"})
