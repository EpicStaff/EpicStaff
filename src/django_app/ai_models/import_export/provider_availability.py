"""Leaves the models of providers this server does not have out of an import."""

from import_export.enums import EntityType, ImportSkipReason
from import_export.preparation import skipped_entries

from ai_models.models import Provider

_CONFIG_TYPE_BY_MODEL_TYPE = {
    EntityType.LLM_MODEL: EntityType.LLM_CONFIG,
    EntityType.EMBEDDING_MODEL: EntityType.EMBEDDING_CONFIG,
}


def available_provider_names() -> set[str]:
    # All names, not only the file's: its text may be one the database refuses (a NUL).
    return set(Provider.objects.values_list("name", flat=True))


def has_available_provider(model: dict, available_names: set[str]) -> bool:
    provider_name = model.get("provider_name")
    return isinstance(provider_name, str) and provider_name in available_names


def leave_out_models_of_missing_providers(export_data: dict) -> tuple[dict, list[dict]]:
    """Split off the LLM and embedding models whose provider has no row here, and their configs.

    Registered as an import exclusion (`register_import_exclusion`), so both import services
    run it on the prepared bundle, before anything is written. What refers to a left-out
    config is imported without one. The input is not modified. Costs one query, none when
    the file has no models.

    Returns:
        The bundle without those entries, and one skipped entry per entry left out, as
        `leave_out_skipped_entities` returns them plus `provider_name`; a config's is its
        model's, None when the file names none.
    """
    if not any(export_data.get(model_type) for model_type in _CONFIG_TYPE_BY_MODEL_TYPE):
        return export_data, []
    available_names = available_provider_names()
    kept = dict(export_data)
    skipped = []

    def leave_out(entity_type: EntityType, entry: dict, provider_name: str | None) -> None:
        [skipped_entry] = skipped_entries(
            entity_type, [entry], ImportSkipReason.PROVIDER_UNAVAILABLE
        )
        skipped.append({**skipped_entry, "provider_name": provider_name})

    for model_type, config_type in _CONFIG_TYPE_BY_MODEL_TYPE.items():
        kept_models = []
        provider_name_by_model_id = {}
        for model in export_data.get(model_type, []):
            if has_available_provider(model, available_names):
                kept_models.append(model)
                continue
            provider_name = model.get("provider_name")
            provider_name = None if provider_name is None else str(provider_name)
            provider_name_by_model_id[model.get("id")] = provider_name
            leave_out(model_type, model, provider_name)
        # A file that repeats a model id still imports the configs of the model kept.
        for model in kept_models:
            provider_name_by_model_id.pop(model.get("id"), None)
        if model_type in export_data:
            kept[model_type] = kept_models

        if config_type in export_data:
            kept[config_type] = []
            for config in export_data[config_type]:
                # Hashable: the shape check refuses an object or a list as `id` or `model`.
                model_id = config.get("model")
                if model_id in provider_name_by_model_id:
                    leave_out(config_type, config, provider_name_by_model_id[model_id])
                else:
                    kept[config_type].append(config)
    return kept, skipped
