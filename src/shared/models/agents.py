from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .ai_providers import LLMData
from .knowledge import RagSearchConfig
from .storage_scope import StorageCredentials
from .tools import BaseToolData


class RealtimeAgentChatData(BaseModel):
    role: str
    goal: str
    backstory: str
    org_id: int
    user_id: int | None = None
    rt_agent_definition_id: int | None = None
    knowledge_collection_id: int | None
    rag_type_id: str | None = None
    rag_search_config: RagSearchConfig | None = None
    rag_embedder_api_key: str | None = None
    rag_embedder_api_key_secret_id: int | None = Field(default=None, exclude=True)
    rag_llm_api_key: str | None = None
    rag_llm_api_key_secret_id: int | None = Field(default=None, exclude=True)
    rag_embedder_extra_headers: dict[str, str] | None = None
    rag_llm_extra_headers: dict[str, str] | None = None
    # Keyed by LiteLLM argument; markers until SecretResolver fills the published copy.
    rag_embedder_connection: dict[str, str] | None = None
    rag_embedder_parameters: dict[str, Any] | None = None
    rag_llm_connection: dict[str, str] | None = None
    rag_llm_parameters: dict[str, Any] | None = None
    # The LiteLLM argument each API key is sent as (`oci_key` for OCI).
    rag_embedder_main_secret_argument: str = "api_key"
    rag_llm_main_secret_argument: str = "api_key"
    llm: LLMData | None = None
    rt_model_name: str
    # Per-token prices of the voice model, from Django's litellm price list; `{}` when unknown.
    rt_model_prices: dict[str, float] = {}
    rt_api_key: str | None = None
    rt_api_key_secret_id: int | None = Field(default=None, exclude=True)
    rt_base_url: str | None = None
    transcript_model_name: str | None = None
    transcript_api_key: str | None = None
    transcript_api_key_secret_id: int | None = Field(default=None, exclude=True)
    temperature: float | None
    memory: bool
    tools: list[BaseToolData] = []
    connection_key: str
    storage_credentials: StorageCredentials | None = None
    wake_word: str | None
    stop_prompt: str | None
    language: str | None
    voice_recognition_prompt: str | None
    voice: str
    input_audio_format: Literal["pcm16", "g711_ulaw", "g711_alaw"] = "pcm16"
    output_audio_format: Literal["pcm16", "g711_ulaw", "g711_alaw"] = "pcm16"
    rt_provider: str = "openai"  # "openai" | "elevenlabs" | "gemini"
    model_config = ConfigDict(from_attributes=True)
