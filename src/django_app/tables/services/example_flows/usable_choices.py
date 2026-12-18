"""The AI models, role defaults and indexes an organization can bind an example to.

One filter for the "Save as flow" modal (`save-options`) and the save itself, so the two
never disagree.
"""

from ai_models.default_model_config import DefaultModelRole
from ai_models.models import DefaultModels, LLMConfig
from ai_models.repository import CatalogRepository
from tables.models.knowledge_models import SourceCollection
from tables.services.example_flows.catalog import Example, KnowledgeSlot
from tables.services.rag_registry import RAG_TYPE_REGISTRY

# Providers that run on a local server and need no provider key. A constant, not a
# provider registry field: at run time providers come from the committed
# ai_models/data/catalog.json, so a new field would mean rebuilding that catalog.
KEYLESS_PROVIDERS = frozenset({"ollama", "hosted_vllm", "vllm", "xinference"})

# The `kind` of an LLM slot, mapped to the default that role runs on.
_ROLE_DEFAULTS = {
    "agent": DefaultModelRole.AGENT,
    "cdt": DefaultModelRole.CLASSIFICATION_DECISION_TABLE,
}
# The NaiveRag and GraphRag statuses of an index that is built and up to date.
_COMPLETED_STATUS = "completed"


def usable_llm_config_ids(org_id: int) -> list[int]:
    """Return the ids of the organization's usable AI models, ascending.

    Usable: visible, on a model whose provider the provider registry knows, and either
    holding a provider key or on a provider in KEYLESS_PROVIDERS. One query.
    """
    repository = CatalogRepository.default()
    usable_ids = []
    for config_id, api_key_secret_id, provider_name in (
        LLMConfig.objects.filter(org_id=org_id, is_visible=True)
        .values_list("id", "api_key_secret_id", "model__llm_provider__name")
        .order_by("id")
    ):
        provider = repository.provider(provider_name) if provider_name else None
        if provider is not None and (
            api_key_secret_id is not None or provider.name in KEYLESS_PROVIDERS
        ):
            usable_ids.append(config_id)
    return usable_ids


def usable_default_llm_config_ids(org_id: int) -> dict[str, int | None]:
    """Return the organization's default of each slot role (`agent`, `cdt`), or None.

    A default counts only when it is itself a usable AI model. Two queries.
    """
    defaults = (
        DefaultModels.objects.filter(org_id=org_id).values(*_ROLE_DEFAULTS.values()).first() or {}
    )
    usable_ids = set(usable_llm_config_ids(org_id))
    return {
        role: defaults.get(field) if defaults.get(field) in usable_ids else None
        for role, field in _ROLE_DEFAULTS.items()
    }


def usable_index_candidates(org_id: int, rag_type: str) -> list[dict]:
    """Return one candidate per completed `rag_type` index in the organization's live collections.

    Each is `{collection_id, collection_name, rag_id, embedder_name}`, ordered by collection
    name, then RAG id; `embedder_name` is the embedding config's name, as
    `CollectionManagementService.get_rag_configurations` reports it. One query.
    """
    descriptor = RAG_TYPE_REGISTRY[rag_type]
    rows = (
        descriptor.model.objects.filter(
            rag_status=_COMPLETED_STATUS,
            base_rag_type__source_collection__in=SourceCollection.objects.filter(org_id=org_id),
        )
        .order_by("base_rag_type__source_collection__collection_name", descriptor.id_field)
        .values(
            "base_rag_type__source_collection_id",
            "base_rag_type__source_collection__collection_name",
            descriptor.id_field,
            "embedder__custom_name",
        )
    )
    return [
        {
            "collection_id": row["base_rag_type__source_collection_id"],
            "collection_name": row["base_rag_type__source_collection__collection_name"],
            "rag_id": row[descriptor.id_field],
            "embedder_name": row["embedder__custom_name"],
        }
        for row in rows
    ]


def index_candidates_by_slot(
    slots: tuple[KnowledgeSlot, ...], org_id: int
) -> dict[str, list[dict]]:
    """Return each knowledge slot's `usable_index_candidates`. One query per RAG type."""
    candidates_by_rag_type = {}
    for slot in slots:
        if slot.rag_type not in candidates_by_rag_type:
            candidates_by_rag_type[slot.rag_type] = usable_index_candidates(org_id, slot.rag_type)
    return {slot.key: candidates_by_rag_type[slot.rag_type] for slot in slots}


def save_options(example: Example, org_id: int) -> dict:
    """Return the choices a save of `example` into `org_id` accepts.

    `{llm_config_ids, default_llm_config_ids, knowledge}`, where `knowledge` maps each
    knowledge slot key to its candidates. The caller checks the read permissions.
    """
    return {
        "llm_config_ids": usable_llm_config_ids(org_id),
        "default_llm_config_ids": usable_default_llm_config_ids(org_id),
        "knowledge": index_candidates_by_slot(example.requirements.knowledge_slots, org_id),
    }
