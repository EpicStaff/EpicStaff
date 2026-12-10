import abc

from domain.errors import EmbedderRateLimitError, EmbeddingError
from domain.models import Embedding, EmbeddingConfig


class AbstractEmbedder(abc.ABC):
    """Abstract base for turning text into an embedding vector."""

    def __init__(self, api_key: str | None, config: EmbeddingConfig):
        self.api_key = api_key
        self.config = config

    async def embed(self, text: str) -> Embedding:
        """Embed `text` into a vector, with the tokens the provider billed for it.

        Args:
            text: The text to embed.

        Raises:
            EmbedderRateLimitError: The provider stayed rate limited through every retry, or asked
                to wait longer than the embedder retries for.
            EmbeddingError: Embedding failed for any other reason.
        """
        try:
            return await self._embed(text)
        except EmbedderRateLimitError:
            # Its own code gives the user a rate-limit text instead of the generic failure.
            raise
        except Exception as e:
            # Provider and model only: the cause can carry the key or connection values.
            raise EmbeddingError(
                embedder=type(self).__name__,
                provider=self.config.provider,
                model=self.config.model,
            ) from e

    @abc.abstractmethod
    async def _embed(self, text: str) -> Embedding:
        """Return the embedding vector for `text` and the tokens it consumed.

        `embed` translates any error except `EmbedderRateLimitError` into
        `EmbeddingError`, so implementations need not wrap exceptions themselves; they
        raise `EmbedderRateLimitError` once their retries of a rate-limited call run out.
        """
