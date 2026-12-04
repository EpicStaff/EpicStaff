"""The LiteLLM errors that move an LLM call from its primary config to its fallback config.

Used by the agent service (agent fallback LLM) and crew (classification decision table
fallback LLM), so both switch on the same errors. Imports litellm, so only import it from
a service that has litellm.

A class missing from the installed LiteLLM version is skipped with a warning instead of
being replaced by ``litellm.APIError``: every LiteLLM error subclasses ``APIError``, so
substituting it would make request errors such as ``ContextWindowExceededError`` switch too.
"""

import litellm
from loguru import logger

__all__ = ["FALLBACK_TRIGGERS"]

_FALLBACK_TRIGGER_NAMES = (
    "RateLimitError",
    "APIConnectionError",
    "Timeout",
    "InternalServerError",
    "ServiceUnavailableError",
    "BadGatewayError",
    "AuthenticationError",
    "PermissionDeniedError",
    "NotFoundError",
)


def _resolve_present_exception_classes(
    names: tuple[str, ...],
) -> tuple[type[BaseException], ...]:
    resolved = []

    for name in names:
        cls = getattr(litellm, name, None)

        if cls is None:
            logger.warning(
                "litellm.{} not found in installed version; it will not trigger the fallback LLM",
                name,
            )
            continue

        resolved.append(cls)

    return tuple(resolved)


FALLBACK_TRIGGERS: tuple[type[BaseException], ...] = _resolve_present_exception_classes(
    _FALLBACK_TRIGGER_NAMES
)
