"""The crewai tools that fetch a document never open a local file: a local path or a
file:// URL gets an error. The github tool takes only an http(s) URL; the vision tool
also takes a path, which it looks up in storage."""

import builtins
import io
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import TEST_BUCKET, load_tool

IMAGE_URL = "https://example.com/picture.png"
SECRET = "SECRET-LOCAL-CONTENT"


@pytest.fixture
def opened_paths(monkeypatch) -> list[str]:
    paths: list[str] = []
    real_open = builtins.open

    def recording_open(file, *args, **kwargs):
        paths.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording_open)
    # pathlib opens files through this one.
    monkeypatch.setattr(io, "open", recording_open)
    return paths


@pytest.fixture
def vision_api_image_urls(monkeypatch) -> list[str]:
    """Replace the OpenAI client of every tool loaded after it; collects the image URLs sent."""
    sent: list[str] = []

    def create(model, messages, **kwargs):
        for message in messages:
            if isinstance(message["content"], list):
                sent.extend(part["image_url"]["url"] for part in message["content"] if part["type"] == "image_url")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="text from the image"))])

    def fake_openai(api_key):
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    monkeypatch.setattr("openai.OpenAI", fake_openai)
    return sent


TOOL_CALLS = {
    "crewai_vision_tool": lambda tool, source: tool.main(image_path_url=source),
    "crewai_github_search_tool": lambda tool, source: tool.main(search_query="needle", repo_path_or_url=source),
}

# The sandbox injects tool configuration values as module globals.
TOOL_CONFIG = {
    "crewai_vision_tool": {"openai_api_key": "test-key"},
}


def load_configured_tool(tool_dir):
    tool = load_tool(tool_dir)
    for name, value in TOOL_CONFIG.get(tool_dir, {}).items():
        setattr(tool, name, value)
    return tool


LOCAL_SOURCE_FORMS = {
    "plain-path": str,
    "file-url": lambda path: path.as_uri(),
    "http-url-without-host": lambda path: f"http://{path}",
}


@pytest.mark.parametrize("source_form", LOCAL_SOURCE_FORMS)
@pytest.mark.parametrize("tool_dir", TOOL_CALLS)
def test_local_source_is_refused_without_opening_it(
    tool_dir, source_form, tmp_path, opened_paths, vision_api_image_urls, patched_storage
):
    # A .png, so the vision tool accepts the path and looks for it in the empty storage.
    local_file = tmp_path / "secret.png"
    local_file.write_text(f"needle {SECRET}\n")
    local_source = tmp_path if tool_dir == "crewai_github_search_tool" else local_file
    source = LOCAL_SOURCE_FORMS[source_form](local_source)
    tool = load_configured_tool(tool_dir)
    opened_paths.clear()

    result = TOOL_CALLS[tool_dir](tool, source)

    if tool_dir == "crewai_vision_tool" and source_form == "plain-path":
        assert f"Not found in storage: {source}" in result
    else:
        assert f"'{source}' is not an http(s) URL" in str(result)
    assert SECRET not in str(result)
    assert not [path for path in opened_paths if path.startswith(str(tmp_path))]
    assert vision_api_image_urls == []


@pytest.mark.parametrize(
    ("path", "media_type"),
    [
        ("images/a.png", "image/png"),
        ("images/a.jpg", "image/jpeg"),
        ("images/a.JPEG", "image/jpeg"),
        ("images/a.webp", "image/webp"),
        ("images/a.gif", "image/gif"),
    ],
)
def test_vision_sends_a_stored_image_as_a_data_url(path, media_type, patched_storage, vision_api_image_urls):
    patched_storage.put_object(Bucket=TEST_BUCKET, Key=path, Body=b"\x89image\xff")
    tool = load_configured_tool("crewai_vision_tool")

    result = tool.main(image_path_url=path)

    assert result == "text from the image"
    assert vision_api_image_urls == [f"data:{media_type};base64,iWltYWdl/w=="]


@pytest.mark.parametrize(
    ("path", "environment", "expected"),
    [
        ("docs/report.pdf", {}, "docs/report.pdf"),
        ("docs/no-extension", {}, "docs/no-extension"),
        ("s3://bucket/a.png", {}, "s3://bucket/a.png"),
        ("images/missing.png", {}, "Not found in storage"),
        ("images/a.png", {"STORAGE_ALLOWED_PATHS": '["reports/"]'}, "Access denied"),
    ],
    ids=["unsupported-extension", "no-extension", "other-scheme", "missing-file", "forbidden-path"],
)
def test_vision_refuses_an_unusable_image_before_openai_is_called(
    path, environment, expected, patched_storage, vision_api_image_urls, monkeypatch
):
    for stored_path in ("docs/report.pdf", "docs/no-extension", "images/a.png"):
        patched_storage.put_object(Bucket=TEST_BUCKET, Key=stored_path, Body=b"image")
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    tool = load_configured_tool("crewai_vision_tool")

    result = tool.main(image_path_url=path)

    assert result.startswith("An error occurred:") and expected in result
    assert vision_api_image_urls == []


def test_vision_refuses_an_image_over_the_size_limit_without_reading_it(
    patched_storage, vision_api_image_urls, monkeypatch
):
    patched_storage.put_object(Bucket=TEST_BUCKET, Key="images/big.png", Body=bytes(20 * 1024 * 1024 + 1))
    read_keys = []
    monkeypatch.setattr(patched_storage, "get_object", lambda Bucket, Key: read_keys.append(Key))
    tool = load_configured_tool("crewai_vision_tool")

    result = tool.main(image_path_url="images/big.png")

    assert result.startswith("An error occurred:") and "20 MB" in result
    assert read_keys == []
    assert vision_api_image_urls == []


def test_vision_reports_a_run_without_storage_before_openai_is_called(vision_api_image_urls, monkeypatch):
    for name in ("ENDPOINT", "ACCESS_KEY", "SECRET_KEY", "BUCKET_NAME"):
        monkeypatch.delenv(f"STORAGE_{name}", raising=False)
    tool = load_configured_tool("crewai_vision_tool")

    result = tool.main(image_path_url="images/a.png")

    assert result.startswith("An error occurred:") and "storage" in result
    assert vision_api_image_urls == []


def _serve_git_repo(monkeypatch, url):
    def fake_run(command, **kwargs):
        assert url in command and not kwargs.get("shell")
        # git clone takes the target directory as its last argument.
        Path(command[-1], "README.md").write_text("intro\nneedle in the repo\n")

    monkeypatch.setattr(subprocess, "run", fake_run)


@pytest.mark.parametrize(
    "tool_dir, url, serve, expected",
    [
        ("crewai_vision_tool", IMAGE_URL, None, "text from the image"),
        ("crewai_github_search_tool", "https://github.com/org/repo", _serve_git_repo, "needle in the repo"),
    ],
)
def test_url_source_is_fetched_and_searched(tool_dir, url, serve, expected, monkeypatch, vision_api_image_urls):
    if serve:
        serve(monkeypatch, url)
    tool = load_configured_tool(tool_dir)

    result = TOOL_CALLS[tool_dir](tool, url)

    assert expected in result
    if url == IMAGE_URL:
        assert vision_api_image_urls == [IMAGE_URL]
