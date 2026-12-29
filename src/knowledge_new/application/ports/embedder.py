import abc

from domain.enums import EmbeddingPurpose
from domain.errors import EmbedderRateLimitError, EmbeddingError
from domain.models import Embedding, EmbeddingConfig
from src.shared.spend import SpendLimitReached


class AbstractEmbedder(abc.ABC):
    """Abstract base for turning text into an embedding vector."""

    def __init__(self, api_key: str | None, config: EmbeddingConfig):
        self.api_key = api_key
        self.config = config

    async def embed(self, text: str, purpose: EmbeddingPurpose) -> Embedding:
        """Embed `text` into a vector, with the tokens the provider billed for it.

        Args:
            text: The text to embed.
            purpose: Whether `text` is an indexed document or a search query.

        Raises:
            SpendLimitReached: The organisation's spend limit refuses the call.
            EmbedderRateLimitError: The provider stayed rate limited through every retry, or asked
                to wait longer than the embedder retries for.
            EmbeddingError: Embedding failed for any other reason.
        """
        try:
            return await self._embed(text, purpose)
        except (SpendLimitReached, EmbedderRateLimitError):
            # Each has its own code: a spend refusal stops the work, a rate limit gets its own text.
            raise
        except Exception as e:
            # Provider and model only: the cause can carry the key or connection values.
            raise EmbeddingError(
                embedder=type(self).__name__,
                provider=self.config.provider,
                model=self.config.model,
            ) from e

    @abc.abstractmethod
    async def _embed(self, text: str, purpose: EmbeddingPurpose) -> Embedding:
        """Return the embedding vector for `text` and the tokens it consumed.

        `embed` translates any error except `SpendLimitReached` and `EmbedderRateLimitError`
        into `EmbeddingError`, so implementations need not wrap exceptions themselves; they
        raise `EmbedderRateLimitError` once their retries of a rate-limited call run out.
        """
