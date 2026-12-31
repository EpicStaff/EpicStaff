"""What the import review lists from the model configs of a file.

Registered with `register_review_projector` from `AIModelsConfig.ready()`.
"""

from collections.abc import Hashable
from functools import partial

from import_export.enums import EntityType
from import_export.services.inspect_service import file_id, register_review_projector
from tables.import_export.default_model_choices import unused_carried_llm_config_ids
from tables.import_export.secret_names import names_used_when_created

from ai_models.import_export.provider_availability import (
    available_provider_names,
    has_available_provider,
)


def _has_code(value) -> bool:
    return value is not None and str(value).strip() != ""


# A config's names come from the untrusted file; the dialog types them as text.
def _optional_text(value) -> str | None:
    return None if value is None else str(value)


def model_config_review_item(
    kind: str,
    entity_type: EntityType,
    file_index: int,
    config: dict,
    *,
    provider_name,
    model_name,
    connection=None,
    model_is_url: bool = False,
) -> dict | None:
    """Return what the review lists of one model config, or None when it has nothing to show.

    A model config sends its requests, with the secrets it names, to wherever the file says;
    the importer must see both before the first run. A config with neither must not open the
    review dialog on every import.

    Args:
        entity_type: The config's type, which tells where it names secrets.
        file_index: The config's position among the file's entries of its type, skipped ones
            counted too: the review dialog matches its rows to the file by position.
        connection: The entry's connection values, whatever the file has there.
        model_is_url: Whether the model's name may be used as the request URL.
    """
    shown_connection = (
        {key: str(value) for key, value in connection.items() if _has_code(value)}
        if isinstance(connection, dict)
        else {}
    )
    secret_names = names_used_when_created(entity_type, config)
    if not shown_connection and not secret_names and not model_is_url:
        return None
    return {
        "kind": kind,
        "file_index": file_index,
        "name": _optional_text(config.get("custom_name")),
        "provider_name": _optional_text(provider_name),
        "model_name": _optional_text(model_name),
        "model_is_url": model_is_url,
        "connection": shown_connection,
        "secret_names": secret_names,
    }


def _models_by_file_id(model_entries, *, org_id: int | None) -> dict:
    """Return the model an import into `org_id` maps each file id to.

    Exactly as the importer's IDMapper: by the raw file id under Python equality
    (True == 1, 5.0 == 5), the first entry with an id winning among those the import keeps.
    Any other rule lets a crafted file show one model and import another. An id whose every
    model the import leaves out gives the first of them. Queries the providers only for a
    file that repeats an id.
    """
    models = [
        model
        for model in (model_entries if isinstance(model_entries, list) else [])
        if isinstance(model, dict) and "id" in model and isinstance(model["id"], Hashable)
    ]
    if org_id is not None and len({model["id"] for model in models}) < len(models):
        available_names = available_provider_names()
        # Stable: the kept models keep their order and come first.
        models.sort(key=lambda model: not has_available_provider(model, available_names))
    models_by_id: dict = {}
    for model in models:
        models_by_id.setdefault(model["id"], model)
    return models_by_id


def _project_model_configs(
    kind: str,
    entity_type: EntityType,
    model_entity_type: EntityType,
    configs: list,
    data: dict,
    *,
    org_id: int | None = None,
) -> list:
    models_by_id = _models_by_file_id(data.get(model_entity_type), org_id=org_id)
    items = []
    for file_index, config in enumerate(configs):
        if not isinstance(config, dict):
            continue
        model_id = config.get("model")
        model = models_by_id.get(model_id, {}) if isinstance(model_id, Hashable) else {}
        model_name = model.get("name")
        # LiteLLM may use a model name holding a URL as the request URL (see _routed_destination).
        model_is_url = isinstance(model_name, str) and "://" in model_name
        item = model_config_review_item(
            kind,
            entity_type,
            file_index,
            config,
            provider_name=model.get("provider_name"),
            model_name=model_name,
            connection=config.get("connection"),
            model_is_url=model_is_url,
        )
        if item is not None:
            items.append(item)
    return items


def _project_decision_configs(configs: list, data: dict, *, org_id: int | None = None) -> list:
    items = [
        model_config_review_item(
            "decision_config",
            EntityType.DECISION_CONFIG,
            file_index,
            config,
            provider_name=config.get("provider"),
            model_name=config.get("model_name"),
            connection=config.get("connection"),
        )
        for file_index, config in enumerate(configs)
        if isinstance(config, dict)
    ]
    return [item for item in items if item is not None]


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
    return _project_model_configs(
        "llm_config", EntityType.LLM_CONFIG, EntityType.LLM_MODEL, configs, data, org_id=org_id
    )


def register_ai_models_review_projectors() -> None:
    """Register the review projector of the LLM, embedding and decision configs."""
    register_review_projector(EntityType.LLM_CONFIG, _project_llm_configs)
    register_review_projector(
        EntityType.EMBEDDING_CONFIG,
        partial(
            _project_model_configs,
            "embedding_config",
            EntityType.EMBEDDING_CONFIG,
            EntityType.EMBEDDING_MODEL,
        ),
    )
    register_review_projector(EntityType.DECISION_CONFIG, _project_decision_configs)
