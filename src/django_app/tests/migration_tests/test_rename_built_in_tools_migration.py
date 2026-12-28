"""tools 0004 gives six built-in tools the names they now have in the tool catalog.

upload_tools finds a built-in tool by name, so each row must be renamed in place: otherwise
the upload bins it, unlinks it from every surface and creates a new one.
"""

import pytest
import yaml
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from tools.management.commands.upload_tools import BASE_FOLDER_PATH

BEFORE = [("tools", "0003_remove_tool_favorites")]
AFTER = [("tools", "0004_rename_built_in_tools")]
RENAMED = {
    "Local/Remote GitHub Search Tool TESTED": "GitHub Search Tool",
    "MongoDB Vector Search Tool DEVELOPER": "MongoDB Vector Search Tool",
    "Qdrant Vector Search Tool DEVELOPER": "Qdrant Vector Search Tool",
    "Scrape Element From Website Tool TESTED": "Scrape Element From Website Tool",
    "Scrapfly Web Scraper Tool DEVELOPER": "Scrapfly Web Scraper Tool",
    "Vision Tool TESTED": "Vision Tool",
}
OLD_NAME, NEW_NAME = "Vision Tool TESTED", "Vision Tool"


def _catalog_names() -> set[str]:
    return {
        yaml.safe_load(path.read_text())["tool-data"]["name"] for path in BASE_FOLDER_PATH.glob("*/tool_data.yaml")
    }


def test_catalog_has_every_new_name_and_no_status_words():
    names = _catalog_names()

    assert set(RENAMED.values()) <= names
    assert [name for name in names if "TESTED" in name or "DEVELOPER" in name] == []


def _migrate(targets):
    MigrationExecutor(connection).migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _tool_names(apps) -> dict[int, str]:
    return dict(apps.get_model("tools", "PythonCodeTool").objects.values_list("pk", "name"))


def _links(apps) -> tuple[list, list]:
    tools = apps.get_model("tools", "PythonCodeTool").objects
    surface_tools = apps.get_model("agents", "SurfacePythonTool").objects
    return (
        list(tools.filter(labels__isnull=False).values_list("pk", "labels")),
        list(surface_tools.values_list("pk", "surface", "python_tool")),
    )


@pytest.mark.django_db(transaction=True)
def test_built_in_tools_are_renamed_in_place_and_back():
    try:
        old_apps = _migrate(BEFORE)
        organization = old_apps.get_model("rbac", "Organization").objects.create(name="Rename org")
        code = old_apps.get_model("tables", "PythonCode").objects.create(code="def main(): pass", entrypoint="main")

        def create_tool(name, **fields):
            return old_apps.get_model("tools", "PythonCodeTool").objects.create(
                name=name, description="", python_code=code, **fields
            )

        built_in = {old_name: create_tool(old_name, built_in=True) for old_name in RENAMED}
        unrelated = create_tool("Unrelated built-in tool", built_in=True)
        own = [create_tool(name, org=organization) for name in (OLD_NAME, NEW_NAME)]
        label = old_apps.get_model("tables", "Label").objects.create(org=organization, name="Images", scope="tool")
        built_in[OLD_NAME].labels.add(label)
        surface = old_apps.get_model("agents", "Surface").objects.create(org=organization, name="Surface")
        surface_tool = old_apps.get_model("agents", "SurfacePythonTool").objects.create(
            surface=surface, python_tool=built_in[OLD_NAME], mode="allow"
        )
        names_before = _tool_names(old_apps)
        links = (
            [(built_in[OLD_NAME].pk, label.pk)],
            [(surface_tool.pk, surface.pk, built_in[OLD_NAME].pk)],
        )

        new_apps = _migrate(AFTER)

        assert _tool_names(new_apps) == {
            **{tool.pk: RENAMED[old_name] for old_name, tool in built_in.items()},
            unrelated.pk: "Unrelated built-in tool",
            own[0].pk: OLD_NAME,
            own[1].pk: NEW_NAME,
        }
        assert _links(new_apps) == links

        reverted_apps = _migrate(BEFORE)

        assert _tool_names(reverted_apps) == names_before
        assert _links(reverted_apps) == links
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
