from import_export.enums import EntityType
from import_export.version_conversions.base import VersionConverter


@VersionConverter.register(from_version=8)
def v8_to_v9(data: dict) -> dict:
    """
    v8 -> v9:
    - A python tool has no saved configurations any more: the settings a run uses are on
      the surface's connection to the tool. The `python_code_tool_config` key of a python
      tool is dropped, whatever it held.
    """
    for tool in data.get(EntityType.PYTHON_CODE_TOOL, []):
        tool.pop("python_code_tool_config", None)
    return data
