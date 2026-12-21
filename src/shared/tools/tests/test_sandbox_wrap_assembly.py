"""Every built-in tool can run under the sandbox's code wrapper.

The sandbox does not import a tool's code file: `wrap_code` in
`src/sandbox_new/worker/infrastructure/execution/code_wrapper.py` parses the source as
its own module (`<code>`) and refuses to run it unless the entrypoint named in the
tool's `tool_data.yaml` is bound at the top level of that source. The rest of this
suite imports each `main.py` by path and calls `main` directly, so a tool whose
declared code file or entrypoint drifted from its source would pass there and fail on
every call in the product.
"""

import ast
import re
from pathlib import Path

import pytest

from conftest import TOOLS_ROOT

_TOOL_DIRS = sorted(path.parent for path in TOOLS_ROOT.glob("*/tool_data.yaml"))


def _declared(tool_data: str, key: str) -> str:
    match = re.search(rf'^\s*{key}:\s*"?([^"\n]+?)"?\s*$', tool_data, re.MULTILINE)
    assert match, f"tool_data.yaml declares no {key}"
    return match.group(1)


def _top_level_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for statement in tree.body:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(statement.name)
        elif isinstance(statement, ast.Assign):
            names.update(target.id for target in statement.targets if isinstance(target, ast.Name))
    return names


@pytest.mark.parametrize("tool_dir", _TOOL_DIRS, ids=[path.name for path in _TOOL_DIRS])
def test_the_declared_entrypoint_is_defined_at_the_top_level_of_the_code_file(
    tool_dir: Path,
) -> None:
    tool_data = (tool_dir / "tool_data.yaml").read_text(encoding="utf-8")
    code_file = tool_dir / _declared(tool_data, "code-file")
    entrypoint = _declared(tool_data, "entrypoint")

    tree = ast.parse(code_file.read_text(encoding="utf-8"), "<code>")

    assert entrypoint in _top_level_names(tree)
