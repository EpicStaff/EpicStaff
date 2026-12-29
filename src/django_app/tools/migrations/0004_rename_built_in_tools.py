from django.db import migrations

# upload_tools finds a built-in tool by its name: without this rename it would move the old
# row to the recycle bin, unlink it from every surface and create a new one.
NEW_NAME_BY_OLD_NAME = {
    "Local/Remote GitHub Search Tool TESTED": "GitHub Search Tool",
    "MongoDB Vector Search Tool DEVELOPER": "MongoDB Vector Search Tool",
    "Qdrant Vector Search Tool DEVELOPER": "Qdrant Vector Search Tool",
    "Scrape Element From Website Tool TESTED": "Scrape Element From Website Tool",
    "Scrapfly Web Scraper Tool DEVELOPER": "Scrapfly Web Scraper Tool",
    "Vision Tool TESTED": "Vision Tool",
}


def _rename(apps, names: dict[str, str]) -> None:
    built_in_tools = apps.get_model("tools", "PythonCodeTool").objects.filter(built_in=True)
    for current_name, new_name in names.items():
        built_in_tools.filter(name=current_name).update(name=new_name)


def rename_built_in_tools(apps, schema_editor) -> None:
    _rename(apps, NEW_NAME_BY_OLD_NAME)


def restore_built_in_tool_names(apps, schema_editor) -> None:
    _rename(apps, {new_name: old_name for old_name, new_name in NEW_NAME_BY_OLD_NAME.items()})


class Migration(migrations.Migration):
    dependencies = [
        ("tools", "0003_remove_tool_favorites"),
    ]

    operations = [
        migrations.RunPython(rename_built_in_tools, restore_built_in_tool_names),
    ]
