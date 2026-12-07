"""Decide whether an organization may use an LLM or embedding model, and why not."""

from dataclasses import dataclass

from src.shared.litellm_model_names import litellm_call_model, litellm_routed_provider

from ai_models.domain.specs import ModelKind, ModelSpec, ProviderSpec
from ai_models.models import EmbeddingModel, LLMModel, OrganizationModelPolicy
from ai_models.repository import CatalogRepository
from ai_models.services.catalog_model_resolver import catalog_names

MODEL_NOT_ALLOWED = "Model is not allowed in this organization."
CUSTOM_MODELS_NOT_ALLOWED = "Custom models are not allowed in this organization."

# The granted and the enabled list of each kind, in that order.
LIST_FIELDS = {
    ModelKind.LLM: ("granted_llm_models", "enabled_llm_models"),
    ModelKind.EMBEDDING: ("granted_embedding_models", "enabled_embedding_models"),
}

# A catalog identity: the canonical catalog provider name and the catalog model name.
_Identity = tuple[str, str]


@dataclass(frozen=True)
class _OrganizationRules:
    custom_models_allowed: bool
    # Per kind, the granted and the enabled identities; None where a list is unrestricted.
    lists: dict[ModelKind, tuple[frozenset[_Identity] | None, ...]]


class ModelAccessService:
    """Answer whether an organization's model policy allows a model.

    One instance per request or per serializer: it caches each organization's policy, so
    a change saved while it lives is not seen. An organization without a policy row is
    unrestricted and allows custom models.
    """

    def __init__(self, repository: CatalogRepository | None = None) -> None:
        self._repository = repository or CatalogRepository.default()
        self._rules_by_org: dict[int, _OrganizationRules | None] = {}

    def block_reason(
        self, kind: ModelKind, model: LLMModel | EmbeddingModel | None, org_id: int
    ) -> str | None:
        """Return why `org_id` may not use `model`, or None when it may.

        A row the catalog knows, custom or not, is judged by its catalog identity against
        the granted and the enabled list, so a custom row named like a catalog model cannot
        bypass them; so is a built-in row the catalog no longer lists. An LLM row the
        catalog does not know under its own provider is looked up where litellm sends it
        (an OpenAI row named `claude-haiku-4-5` runs on Anthropic) and judged as that
        catalog model. Any other custom row depends only on the custom-models switch.
        Reads `model`'s provider: select it with the row to avoid a query per call.
        """
        if model is None:
            return None
        provider, name = catalog_names(model)
        return self.name_block_reason(kind, provider, name, org_id, is_custom=model.is_custom)

    def name_block_reason(
        self, kind: ModelKind, provider: str, name: str, org_id: int, *, is_custom: bool = True
    ) -> str | None:
        """Return why `org_id` may not use the model `name` of `provider`, or None when it may.

        Judges the names as `block_reason` judges a row of them, without the row.
        """
        rules = self._rules(org_id)
        if rules is None:
            return None
        catalog_model = self._catalog_model(kind, provider, name)
        if catalog_model is not None:
            identity = (catalog_model.provider, catalog_model.name)
        elif not is_custom:
            identity = (self._canonical_provider(provider), name)
        elif rules.custom_models_allowed:
            return None
        else:
            return CUSTOM_MODELS_NOT_ALLOWED
        if all(entries is None or identity in entries for entries in rules.lists[kind]):
            return None
        return MODEL_NOT_ALLOWED

    def allowed_catalog_models(
        self, kind: ModelKind, provider: str, org_id: int
    ) -> set[str] | None:
        """Return the catalog model names of `provider` that `org_id` may use, None when unrestricted.

        `provider` may be any of the provider's catalog names, aliases included. A name is
        returned when it is in both the granted and the enabled list, a `None` list
        counting as containing every model.
        """
        rules = self._rules(org_id)
        if rules is None:
            return None
        restricting = [entries for entries in rules.lists[kind] if entries is not None]
        if not restricting:
            return None
        provider = self._canonical_provider(provider)
        return set.intersection(
            *(
                {model for entry_provider, model in entries if entry_provider == provider}
                for entries in restricting
            )
        )

    def offered_providers(self, kind: ModelKind, org_id: int) -> list[ProviderSpec]:
        """Return the providers of `kind` the picker offers `org_id`, recommended first.

        A provider is offered when it has a catalog model `org_id` may use, or takes custom
        models while `org_id` allows them.
        """
        custom_models_allowed = self.custom_models_allowed(org_id)
        return [
            provider
            for provider in self._repository.providers(kind)
            if (provider.custom_models and custom_models_allowed)
            or self.offered_catalog_models(kind, provider.name, org_id)
        ]

    def offered_catalog_models(
        self, kind: ModelKind, provider: str, org_id: int, search: str = ""
    ) -> list[ModelSpec]:
        """Return `provider`'s catalog models of `kind` the picker offers `org_id`.

        The catalog's offered models (not past their deprecation date) that `org_id` may
        use, in the catalog's order; `search` matches part of the name.
        """
        allowed = self.allowed_catalog_models(kind, provider, org_id)
        return [
            model
            for model in self._repository.models(kind, provider, search=search)
            if allowed is None or model.name in allowed
        ]

    def custom_models_allowed(self, org_id: int) -> bool:
        """Return whether `org_id` may use custom models; True without a policy row."""
        rules = self._rules(org_id)
        return rules is None or rules.custom_models_allowed

    def _rules(self, org_id: int) -> _OrganizationRules | None:
        if org_id not in self._rules_by_org:
            policy = OrganizationModelPolicy.for_org(org_id)
            self._rules_by_org[org_id] = None if policy is None else _rules_of(policy)
        return self._rules_by_org[org_id]

    def _catalog_model(self, kind: ModelKind, provider: str, name: str) -> ModelSpec | None:
        catalog_model = self._repository.model(kind, provider, name)
        # Embeddings run on the row's own provider; only an LLM name may route elsewhere.
        if catalog_model is not None or kind is not ModelKind.LLM:
            return catalog_model
        call_model = litellm_call_model(provider, name)
        return self._repository.model(kind, litellm_routed_provider(call_model), call_model)

    def _canonical_provider(self, provider: str) -> str:
        provider_spec = self._repository.provider(provider)
        return provider_spec.name if provider_spec else provider


def _rules_of(policy: OrganizationModelPolicy) -> _OrganizationRules:
    return _OrganizationRules(
        custom_models_allowed=policy.custom_models_allowed,
        lists={
            kind: tuple(_identities(getattr(policy, field)) for field in fields)
            for kind, fields in LIST_FIELDS.items()
        },
    )


def _identities(entries: list[dict] | None) -> frozenset[_Identity] | None:
    if entries is None:
        return None
    return frozenset((entry["provider"], entry["model"]) for entry in entries)
