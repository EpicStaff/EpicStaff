"""upload_tools keeps each built-in tool's declared libraries, read from its requirements.txt."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tables.import_export.serializers.python_tools import PythonCodeToolImportSerializer
from tables.management.commands.upload_tools import (
    BASE_FOLDER_PATH,
    ToolRequirementsError,
    get_libraries,
    upload_tools,
)
from tables.models.python_models import PythonCodeTool

ARGS_SCHEMA = {"title": "ProbeArgs", "type": "object", "properties": {}, "required": []}


@pytest.fixture
def tool_root(tmp_path_factory) -> Path:
    """A fresh folder per test: the suite's own `tmp_path` is one shared directory."""
    return tmp_path_factory.mktemp("upload_tools")


def _write_tool(tool_dir: Path, name: str, requirements: str | None) -> Path:
    tool_dir.mkdir()
    (tool_dir / "tool_data.yaml").write_text(
        "tool-data:\n"
        f'  name: "{name}"\n'
        '  description: "Probe tool."\n'
        '  args-schema: "args_schema.json"\n'
        '  code-file: "main.py"\n'
        '  entrypoint: "main"\n'
    )
    (tool_dir / "args_schema.json").write_text(json.dumps(ARGS_SCHEMA))
    (tool_dir / "main.py").write_text("def main():\n    return 1\n")
    if requirements is not None:
        (tool_dir / "requirements.txt").write_text(requirements)
    return tool_dir


def test_reads_exact_pins_with_extras_and_skips_comments(tool_root):
    tool_dir = tool_root / "probe_tool"
    tool_dir.mkdir()
    (tool_dir / "requirements.txt").write_text(
        "# The driver.\n\npsycopg[binary]==3.3.4\nsqlparse == 0.6.0  # inline\n"
    )

    assert get_libraries(tool_dir) == [
        {"name": "psycopg[binary]", "specification": "==3.3.4"},
        {"name": "sqlparse", "specification": "==0.6.0"},
    ]


def test_a_tool_without_requirements_has_no_libraries(tool_root):
    tool_dir = tool_root / "probe_tool"
    tool_dir.mkdir()

    assert get_libraries(tool_dir) == []


@pytest.mark.parametrize("line", ["openai>=1.0.0", "openai", "-r other.txt"])
def test_refuses_a_line_that_is_not_an_exact_pin(tool_root, line):
    tool_dir = tool_root / "probe_tool"
    tool_dir.mkdir()
    (tool_dir / "requirements.txt").write_text(f"httpx==0.28.1\n{line}\n")

    with pytest.raises(ToolRequirementsError, match="probe_tool/requirements.txt:2"):
        get_libraries(tool_dir)


def test_the_postgresql_search_tool_declares_its_driver_and_sql_parser():
    names = {library["name"] for library in get_libraries(BASE_FOLDER_PATH / "postgresql_search_tool")}

    assert names == {"psycopg[binary]", "sqlparse"}


@pytest.mark.django_db
def test_upload_stores_the_libraries_and_replaces_them_when_the_declaration_changes(tool_root):
    tool_dir = _write_tool(tool_root / "probe_tool", "Probe Libraries Tool", "sqlparse==0.6.0\n")

    with patch(
        "tables.management.commands.upload_tools.get_all_tool_paths", return_value=[tool_dir]
    ):
        upload_tools()
        tool = PythonCodeTool.objects.get(name="Probe Libraries Tool", built_in=True)
        assert tool.libraries == [{"name": "sqlparse", "specification": "==0.6.0"}]

        (tool_dir / "requirements.txt").unlink()
        upload_tools()

    tool.refresh_from_db()
    assert tool.libraries == []


@pytest.mark.django_db
def test_an_invalid_declaration_stops_the_upload_and_writes_nothing(tool_root):
    tool_dir = _write_tool(tool_root / "probe_tool", "Probe Invalid Tool", "sqlparse>=0.6\n")

    with (
        patch(
            "tables.management.commands.upload_tools.get_all_tool_paths",
            return_value=[tool_dir],
        ),
        pytest.raises(ToolRequirementsError),
    ):
        upload_tools()

    assert not PythonCodeTool.objects.filter(name="Probe Invalid Tool").exists()


def test_an_export_carries_no_libraries():
    assert "libraries" not in PythonCodeToolImportSerializer().fields
