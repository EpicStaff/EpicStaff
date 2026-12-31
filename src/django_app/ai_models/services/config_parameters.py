"""A stored config's `parameters` as a run sends them, refused when the model does not accept them.

Every payload that carries a config's settings to another service takes them from here.
A catalog update can lower a model's limit, drop a choice or drop a setting a config
stored; the run is then refused rather than sent something other than what the user set.
A config in the recycle bin, or a model the organization's model policy does not allow,
refuses the run too. Otherwise only settings block: a deprecated model or a connection
problem shows "needs review" and still runs. A model that thinks by default is sent `thinking` for a stored
`reasoning_effort` "none" (see `DefaultThinkingSpec`). A stored `cache_control` true is
sent as `{"type": "ephemeral"}` (automatic prompt caching); false is not sent.
"""

from typing import Any

from tables.exceptions import (
    ConfigInRecycleBinError,
    ConfigNeedsReviewError,
    ModelNotAllowedError,
)

from ai_models.domain.specs import (
    NO_REASONING_EFFORT,
    REASONING_EFFORT_PARAMETER,
    THINKING_PARAMETER,
    ModelKind,
)
from ai_models.models import EmbeddingConfig, LLMConfig
from ai_models.repository import CatalogRepository
from ai_models.services.config_validation import ConfigValidationService, parameters_to_send
from ai_models.services.model_access import ModelAccessService

_PROMPT_CACHING_PARAMETER = "cache_control"


def embedding_config_parameters(config: EmbeddingConfig) -> dict[str, Any]:
    """Return the embedding config's set settings; empty without a model or provider.

    Reads `config.model.embedding_provider`: select it with the config to avoid two queries.

    Raises:
        ConfigInRecycleBinError: The config is in the recycle bin.
        ModelNotAllowedError: The organization's model policy does not allow the model.
        ConfigNeedsReviewError: A set setting is one the model does not accept.
    """
    _refuse_if_binned_or_not_allowed(ModelKind.EMBEDDING, "Embedding", config)
    provider = config.model.embedding_provider if config.model else None
    if provider is None:
        return {}
    return _run_parameters(ModelKind.EMBEDDING, "Embedding", provider.name, config)


def llm_config_parameters(config: LLMConfig) -> dict[str, Any]:
    """Return the LLM config's set settings; empty without a model or provider.

    Reads `config.model.llm_provider`: select it with the config to avoid two queries.

    Raises:
        ConfigInRecycleBinError: The config is in the recycle bin.
        ModelNotAllowedError: The organization's model policy does not allow the model.
        ConfigNeedsReviewError: A set setting is one the model does not accept.
    """
    _refuse_if_binned_or_not_allowed(ModelKind.LLM, "LLM", config)
    provider = config.model.llm_provider if config.model else None
    if provider is None:
        return {}
    parameters = _run_parameters(ModelKind.LLM, "LLM", provider.name, config)
    parameters = _with_thinking_turned_off(provider.name, config.model.name, parameters)
    return _with_prompt_caching(parameters)


def _refuse_if_binned_or_not_allowed(
    kind: ModelKind, label: str, config: EmbeddingConfig | LLMConfig
) -> None:
    if not config.active:
        raise ConfigInRecycleBinError(label, config.custom_name)
    # Runs before the provider check: a model whose provider was deleted is still judged.
    reason = ModelAccessService().block_reason(kind, config.model, config.org_id)
    if reason is not None:
        raise ModelNotAllowedError(label, config.custom_name, config.model.name, reason)


def _run_parameters(
    kind: ModelKind, label: str, provider: str, config: EmbeddingConfig | LLMConfig
) -> dict[str, Any]:
    parameters = parameters_to_send(config.parameters)
    problems = ConfigValidationService().parameter_problems(
        kind, provider, config.model.name, parameters
    )
    if problems:
        raise ConfigNeedsReviewError(label, config.custom_name, problems)
    return parameters


def _with_thinking_turned_off(provider: str, model_name: str, parameters: dict) -> dict:
    if parameters.get(REASONING_EFFORT_PARAMETER) != NO_REASONING_EFFORT:
        return parameters
    model = CatalogRepository.default().model(ModelKind.LLM, provider, model_name)
    thinking = model.default_thinking if model else None
    if (
        thinking is None
        or thinking.thinking_type_to_turn_off is None
        or not thinking.provider_accepts_thinking
    ):
        return parameters
    # Without reasoning_effort: LiteLLM replaces a `thinking` sent next to one with
    # adaptive thinking.
    return {
        **{name: value for name, value in parameters.items() if name != REASONING_EFFORT_PARAMETER},
        THINKING_PARAMETER: {"type": thinking.thinking_type_to_turn_off},
    }


def _with_prompt_caching(parameters: dict) -> dict:
    if _PROMPT_CACHING_PARAMETER not in parameters:
        return parameters
    others = {
        name: value for name, value in parameters.items() if name != _PROMPT_CACHING_PARAMETER
    }
    if parameters[_PROMPT_CACHING_PARAMETER]:
        # Anthropic's automatic caching with its default 5-minute lifetime; a new dict per
        # payload, so a caller that edits one cannot change another.
        return {**others, _PROMPT_CACHING_PARAMETER: {"type": "ephemeral"}}
    return others
