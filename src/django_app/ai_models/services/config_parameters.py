"""A stored config's `parameters` as a run sends them, refused when the model does not accept them.

Every payload that carries a config's settings to another service takes them from here.
A catalog update can lower a model's limit, drop a choice or drop a setting a config
stored; the run is then refused rather than sent something other than what the user set.
A model the organization's model policy does not allow refuses the run too. Otherwise
only settings block: a deprecated model or a connection problem shows "needs review" and
still runs.
"""

from typing import Any

from tables.exceptions import ConfigNeedsReviewError, ModelNotAllowedError

from ai_models.domain.specs import ModelKind
from ai_models.models import EmbeddingConfig, LLMConfig
from ai_models.services.config_validation import ConfigValidationService, parameters_to_send
from ai_models.services.model_access import ModelAccessService


def embedding_config_parameters(config: EmbeddingConfig) -> dict[str, Any]:
    """Return the embedding config's set settings; empty without a model or provider.

    Reads `config.model.embedding_provider`: select it with the config to avoid two queries.

    Raises:
        ModelNotAllowedError: The organization's model policy does not allow the model.
        ConfigNeedsReviewError: A set setting is one the model does not accept.
    """
    _refuse_if_not_allowed(ModelKind.EMBEDDING, "Embedding", config)
    provider = config.model.embedding_provider if config.model else None
    if provider is None:
        return {}
    return _run_parameters(ModelKind.EMBEDDING, "Embedding", provider.name, config)


def llm_config_parameters(config: LLMConfig) -> dict[str, Any]:
    """Return the LLM config's set settings; empty without a model or provider.

    Reads `config.model.llm_provider`: select it with the config to avoid two queries.

    Raises:
        ModelNotAllowedError: The organization's model policy does not allow the model.
        ConfigNeedsReviewError: A set setting is one the model does not accept.
    """
    _refuse_if_not_allowed(ModelKind.LLM, "LLM", config)
    provider = config.model.llm_provider if config.model else None
    if provider is None:
        return {}
    return _run_parameters(ModelKind.LLM, "LLM", provider.name, config)


def _refuse_if_not_allowed(
    kind: ModelKind, label: str, config: EmbeddingConfig | LLMConfig
) -> None:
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
