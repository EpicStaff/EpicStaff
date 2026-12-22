from django.db import migrations
from loguru import logger

# The storage tools lose their "S3" prefix: the Storage built-in labels now say what they
# are. upload_tools finds a built-in tool by its name, so without this rename it would move
# each old row to the recycle bin, unlink it from every surface and create a new one.
NEW_NAME_BY_OLD_NAME = {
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


def _rename(apps, names: dict[str, str]) -> None:
    tools = apps.get_model("tools", "PythonCodeTool")._base_manager
    for current_name, new_name in names.items():
        # An organization's own tool may already carry the new name; it stays as it is,
        # beside the renamed built-in tool.
        for org_id in tools.filter(built_in=False, name=new_name).values_list("org_id", flat=True):
            logger.warning(
                "Built-in tool '{}' renamed to '{}', a name organization {} already uses",
                current_name,
                new_name,
                org_id,
            )
        tools.filter(built_in=True, name=current_name).update(name=new_name)


def rename_storage_tools(apps, schema_editor) -> None:
    _rename(apps, NEW_NAME_BY_OLD_NAME)


def restore_storage_tool_names(apps, schema_editor) -> None:
    _rename(apps, {new_name: old_name for old_name, new_name in NEW_NAME_BY_OLD_NAME.items()})


class Migration(migrations.Migration):
    dependencies = [
        ("tools", "0004_rename_built_in_tools"),
    ]

    operations = [
        migrations.RunPython(rename_storage_tools, restore_storage_tool_names),
    ]
