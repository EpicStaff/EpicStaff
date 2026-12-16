"""
KnowledgeSearchTarget — the minimal wire-ready description of one search call.

Decoupled from ``CollectionSpec`` / ``SearchConfigEntry`` so that
``KnowledgeClient`` and ``KnowledgeSearchExecutor`` have no dependency on the
full collection model.  Carries the resolved embedder/LLM credentials the
knowledge_new REST search endpoint expects.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..models.knowledge import RagSearchConfig


class KnowledgeSearchTarget(BaseModel):
    """Immutable description of a single knowledge search operation.

    Passed to ``KnowledgeSearchExecutor`` and ``KnowledgeClient.search``
    instead of the full ``CollectionSpec``.
    """

    model_config = ConfigDict(frozen=True)

    collection_id: int
    rag_id: int
    rag_type: Literal["naive", "graph"]
    search_config: RagSearchConfig
    embedder_api_key: str | None = None
    llm_api_key: str | None = None
    embedder_extra_headers: dict[str, str] | None = None
    llm_extra_headers: dict[str, str] | None = None
    # Resolved connection arguments under their LiteLLM names; can hold secrets.
    embedder_connection: dict[str, str] | None = Field(default=None, repr=False)
    llm_connection: dict[str, str] | None = Field(default=None, repr=False)
    # The configs' settings the model catalog allows, as django_app sends them.
    embedder_parameters: dict[str, Any] | None = None
    llm_parameters: dict[str, Any] | None = None
    # The LiteLLM argument each API key is sent as (`oci_key` for OCI).
    embedder_main_secret_argument: str = "api_key"
    llm_main_secret_argument: str = "api_key"
    # The organisation the search's provider calls are charged to, and the session whose
    # total counts them. Without an organisation, knowledge_new checks no spend limit.
    org_id: int | None = None
    session_id: int | None = None
