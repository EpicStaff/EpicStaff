from tables.import_export.enums import EntityType, NodeType
from tables.import_export.utils import exported_nodes
from tables.import_export.version_conversions.base import VersionConverter


@VersionConverter.register(from_version=7)
def v7_to_v8(data: dict) -> dict:
    """
    v7 -> v8:
    - A venv library carries `is_custom`, and an export carries the custom libraries
      its venvs install as `CustomLibrary` entries with their wheels. A version 7 file
      has neither, so its venvs do not change. The version moves so that a version
      7 reader, which would drop `is_custom` and resolve the name against a package
      index, refuses a file that carries a custom library.
    - System One is now called decision models: the `SystemOneConfig` entries become
      `DecisionConfig`, and a Classification Decision Table prompt of kind `system_one`
      with a `system_one_config` becomes kind `decision` with a `decision_config`.
      A saved flow version of version 7 already has the new names and keeps them.
    """
    if "SystemOneConfig" in data:
        data[EntityType.DECISION_CONFIG] = data.pop("SystemOneConfig")
    for node_type, node in exported_nodes(data):
        if node_type != NodeType.CLASSIFICATION_DECISION_TABLE_NODE:
            continue
        for prompt in node.get("prompt_configs") or []:
            if prompt.get("kind") == "system_one":
                prompt["kind"] = "decision"
            if "system_one_config" in prompt:
                prompt["decision_config"] = prompt.pop("system_one_config")
    return data
