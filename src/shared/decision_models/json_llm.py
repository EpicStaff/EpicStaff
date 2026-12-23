import json
import re
from typing import Any

import litellm
from loguru import logger
from src.shared.litellm_model_names import litellm_call_model, litellm_generation_kwargs
from src.shared.models.ai_providers import LLMData
from src.shared.models.sessions import TokenUsage
from src.shared.spend import SpendSource, acheck, arecord, custom_price_cost

# litellm reports json_schema support for these providers, but their APIs reject it
# ("This response_format type is unavailable now") and only accept json_object.
JSON_OBJECT_ONLY_PROVIDERS = {"deepseek"}


def extract_first_json_object(text: str) -> Any:
    """Extract the first JSON object from a text string."""
    cleaned = text.replace("```", "")
    cleaned = re.sub(r"\bjson\b", "", cleaned, flags=re.IGNORECASE)

    start = cleaned.find("{")
    if start == -1:
        return text

    depth = 0
    for i in range(start, len(cleaned)):
        ch = cleaned[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                candidate = cleaned[start : i + 1]
                try:
                    return json.loads(candidate)
                except Exception:
                    return text
    return text


async def run_json_llm(
    prompt: str,
    llm: LLMData,
    output_schema: dict | str | None = None,
    *,
    redis=None,
    org_id: int | None = None,
    session_id: int | None = None,
    token_budget: int | None = None,
) -> tuple[Any, TokenUsage]:
    """Call LLM via litellm and parse JSON response.

    With ``redis`` set, the call is checked against the session's token budget before it
    runs and its usage is added to the session total right after it.

    Args:
        redis: A ``redis.asyncio.Redis`` client for the spend ledger.
        token_budget: Already resolved by the caller; ``None`` means no budget.

    Raises:
        TokenBudgetReached: The session's token budget refuses the call.
        SpendLimitReached: The organisation's spend limit refuses the call.
    """
    llm_config = llm.config
    litellm.drop_params = True

    response_format = None
    schema = output_schema
    if isinstance(schema, str) and schema.strip():
        try:
            schema = json.loads(schema)
        except (ValueError, TypeError):
            logger.warning(
                "Prompt output_schema is not valid JSON; sending request without a response_format."
            )
            schema = None
    messages = [{"role": "user", "content": prompt}]
    if isinstance(schema, dict) and schema:
        if llm.provider.lower().strip() in JSON_OBJECT_ONLY_PROVIDERS:
            response_format = {"type": "json_object"}
            # json_object mode carries no schema and requires the word "json" in the
            # prompt; the user-written prompt guarantees neither, so state both here.
            messages.insert(
                0,
                {
                    "role": "system",
                    "content": (
                        "Respond with a JSON object that matches this JSON schema: "
                        f"{json.dumps(schema)}"
                    ),
                },
            )
        else:
            response_format = {
                "type": "json_schema",
                "json_schema": {
                    "name": "cdt_prompt_output",
                    "schema": schema,
                    "strict": True,
                },
            }

    model = litellm_call_model(
        llm.provider, llm_config.model, llm_config.connection.get("deployment_id")
    )
    logger.debug("Calling litellm model={} (row provider {})", model, llm.provider)
    # Holds the resolved secrets: params are never logged.
    params = {
        "model": model,
        **litellm_generation_kwargs(
            llm_config, model=litellm_call_model(llm.provider, llm_config.model)
        ),
        **llm_config.connection_kwargs(),
        "response_format": response_format,
        "extra_headers": llm_config.extra_headers,
        "stream": False,
    }
    if redis is not None:
        await acheck(redis, org_id=org_id, session_id=session_id, token_budget=token_budget)
    resp = await litellm.acompletion(**{**params, "messages": messages})

    cached_tokens = 0
    cache_write_tokens = 0
    details = getattr(resp.usage, "prompt_tokens_details", None) if hasattr(resp, "usage") else None
    if details is not None:
        cached_tokens = getattr(details, "cached_tokens", 0) or 0
        # litellm's Usage copies Anthropic's cache_creation_input_tokens here too.
        cache_write_tokens = getattr(details, "cache_creation_tokens", 0) or 0

    usage = TokenUsage(
        total_tokens=getattr(resp.usage, "total_tokens", 0) if hasattr(resp, "usage") else 0,
        prompt_tokens=getattr(resp.usage, "prompt_tokens", 0) if hasattr(resp, "usage") else 0,
        completion_tokens=getattr(resp.usage, "completion_tokens", 0)
        if hasattr(resp, "usage")
        else 0,
        successful_requests=1,
        cached_prompt_tokens=cached_tokens,
        cache_write_prompt_tokens=cache_write_tokens,
    )

    if llm_config.input_cost_per_token is not None and llm_config.output_cost_per_token is not None:
        cost = custom_price_cost(usage.model_dump(), llm_config.model_dump())
    else:
        try:
            cost = litellm.completion_cost(completion_response=resp)
        except Exception:
            cost = 0.0  # litellm raises for models without a pricing entry — don't crash CDT
    usage.total_cost_usd = cost
    if redis is not None:
        await arecord(
            redis,
            org_id=org_id,
            usage=usage,
            source=SpendSource.CLASSIFICATION,
            session_id=session_id,
        )

    content = resp.choices[0].message.content
    if not isinstance(content, str):
        return content, usage
    return extract_first_json_object(content), usage
