import json
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import litellm
import settings
from application.ports import AbstractEmbedder
from domain.errors import EmbedderRateLimitError
from domain.models import Embedding, EmbeddingConfig
from infrastructure.database.mappers.embedding_arguments import embedding_call_arguments
from infrastructure.spend_meter import SpendMeter
from infrastructure.token_estimation import count_tokens_batch, qualified_model_name
from infrastructure.usage_cost import embedding_cost
from loguru import logger
from src.shared.litellm_model_names import litellm_call_model, litellm_routed_provider
from src.shared.models.ai_providers import EmbedderConfigData
from tenacity import (
    RetryCallState,
    retry,
    stop_after_attempt,
    wait_exponential,
    wait_random,
)

# graphrag_llm's ExponentialRetry defaults (2, 4, 8 ... seconds plus up to 1s of jitter), so
# naive and graph RAG ride out a rate limit alike.
_RATE_LIMIT_RETRIES = 7
_BACKOFF_BASE_SECONDS = 2
_exponential_backoff = wait_exponential(multiplier=_BACKOFF_BASE_SECONDS) + wait_random(0, 1)
# Bounds one wait so a document never stalls for long: backoff is capped at it, and a
# provider asking for a longer wait fails the call at once.
_MAX_WAIT_SECONDS = 60
# A google.protobuf.Duration in JSON: seconds with an optional fraction and an "s" suffix.
_GOOGLE_DURATION = re.compile(r"(\d+(?:\.\d+)?)s")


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


def _retry_after_header_seconds(error: BaseException) -> float | None:
    """Return the wait in the provider's `Retry-After` header, or None when there is none.

    `Retry-After` is either seconds or an HTTP date. Through `litellm.aembedding` the
    provider's real headers are only on `litellm_response_headers` (set by litellm, may be
    absent); `headers` and `response.headers` are checked after it as fallbacks.
    """
    response = getattr(error, "response", None)
    for headers in (
        getattr(error, "litellm_response_headers", None),
        getattr(error, "headers", None),
        getattr(response, "headers", None),
    ):
        value = headers and (headers.get("retry-after") or headers.get("Retry-After"))
        if not value:
            continue
        try:
            return max(0.0, float(value))
        except ValueError:
            pass
        try:
            retry_at = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            continue
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=UTC)
        return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())
    return None


def _json_object_in(text: str) -> dict | None:
    """Return the first JSON object embedded in `text`, or None when it holds none."""
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            found, _ = decoder.raw_decode(text, start)
        except ValueError:
            start = text.find("{", start + 1)
            continue
        if isinstance(found, dict):
            return found
        start = text.find("{", start + 1)
    return None


def _google_retry_delay_seconds(error: BaseException) -> float | None:
    """Return the wait in a Google `RetryInfo.retryDelay`, or None when there is none.

    Gemini sends no `Retry-After`; it names the wait in the 429 body's `details` as a
    duration string such as "23s". litellm keeps that body only inside the error message,
    so the JSON is extracted from the message text. Anything unexpected yields None.
    """
    body = _json_object_in(str(getattr(error, "message", None) or error))
    provider_error = (body or {}).get("error")
    details = provider_error.get("details") if isinstance(provider_error, dict) else None
    if not isinstance(details, list):
        return None
    for detail in details:
        if not isinstance(detail, dict):
            continue
        if not str(detail.get("@type", "")).endswith("google.rpc.RetryInfo"):
            continue
        match = _GOOGLE_DURATION.fullmatch(str(detail.get("retryDelay", "")).strip())
        return float(match.group(1)) if match else None
    return None


def _requested_wait_seconds(error: BaseException) -> float | None:
    """Return the wait the provider asked for, `Retry-After` first, or None when it named none."""
    retry_after = _retry_after_header_seconds(error)
    return retry_after if retry_after is not None else _google_retry_delay_seconds(error)


def _should_retry(retry_state: RetryCallState) -> bool:
    """Retry a rate-limited call unless the provider asked for a wait over the cap.

    Waiting longer than `_MAX_WAIT_SECONDS` would stall the document, and retrying sooner
    than asked only meets the same limit, so the call fails at once instead.
    """
    error = retry_state.outcome.exception()
    if not isinstance(error, litellm.RateLimitError):
        return False
    requested_wait = _requested_wait_seconds(error)
    if requested_wait is not None and requested_wait > _MAX_WAIT_SECONDS:
        logger.warning(
            "Embedding provider asked to wait {:.0f}s, over the {}s cap; the document fails now",
            requested_wait,
            _MAX_WAIT_SECONDS,
        )
        return False
    return True


def _rate_limit_wait(retry_state: RetryCallState) -> float:
    """Wait exactly what the provider asked for, else back off exponentially up to the cap.

    `_should_retry` has already refused a requested wait over the cap.
    """
    requested_wait = _requested_wait_seconds(retry_state.outcome.exception())
    if requested_wait is not None:
        return requested_wait
    return min(_exponential_backoff(retry_state), _MAX_WAIT_SECONDS)


def _log_rate_limit_retry(retry_state: RetryCallState) -> None:
    logger.warning(
        "Embedding provider rate limited the call, retry {} of {} in {:.1f}s",
        retry_state.attempt_number,
        _RATE_LIMIT_RETRIES,
        retry_state.upcoming_sleep,
    )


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
        try:
            response = await self._request_embedding(text)
        except litellm.RateLimitError as error:
            raise EmbedderRateLimitError(
                provider=self.config.provider, model=self.config.model
            ) from error
        result = response.data
        vector = result[0]["embedding"] if result else []
        tokens = await self._billed_tokens(response, text)
        if self.meter is not None:
            cost_usd = embedding_cost(
                qualified_model_name(self.config.provider, self.config.model), tokens
            )
            await self.meter.record(prompt_tokens=tokens, cost_usd=cost_usd)
        return Embedding(vector=vector, tokens=tokens)

    @retry(
        retry=_should_retry,
        stop=stop_after_attempt(_RATE_LIMIT_RETRIES + 1),
        wait=_rate_limit_wait,
        before_sleep=_log_rate_limit_retry,
        reraise=True,
    )
    async def _request_embedding(self, text: str):
        """Call the provider, retrying a rate-limited call with exponential backoff.

        A wait the provider asked for (`Retry-After`, or Gemini's `retryDelay`) replaces the
        backoff and is waited exactly. A requested wait over `_MAX_WAIT_SECONDS` is not
        retried at all; backoff is capped at it. The last `RateLimitError` is re-raised.
        """
        model = litellm_call_model(
            self.config.provider, self.config.model, self.config.connection.get("deployment_id")
        )
        return await litellm.aembedding(
            input=[text],
            model=model,
            custom_llm_provider=litellm_routed_provider(model),
            **{
                **embedding_call_arguments(self.config.parameters),
                **_connection_arguments(self.config, self.api_key),
                **self._extra_params(),
            },
        )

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
