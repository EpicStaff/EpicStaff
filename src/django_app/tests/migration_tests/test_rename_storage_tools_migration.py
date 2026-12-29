"""tools 0005 drops "S3" from the names of the 18 built-in storage tools, keeping each row.

upload_tools finds a built-in tool by name, so each row must be renamed in place: otherwise
the upload bins it, unlinks it from every surface and creates a new one.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.utils import timezone

BEFORE = [("tools", "0004_rename_built_in_tools")]
AFTER = [("tools", "0005_rename_storage_tools")]
RENAMED = {
    "S3 File Append Tool": "File Append Tool",
    "S3 File Compressor Tool": "File Compressor Tool",
    "S3 File Copy Tool": "File Copy Tool",
    "S3 File Count Lines Tool": "File Count Lines Tool",
    "S3 File Create Tool": "File Create Tool",
    "S3 File Delete Tool": "File Delete Tool",
    "S3 File Diff Tool": "File Diff Tool",
    "S3 File Edit Line Tool": "File Edit Line Tool",
    "S3 File Exists Tool": "File Exists Tool",
    "S3 File Info Tool": "File Info Tool",
    "S3 File Insert Tool": "File Insert Tool",
    "S3 Line Read File Tool": "File Line Read Tool",
    "S3 File Move Tool": "File Move Tool",
    "S3 Folder Create Tool": "Folder Create Tool",
    "S3 Folder Delete Tool": "Folder Delete Tool",
    "S3 Folder List Tool": "Folder List Tool",
    "S3 Glob Tool": "Glob Tool",
    "S3 Grep Tool": "Grep Tool",
}
SOFT_DELETED, ON_A_SURFACE = "S3 Glob Tool", "S3 File Create Tool"


def _migrate(targets):
    MigrationExecutor(connection).migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _tool_names(apps) -> dict[int, str]:
    # The base manager: a soft-deleted tool is renamed too.
    return dict(apps.get_model("tools", "PythonCodeTool")._base_manager.values_list("pk", "name"))


def _surface_links(apps) -> list:
    return list(apps.get_model("agents", "SurfacePythonTool")._base_manager.values_list("pk", "surface", "python_tool"))


@pytest.mark.django_db(transaction=True)
def test_storage_tools_are_renamed_in_place_and_back():
    assert AFTER[0] in MigrationLoader(connection).graph.nodes, f"migration {AFTER[0]} does not exist"
    try:
        old_apps = _migrate(BEFORE)
        organization = old_apps.get_model("rbac", "Organization").objects.create(name="Storage rename org")
        code = old_apps.get_model("tables", "PythonCode").objects.create(code="def main(): pass", entrypoint="main")

        def create_tool(name, **fields):
            return old_apps.get_model("tools", "PythonCodeTool").objects.create(
                name=name, description="", python_code=code, **fields
            )

        built_in = {
            old_name: create_tool(
                old_name,
                built_in=True,
                **({"active": False, "soft_deleted_at": timezone.now()} if old_name == SOFT_DELETED else {}),
            )
            for old_name in RENAMED
        }
        unrelated = create_tool("Web Search Tool", built_in=True)
        # An organization's own tool already named like a new name stays as it is.
        own = create_tool("File Create Tool", org=organization)
        surface = old_apps.get_model("agents", "Surface").objects.create(org=organization, name="Surface")
        surface_tool = old_apps.get_model("agents", "SurfacePythonTool").objects.create(
            surface=surface, python_tool=built_in[ON_A_SURFACE], mode="allow"
        )
        names_before = _tool_names(old_apps)
        links = [(surface_tool.pk, surface.pk, built_in[ON_A_SURFACE].pk)]

        new_apps = _migrate(AFTER)

        assert _tool_names(new_apps) == {
            **{tool.pk: RENAMED[old_name] for old_name, tool in built_in.items()},
            unrelated.pk: "Web Search Tool",
            own.pk: "File Create Tool",
        }
        assert _surface_links(new_apps) == links

        reverted_apps = _migrate(BEFORE)

        assert _tool_names(reverted_apps) == names_before
        assert _surface_links(reverted_apps) == links
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
