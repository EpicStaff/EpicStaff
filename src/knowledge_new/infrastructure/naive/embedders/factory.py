from application.ports import AbstractEmbedder
from domain.models import EmbeddingConfig
from infrastructure.naive.embedders import strategies
from infrastructure.spend_meter import SpendMeter


def build_embedder(
    provider: str,
    api_key: str | None,
    config: EmbeddingConfig,
    meter: SpendMeter | None = None,
) -> AbstractEmbedder:
    """Create the embedder for `provider`.

    Every provider is accepted: one litellm does not support fails inside the embedding
    call, as an `EmbeddingError`.

    Args:
        provider: Provider row name; every provider gets the litellm embedder, which reads
            the name from `config`.
        config: Configuration passed to the embedder.
        meter: Checks the spend limit before each call and records its cost; None
            leaves the calls unmetered.
    """
    return strategies.LiteLLMEmbedder(api_key, config, meter)
