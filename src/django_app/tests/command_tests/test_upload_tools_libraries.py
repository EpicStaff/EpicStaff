"""upload_tools keeps each built-in tool's declared libraries, read from its requirements.txt."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tables.management.commands.upload_tools import ToolRequirementsError, upload_tools
from tables.models.python_models import PythonCodeTool

ARGS_SCHEMA = {"title": "ProbeArgs", "type": "object", "properties": {}, "required": []}


@pytest.fixture
def tool_root(tmp_path_factory) -> Path:
    """A fresh folder per test: the suite's own `tmp_path` is one shared directory."""
    return tmp_path_factory.mktemp("upload_tools")


def _write_tool(tool_dir: Path, name: str, requirements: str) -> Path:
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
    (tool_dir / "requirements.txt").write_text(requirements)
    return tool_dir


def _upload(tool_dir: Path) -> None:
    with patch(
        "tables.management.commands.upload_tools.get_all_tool_paths", return_value=[tool_dir]
    ):
        upload_tools()


@pytest.mark.django_db
def test_upload_stores_the_pinned_libraries_and_clears_them_when_the_file_goes(tool_root):
    tool_dir = _write_tool(
        tool_root / "probe_tool",
        "Probe Libraries Tool",
        "# The driver.\n\npsycopg[binary]==3.3.4\nsqlparse == 0.6.0  # inline\n",
    )

    _upload(tool_dir)
    tool = PythonCodeTool.objects.get(name="Probe Libraries Tool", built_in=True)
    assert tool.libraries == [
        {"name": "psycopg[binary]", "specification": "==3.3.4"},
        {"name": "sqlparse", "specification": "==0.6.0"},
    ]

    (tool_dir / "requirements.txt").unlink()
    _upload(tool_dir)

    tool.refresh_from_db()
    assert tool.libraries == []


@pytest.mark.django_db
@pytest.mark.parametrize("line", ["openai>=1.0.0", "openai", "-r other.txt"])
def test_a_line_that_is_not_an_exact_pin_stops_the_upload_and_writes_nothing(tool_root, line):
    tool_dir = _write_tool(tool_root / "probe_tool", "Probe Invalid Tool", f"httpx==0.28.1\n{line}\n")

    with pytest.raises(ToolRequirementsError):
        _upload(tool_dir)

    assert not PythonCodeTool.objects.filter(name="Probe Invalid Tool").exists()
