from domain.models import EmbeddingConfig


def make_config(provider: str) -> EmbeddingConfig:
    """Build a minimal EmbeddingConfig for the given provider."""
    return EmbeddingConfig(provider=provider, model="m")
