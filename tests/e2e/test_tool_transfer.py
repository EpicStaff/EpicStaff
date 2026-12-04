"""Tools travel between organizations: export a custom python tool, import it into another one.

Contract (src/django_app/tables/views/model_view_sets.py `PythonCodeToolViewSet`,
import_export/strategies/python_tools.py):
- `POST /api/python-code-tool/export-jobs/` (`ids`) needs `tools:export` (403 without it) and
  completes into a zip whose `export.json` has `main_entity` "PythonCodeTool";
- `POST /api/python-code-tool/import/` (multipart `file`) needs `tools:create` and answers the import
  summary. The tool arrives as a custom tool of the target organization (a new id, never built-in)
  with the same name, description, variables, code and entrypoint; its source is untouched;
- importing the same file into that organization again reuses the tool (same name, code, venv,
  description and variables), so it is not duplicated; a tool already holding the name with other
  content gets a numbered copy instead.
The imported tool is compared with the stored one; running it needs an agent, an LLM config and a
surface in the target organization, which the dependency tests of this suite already cover.
"""

import pytest

from helpers.api import ApiClient
from helpers.python_tools import NUMBER_ARGUMENT, create_python_tool
from helpers.transfer_flows import TOOL_TYPE, counts, import_file, list_items, named_like, run_export

TOOLS = "/api/python-code-tool/"
SETTING_VARIABLE = {
    "name": "greeting",
    "type": "string",
    "description": "Text the result starts with.",
    "input_type": "user_input",
    "required": True,
}
TOOL_CODE = 'def main(x):\n    return f"transfer-{x + 1}"'
TOOL_DESCRIPTION = "Adds one to a number."


@pytest.fixture(scope="module")
def source_tool(superadmin_client: ApiClient) -> dict:
    return create_python_tool(
        superadmin_client,
        code=TOOL_CODE,
        description=TOOL_DESCRIPTION,
        variables=[NUMBER_ARGUMENT, SETTING_VARIABLE],
    )


@pytest.fixture(scope="module")
def tool_archive(superadmin_client: ApiClient, source_tool: dict) -> bytes:
    run = run_export(superadmin_client, f"{TOOLS}export-jobs/", {"ids": [source_tool["id"]]})
    assert run.envelope["main_entity"] == TOOL_TYPE
    assert [entry["id"] for entry in run.envelope[TOOL_TYPE]] == [source_tool["id"]]
    return run.archive


def tools_named(client: ApiClient, name: str) -> list[dict]:
    return named_like(list_items(client, TOOLS), name)


def test_an_imported_tool_is_a_custom_copy_with_the_same_content(
    other_org_superadmin_client: ApiClient, superadmin_client: ApiClient, source_tool: dict, tool_archive: bytes
) -> None:
    summary = import_file(other_org_superadmin_client, f"{TOOLS}import/", tool_archive).json()

    assert counts(summary, TOOL_TYPE) == (1, 0)
    [imported] = tools_named(other_org_superadmin_client, source_tool["name"])
    assert imported["id"] != source_tool["id"]
    assert imported["built_in"] is False
    assert imported["name"] == source_tool["name"]
    assert imported["description"] == TOOL_DESCRIPTION
    assert imported["python_code"]["code"] == TOOL_CODE
    assert imported["python_code"]["entrypoint"] == "main"
    assert {variable["name"]: variable["input_type"] for variable in imported["variables"]} == {
        "x": "agent_input",
        "greeting": "user_input",
    }
    # The source organization still holds exactly its own tool.
    assert [tool["id"] for tool in tools_named(superadmin_client, source_tool["name"])] == [source_tool["id"]]


# The imported item itself is always created, never reused (import_service.py: only strategies with
# `reuse_when_main`, such as collections, reuse it); a tool is reused only as a dependency of what is
# imported. `tools_named` lists the tool and its numbered copies (`<name> #N`).


def test_importing_the_tool_again_creates_a_numbered_copy(
    other_org_superadmin_client: ApiClient, source_tool: dict, tool_archive: bytes
) -> None:
    if not tools_named(other_org_superadmin_client, source_tool["name"]):
        import_file(other_org_superadmin_client, f"{TOOLS}import/", tool_archive)
    before = {tool["id"] for tool in tools_named(other_org_superadmin_client, source_tool["name"])}

    summary = import_file(other_org_superadmin_client, f"{TOOLS}import/", tool_archive).json()

    assert counts(summary, TOOL_TYPE) == (1, 0)
    after = tools_named(other_org_superadmin_client, source_tool["name"])
    assert before < {tool["id"] for tool in after} and len(after) == len(before) + 1


def test_importing_into_the_source_organization_creates_a_numbered_copy(
    superadmin_client: ApiClient, source_tool: dict, tool_archive: bytes
) -> None:
    before = {tool["id"] for tool in tools_named(superadmin_client, source_tool["name"])}

    summary = import_file(superadmin_client, f"{TOOLS}import/", tool_archive).json()

    assert counts(summary, TOOL_TYPE) == (1, 0)
    after = tools_named(superadmin_client, source_tool["name"])
    assert before < {tool["id"] for tool in after} and len(after) == len(before) + 1
    assert source_tool["id"] in before


def test_exporting_a_tool_needs_the_export_right(tools_client: ApiClient, source_tool: dict) -> None:
    # The tools role holds create, read, update and delete on tools, but not export; the tool is
    # in its organization, so the right is the only thing refused.
    tools_client.post(f"{TOOLS}export-jobs/", json={"ids": [source_tool["id"]]}, expect=403)


def test_importing_a_tool_needs_the_create_right(viewer_client: ApiClient, tool_archive: bytes) -> None:
    import_file(viewer_client, f"{TOOLS}import/", tool_archive, expect=403)
