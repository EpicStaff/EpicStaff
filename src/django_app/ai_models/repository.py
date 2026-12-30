"""Read-only access to the model catalog at run time."""

import functools
from datetime import UTC, date, datetime
from pathlib import Path

from src.shared.litellm_model_names import litellm_lookup_name

from ai_models.domain.catalog import Catalog
from ai_models.domain.specs import (
    ModelKind,
    ModelSpec,
    ParameterSpec,
    ProviderSpec,
    VoiceModelSpec,
    VoiceModelsSpec,
)

_CATALOG_PATH = Path(__file__).parent / "data" / "catalog.json"


class CatalogRepository:
    """The one lookup point for providers, models and settings of the catalog.

    Only providers with a `ProviderSpec` are known: the catalog also stores models of
    providers the registry does not list, and those behave as an unknown provider. So does
    a provider listed for decisions only when asked about another kind: the Vercel gateway's
    LLMs are in LiteLLM's data, but no LLM config can run them. Every
    lookup by provider name also takes a provider's alias, the name a database
    `Provider` row may use for it, and every lookup by model name matches the name the
    way LiteLLM looks it up (`litellm_lookup_name`), so a stored `anthropic/claude-x`
    finds the catalog's `claude-x` and a stored `gemini-x` finds `gemini/gemini-x`.
    """

    def __init__(self, catalog: Catalog) -> None:
        self._catalog = catalog
        self._provider_by_alias = {
            alias: provider.name
            for provider in catalog.providers.values()
            for alias in provider.aliases
        }
        self._models_by_lookup_name: dict[tuple[ModelKind, str], dict[str, ModelSpec]] = {}

    @classmethod
    @functools.cache
    def default(cls) -> "CatalogRepository":
        """Return the repository of the committed `catalog.json`, loaded once per process."""
        return cls(Catalog.from_json(_CATALOG_PATH.read_text()))

    def providers(self, kind: ModelKind, include_deprecated: bool = False) -> list[ProviderSpec]:
        """Return the providers a user can pick for `kind`, recommended first, then by label.

        A provider is offered when it runs `kind` and has a model of that kind to offer,
        or takes custom model names for it. A model past its deprecation date counts only with
        `include_deprecated`.
        """
        models = self._all_models if include_deprecated else self._offered_models
        offered = [
            provider
            for provider in self._catalog.providers.values()
            if kind in provider.kinds
            and (provider.takes_custom_models(kind) or any(models(kind, provider.name)))
        ]
        return sorted(
            offered, key=lambda provider: (not provider.recommended, provider.label.casefold())
        )

    def models(
        self, kind: ModelKind, provider: str, search: str = "", include_deprecated: bool = False
    ) -> list[ModelSpec]:
        """Return `provider`'s models of `kind`, recommended first, then by name.

        `search` matches part of the name, ignoring case. Models past their deprecation
        date are left out unless `include_deprecated`.
        """
        provider = self._resolve(provider)
        models = (
            self._all_models(kind, provider)
            if include_deprecated
            else self._offered_models(kind, provider)
        )
        search = search.lower()
        return sorted(
            (model for model in models if search in model.name.lower()),
            key=lambda model: (not model.recommended, model.name),
        )

    def model(self, kind: ModelKind, provider: str, name: str) -> ModelSpec | None:
        """Return the model, deprecated or not; None when the catalog does not know it.

        `name` may be the catalog key or any name LiteLLM resolves to the same model.
        """
        provider = self._resolve(provider)
        if not self._is_known(kind, provider):
            return None
        models = self._catalog.models.get(kind, {}).get(provider, {})
        if name in models:
            return models[name]
        return self._lookup_index(kind, provider, models).get(litellm_lookup_name(provider, name))

    def provider(self, name: str) -> ProviderSpec | None:
        return self._catalog.providers.get(self._resolve(name))

    def parameter(self, name: str, provider: str) -> ParameterSpec:
        """Return the setting `name` as it applies to `provider`."""
        return self._catalog.parameters[name].for_provider(self._resolve(provider))

    def parameter_names(self, kind: ModelKind, provider: str, model_name: str) -> tuple[str, ...]:
        """Return the settings a `kind` config of `provider` and `model_name` may hold.

        A model the catalog does not know, or one whose provider no longer runs `kind`,
        gets the provider's common list, as a custom model does.
        """
        provider_spec = self.provider(provider)
        if provider_spec is None:
            return ()
        model = self.model(kind, provider, model_name)
        if model is not None and kind in provider_spec.kinds:
            return model.parameter_names
        return provider_spec.common_parameters.get(kind, ())

    def voice_providers(self) -> tuple[str, ...]:
        return tuple(self._catalog.voice_models)

    def voice_models(self, provider: str) -> VoiceModelsSpec:
        """Return the voice models `provider` offers today, in the registry's order.

        A default past its shutdown date is replaced by the first model still offered.
        A provider the catalog has no voice models for offers none.
        """
        listed = self._catalog.voice_models.get(provider)
        if listed is None:
            return VoiceModelsSpec(models=(), default_model=None)
        models = _offered_voice_models(listed.models)
        transcription_models = (
            None
            if listed.transcription_models is None
            else _offered_voice_models(listed.transcription_models)
        )
        return VoiceModelsSpec(
            models=models,
            default_model=_offered_default(listed.default_model, models),
            transcription_models=transcription_models,
            default_transcription_model=_offered_default(
                listed.default_transcription_model, transcription_models or ()
            ),
        )

    def _lookup_index(
        self, kind: ModelKind, provider: str, models: dict[str, ModelSpec]
    ) -> dict[str, ModelSpec]:
        key = (kind, provider)
        if key not in self._models_by_lookup_name:
            self._models_by_lookup_name[key] = {
                litellm_lookup_name(provider, name): model for name, model in models.items()
            }
        return self._models_by_lookup_name[key]

    def _resolve(self, provider: str) -> str:
        return self._provider_by_alias.get(provider, provider)

    def _is_known(self, kind: ModelKind, provider: str) -> bool:
        provider_spec = self._catalog.providers.get(provider)
        return provider_spec is not None and (
            kind is ModelKind.DECISION or provider_spec.kinds != (ModelKind.DECISION,)
        )

    def _all_models(self, kind: ModelKind, provider: str):
        if not self._is_known(kind, provider):
            return iter(())
        return iter(self._catalog.models.get(kind, {}).get(provider, {}).values())

    def _offered_models(self, kind: ModelKind, provider: str):
        return (
            model
            for model in self._all_models(kind, provider)
            if _is_offered_until(model.deprecation_date)
        )


def _is_offered_until(last_day: date | None) -> bool:
    return last_day is None or last_day >= datetime.now(UTC).date()


def _offered_voice_models(models: tuple[VoiceModelSpec, ...]) -> tuple[VoiceModelSpec, ...]:
    return tuple(model for model in models if _is_offered_until(model.shutdown_date))


def _offered_default(default: str | None, offered: tuple[VoiceModelSpec, ...]) -> str | None:
    names = [model.name for model in offered]
    return default if default in names else next(iter(names), None)
