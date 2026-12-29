"""What the import review lists from the LLM and embedding configs of a file.

Registered with `register_review_projector` from `AIModelsConfig.ready()`.
"""

from collections.abc import Hashable
from functools import partial

from import_export.enums import EntityType
from import_export.services.inspect_service import file_id, register_review_projector
from tables.import_export.default_model_choices import unused_carried_llm_config_ids
from tables.services.secrets.secret_resolver import extract_secret_marker_names


def _has_code(value) -> bool:
    return value is not None and str(value).strip() != ""


# A config's names come from the untrusted file; the dialog types them as text.
def _optional_text(value) -> str | None:
    return None if value is None else str(value)


# A model config sends its requests, with the org secrets its headers and connection
# name, to wherever the file says; the importer must see both before the first run.
def _project_model_configs(
    kind: str,
    model_entity_type: EntityType,
    configs: list,
    data: dict,
    *,
    org_id: int | None = None,
) -> list:
    model_entries = data.get(model_entity_type)
    # Resolve the config's model exactly as the importer's IDMapper does: by the raw file
    # id under Python equality (True == 1, 5.0 == 5), the first entry with an id winning.
    # Any other rule lets a crafted file show one model and import another.
    models_by_id = {}
    for model in model_entries if isinstance(model_entries, list) else []:
        if isinstance(model, dict) and "id" in model and isinstance(model["id"], Hashable):
            models_by_id.setdefault(model["id"], model)
    items = []
    # file_index counts every entry, skipped ones too: the review dialog matches its
    # rows to the file by position, and most configs are filtered out here.
    for file_index, config in enumerate(configs):
        if not isinstance(config, dict):
            continue
        model_id = config.get("model")
        model = models_by_id.get(model_id, {}) if isinstance(model_id, Hashable) else {}
        model_name = model.get("name")
        # LiteLLM may use a model name holding a URL as the request URL (see _routed_destination).
        model_is_url = isinstance(model_name, str) and "://" in model_name
        raw_connection = config.get("connection")
        connection = (
            {key: str(value) for key, value in raw_connection.items() if _has_code(value)}
            if isinstance(raw_connection, dict)
            else {}
        )
        secret_names = sorted(
            extract_secret_marker_names(config.get("extra_headers"))
            | extract_secret_marker_names(raw_connection)
        )
        # A config with nothing to show must not open the review dialog on every import.
        if not connection and not secret_names and not model_is_url:
            continue
        items.append(
            {
                "kind": kind,
                "file_index": file_index,
                "name": _optional_text(config.get("custom_name")),
                "provider_name": _optional_text(model.get("provider_name")),
                "model_name": _optional_text(model_name),
                "model_is_url": model_is_url,
                "connection": connection,
                "secret_names": secret_names,
            }
        )
    return items


def _project_llm_configs(configs: list, data: dict, *, org_id: int | None = None) -> list:
    """Review the LLM configs, but not a carried default config the import into `org_id` drops.

    Nothing is created from such a config (see `resolve_default_model_choices`), so it
    has nothing to review. Decided on the whole file as uploaded, as the import decides
    it before it leaves any entry out. The config is replaced by None rather than
    removed: `file_index` counts every entry, so the configs after it keep their position.
    """
    dropped_ids = unused_carried_llm_config_ids(data, org_id)
    if dropped_ids:
        configs = [
            None if isinstance(config, dict) and file_id(config) in dropped_ids else config
            for config in configs
        ]
    return _project_model_configs("llm_config", EntityType.LLM_MODEL, configs, data)


def register_ai_models_review_projectors() -> None:
    """Register the review projector of the LLM and embedding configs."""
    register_review_projector(EntityType.LLM_CONFIG, _project_llm_configs)
    register_review_projector(
        EntityType.EMBEDDING_CONFIG,
        partial(_project_model_configs, "embedding_config", EntityType.EMBEDDING_MODEL),
    )
