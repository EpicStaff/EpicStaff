from application.ports import AbstractEmbedder
from domain.models import EmbeddingConfig
from infrastructure.naive.embedders import strategies


def build_embedder(provider: str, api_key: str | None, config: EmbeddingConfig) -> AbstractEmbedder:
    """Create the embedder for `provider`.

    Every provider is accepted: one litellm does not support fails inside the embedding
    call, as an `EmbeddingError`.

    Args:
        provider: Provider row name; `cohere` gets its own embedder, every other provider
            the generic litellm one.
        config: Configuration passed to the embedder.
    """
    if provider == "cohere":
        return strategies.CohereLiteLLMEmbedder(api_key, config)
    return strategies.LiteLLMEmbedder(api_key, config)
