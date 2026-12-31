from loguru import logger

from import_export.enums import EntityType
from import_export.utils import exported_nodes
from import_export.version_conversions.base import VersionConverter
from import_export.version_conversions.convertions.version_5_to_6 import (
    EMBEDDING_SETTING_COLUMNS,
    LLM_CONFIG_ENDPOINT_COLUMNS,
    LLM_SETTING_COLUMNS,
)

# The fields a v2 entry of each type may keep. They describe a past file format, so they
# are written down here, once, rather than read from today's models: a field later added to
# or removed from a model must not change how an old file converts.
_KEPT_FIELDS = {
    EntityType.LLM_CONFIG: frozenset(
        {
            "id",
            "org",
            "created_by",
            "custom_name",
            "model",
            "parameters",
            "connection",
            "context_window",
            "api_key_secret",
            # Newer than v3, but a node file without a version is converted from v1 whatever
            # release wrote it, and must keep the name of the secret it links.
            "api_key_secret_name",
            "extra_headers",
            "timeout",
            "input_cost_per_token",
            "output_cost_per_token",
            "cache_read_cost_per_token",
            "cache_write_cost_per_token",
            "is_visible",
            "created_at",
            "tags",
            # Folded into `parameters` and `connection` by v5->v6; stripping them here
            # would lose them before that conversion runs.
            *LLM_SETTING_COLUMNS,
            *LLM_CONFIG_ENDPOINT_COLUMNS.values(),
        }
    ),
    EntityType.EMBEDDING_CONFIG: frozenset(
        {
            "id",
            "org",
            "created_by",
            "model",
            "custom_name",
            "parameters",
            "connection",
            "api_key_secret",
            # Newer than v3, but a node file without a version is converted from v1 whatever
            # release wrote it, and must keep the name of the secret it links.
            "api_key_secret_name",
            "extra_headers",
            "is_visible",
            "created_at",
            "tags",
            # Folded into `parameters` by v5->v6, as for the LLM config above.
            *EMBEDDING_SETTING_COLUMNS,
        }
    ),
    EntityType.MCP_TOOL: frozenset(
        {
            "id",
            "org",
            "created_by",
            "active",
            "soft_deleted_at",
            "soft_delete_batch",
            "created_at",
            "updated_at",
            "name",
            "transport",
            "tool_name",
            "timeout",
            "auth_secret",
            # Newer than v3, but a node file without a version is converted from v1 whatever
            # release wrote it, and must keep the name of the secret it links.
            "auth_secret_name",
            "init_timeout",
            "labels",
        }
    ),
    EntityType.PYTHON_CODE_TOOL: frozenset(
        {
            "id",
            "org",
            "created_by",
            "active",
            "soft_deleted_at",
            "soft_delete_batch",
            "created_at",
            "updated_at",
            "name",
            "description",
            "variables",
            "python_code",
            "built_in",
            "libraries",
            "labels",
            "python_code_tool_config",
        }
    ),
}


@VersionConverter.register(from_version=2)
def v2_to_v3(data: dict) -> dict:
    """
    v2 → v3:
    - PythonNode.stream_config stripped (removed from the model).
    - ClassificationConditionGroup.prompt_id remapped to the prompt FK id.
    - Stale fields stripped from *Config/MCPTool/PythonCodeTool entries that
      would otherwise crash find_existing() during import.
    - Deprecated nodes are ignored
    """
    for node_type, node in exported_nodes(data):
        if node_type == EntityType.PYTHON_NODE:
            node.pop("stream_config", None)
        elif node_type == EntityType.CLASSIFICATION_DECISION_TABLE_NODE:
            _remap_classification_prompt_refs(node)

    _merge_legacy_llm_config_headers(data)
    _strip_stale_config_fields(data)

    return data


def _merge_legacy_llm_config_headers(data: dict) -> None:
    for config in data.get(EntityType.LLM_CONFIG, []):
        legacy = config.pop("headers", None)
        if legacy:
            config["extra_headers"] = {**legacy, **(config.get("extra_headers") or {})}


def _strip_stale_config_fields(data: dict) -> None:
    for entity_type, kept_fields in _KEPT_FIELDS.items():
        for config in data.get(entity_type, []):
            for key in list(config.keys()):
                if key not in kept_fields:
                    config.pop(key)
                    logger.warning(
                        "Dropping stale field {} from legacy {} id={} during "
                        "v2->v3 conversion: a v3 entry does not carry it",
                        key,
                        entity_type,
                        config.get("id"),
                    )


def _remap_classification_prompt_refs(node: dict) -> None:
    # Legacy prompt_configs have no "id" — prompt_key is the only unique
    # identifier per node, so backfill id from it before resolving.
    for prompt_config in node.get("prompt_configs", []):
        if "prompt_key" not in prompt_config:
            logger.warning(
                "prompt_configs entry missing prompt_key during v2->v3 "
                "conversion: id will backfill to None"
            )
        prompt_config.setdefault("id", prompt_config.get("prompt_key"))

    prompt_key_to_id = {
        prompt_config.get("prompt_key"): prompt_config.get("id")
        for prompt_config in node.get("prompt_configs", [])
    }

    for group in node.get("condition_groups", []):
        if "prompt_id" not in group:
            continue

        prompt_key = group.pop("prompt_id")
        resolved_id = prompt_key_to_id.get(prompt_key)
        if resolved_id is None:
            logger.warning(
                "Dangling prompt_id={} on ClassificationConditionGroup during "
                "v2->v3 conversion: no matching prompt_key in prompt_configs",
                prompt_key,
            )
        group["prompt"] = resolved_id
