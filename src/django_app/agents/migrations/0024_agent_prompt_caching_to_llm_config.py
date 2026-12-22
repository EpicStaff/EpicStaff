"""Carry the agent's prompt caching switch over to the LLM configs the agent runs with.

Prompt caching moves from the agent to the LLM config's `cache_control` setting. Forward,
for every agent with `prompt_caching_enabled` on, soft-deleted ones included, these
configs get `parameters["cache_control"] = True`:

- its own `llm_config`, when it does not use the organization's default;
- its `fallback_llm_config`;
- its organization's default agent config (`DefaultModels.agent_llm_config`), when it does.

A config is only marked when the committed `ai_models/data/catalog.json` lists
`cache_control` in its model's `parameter_names`: a stored setting the model does not take
makes the parameter validation refuse every run of that config. A config that already
stores a `cache_control` value keeps it. A missing catalog file, or one not in the expected
shape, stops the migration, so 0025 cannot drop the agent column before the switch is
carried over.

The catalog is read with `json` by the reader frozen below, never through the `ai_models`
classes, so later changes to those classes cannot change what this migration does.
"""

import json
from pathlib import Path

from django.db import migrations
from loguru import logger

CATALOG_PATH = Path(__file__).resolve().parents[2] / "ai_models" / "data" / "catalog.json"
BATCH_SIZE = 500

LLM_KIND = "llm"
PROMPT_CACHING_PARAMETER = "cache_control"


class _FrozenCatalogReader:
    """The committed catalog's LLM models; the catalog format as of this migration."""

    def __init__(self, providers: dict, llm_models: dict) -> None:
        self._providers = providers
        self._llm_models = llm_models
        self._provider_by_alias = {
            alias: name for name, provider in providers.items() for alias in provider["aliases"]
        }
        self._models_by_lookup_name: dict[str, dict] = {}

    @classmethod
    def load(cls, path: Path) -> "_FrozenCatalogReader":
        """Return the reader; raise when the file is missing or has another shape."""
        try:
            data = json.loads(path.read_text())
            problem = _shape_problem(data)
        except (OSError, ValueError) as error:
            problem = str(error)
        if problem is not None:
            raise RuntimeError(
                f"Model catalog {path} not usable ({problem}); the agents' prompt caching "
                "switch cannot be carried over to their LLM configs"
            )
        return cls(data["providers"], data["models"][LLM_KIND])

    def llm_model(self, provider_name: str, model_name: str) -> dict | None:
        """Return the catalog entry of the model; None when the catalog does not know it."""
        provider_name = provider_name.strip().lower()
        provider_name = self._provider_by_alias.get(provider_name, provider_name)
        provider = self._providers.get(provider_name)
        if provider is None or LLM_KIND not in provider["kinds"]:
            return None
        if provider_name not in self._models_by_lookup_name:
            self._models_by_lookup_name[provider_name] = {
                _lookup_name(provider_name, name): model
                for name, model in self._llm_models.get(provider_name, {}).items()
            }
        return self._models_by_lookup_name[provider_name].get(
            _lookup_name(provider_name, model_name)
        )


def _lookup_name(provider_name: str, model_name: str) -> str:
    # litellm_lookup_name of src/shared/litellm_model_names.py, frozen: rows and catalog keys
    # hold a model as "<provider>/<name>" or bare, and both forms name the same model.
    model_name = model_name.strip()
    if model_name.startswith(f"{provider_name}/"):
        return model_name
    return f"{provider_name}/{model_name}"


def _is_text_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _shape_problem(data: object) -> str | None:
    """Name the first part of the catalog the reader cannot read; None when it reads all of it."""
    if not isinstance(data, dict):
        return "not a JSON object"
    providers, models = data.get("providers"), data.get("models")
    if not isinstance(providers, dict) or not isinstance(models, dict):
        return "no providers or models mapping"
    for name, provider in providers.items():
        if not (
            isinstance(provider, dict)
            and _is_text_list(provider.get("aliases"))
            and _is_text_list(provider.get("kinds"))
        ):
            return f"provider {name} has another shape"
    if not isinstance(models.get(LLM_KIND), dict):
        return f"no {LLM_KIND} models mapping"
    for provider_name, by_name in models[LLM_KIND].items():
        if not isinstance(by_name, dict) or any(
            not isinstance(model, dict) or not _is_text_list(model.get("parameter_names"))
            for model in by_name.values()
        ):
            return f"{LLM_KIND} models of {provider_name} have another shape"
    return None


def _config_ids_of_caching_agents(apps) -> set[int]:
    agent_model = apps.get_model("agents", "AgentDefinition")
    default_models_model = apps.get_model("ai_models", "DefaultModels")
    config_ids = set()
    org_ids_on_default = set()
    # The base manager: soft-deleted agents count like live ones.
    agents = agent_model._base_manager.filter(prompt_caching_enabled=True).values_list(
        "llm_config_id", "fallback_llm_config_id", "use_default_llm_config", "org_id"
    )
    for llm_config_id, fallback_llm_config_id, use_default_llm_config, org_id in agents:
        if use_default_llm_config:
            org_ids_on_default.add(org_id)
        elif llm_config_id is not None:
            config_ids.add(llm_config_id)
        if fallback_llm_config_id is not None:
            config_ids.add(fallback_llm_config_id)
    config_ids.update(
        default_models_model._base_manager.filter(
            org_id__in=org_ids_on_default, agent_llm_config__isnull=False
        ).values_list("agent_llm_config_id", flat=True)
    )
    return config_ids


def carry_prompt_caching_to_llm_configs(apps, schema_editor):
    config_ids = _config_ids_of_caching_agents(apps)
    if not config_ids:
        return
    catalog = _FrozenCatalogReader.load(CATALOG_PATH)
    config_model = apps.get_model("ai_models", "LLMConfig")
    configs = (
        config_model._base_manager.filter(pk__in=config_ids)
        .select_related("model__llm_provider")
        .only("pk", "parameters", "model__name", "model__llm_provider__name")
    )
    marked = []
    skipped = 0
    already_set = 0
    for config in configs:
        parameters = config.parameters if isinstance(config.parameters, dict) else {}
        if PROMPT_CACHING_PARAMETER in parameters:
            already_set += 1
            continue
        catalog_model = None
        if config.model is not None and config.model.llm_provider is not None:
            catalog_model = catalog.llm_model(config.model.llm_provider.name, config.model.name)
        if (
            catalog_model is None
            or PROMPT_CACHING_PARAMETER not in catalog_model["parameter_names"]
        ):
            skipped += 1
            continue
        config.parameters = {**parameters, PROMPT_CACHING_PARAMETER: True}
        marked.append(config)
    config_model._base_manager.bulk_update(marked, ["parameters"], batch_size=BATCH_SIZE)
    logger.info(
        "Prompt caching turned on for {} LLM config(s) of agents that had it on; skipped {} "
        "whose model does not offer it and {} that already store a value",
        len(marked),
        skipped,
        already_set,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("agents", "0023_agentdefinition_use_default_llm_config"),
        ("ai_models", "0014_llmconfig_cache_prices"),
    ]

    operations = [
        # Backward is a no-op: the configs keep the setting, which users can turn off.
        migrations.RunPython(carry_prompt_caching_to_llm_configs, migrations.RunPython.noop),
    ]
