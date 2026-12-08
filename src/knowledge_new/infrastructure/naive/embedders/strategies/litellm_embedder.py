import litellm
import settings
from application.ports import AbstractEmbedder
from domain.models import Embedding, EmbeddingConfig
from infrastructure.database.mappers.embedding_arguments import embedding_call_arguments
from infrastructure.spend_meter import SpendMeter
from infrastructure.token_estimation import count_tokens_batch, qualified_model_name
from infrastructure.usage_cost import embedding_cost
from src.shared.litellm_model_names import litellm_call_model, litellm_routed_provider
from src.shared.models.ai_providers import EmbedderConfigData


def _connection_arguments(config: EmbeddingConfig, api_key: str | None) -> dict:
    """The key, connection arguments and headers for `config`, applied to every provider.

    The embedding config's own `api_base` and `extra_headers` win; the deployment-wide
    `CUSTOM_EMBED_BASE_URL` is the fallback base URL.

    `api_base` is the OpenAI-style base that litellm appends `/embeddings` to,
    not the full embeddings URL. Holds secrets: never log it.
    """
    arguments = EmbedderConfigData(
        model=config.model,
        connection=config.connection,
        main_secret_argument=config.main_secret_argument,
        api_key=api_key,
    ).connection_kwargs()
    if "api_base" not in arguments and settings.CUSTOM_EMBED_BASE_URL:
        arguments["api_base"] = settings.CUSTOM_EMBED_BASE_URL
    if config.extra_headers:
        arguments["extra_headers"] = config.extra_headers
    return arguments


class LiteLLMEmbedder(AbstractEmbedder):
    """Embed text through litellm, naming the model with the shared rule for `config.provider`.

    With a `meter`, each call is refused at the organisation's spend limit and its cost
    is recorded right after it.
    """

    def __init__(
        self, api_key: str | None, config: EmbeddingConfig, meter: SpendMeter | None = None
    ):
        super().__init__(api_key, config)
        self.meter = meter

    async def _embed(self, text: str) -> Embedding:
        text = text.replace("\n", " ")
        if self.meter is not None:
            await self.meter.check()
        model = litellm_call_model(
            self.config.provider, self.config.model, self.config.connection.get("deployment_id")
        )
        response = await litellm.aembedding(
            input=[text],
            model=model,
            custom_llm_provider=litellm_routed_provider(model),
            **{
                **embedding_call_arguments(self.config.parameters),
                **_connection_arguments(self.config, self.api_key),
                **self._extra_params(),
            },
        )
        result = response.data
        vector = result[0]["embedding"] if result else []
        tokens = await self._billed_tokens(response, text)
        if self.meter is not None:
            cost_usd = embedding_cost(
                qualified_model_name(self.config.provider, self.config.model), tokens
            )
            await self.meter.record(prompt_tokens=tokens, cost_usd=cost_usd)
        return Embedding(vector=vector, tokens=tokens)

    async def _billed_tokens(self, response, text: str) -> int:
        """Return the prompt tokens the provider reported for `response`.

        Some providers return no usage; the count is then litellm's local tokenizer
        estimate for `text`, which is close but not what the provider billed. It runs
        off the event loop.
        """
        usage = getattr(response, "usage", None)
        reported = getattr(usage, "prompt_tokens", None)
        if reported:
            return reported
        model = qualified_model_name(self.config.provider, self.config.model)
        (counted,) = await count_tokens_batch(model, [text])
        return counted

    def _extra_params(self) -> dict:
        """Provider-specific params merged into the litellm call."""
        return {}


class CohereLiteLLMEmbedder(LiteLLMEmbedder):
    def _extra_params(self) -> dict:
        # Cohere v3 defaults to `search_document`; keep the pre-litellm behaviour.
        return {"input_type": "search_query"}
