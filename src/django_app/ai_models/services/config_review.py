"""Why a stored LLM or embedding config needs review."""

from ai_models.domain.specs import ModelKind
from ai_models.models import DecisionConfig, EmbeddingConfig, LLMConfig
from ai_models.services.catalog_model_resolver import catalog_names
from ai_models.services.config_validation import ConfigValidationService
from ai_models.services.missing_secrets import MissingSecretLookup
from ai_models.services.model_access import ModelAccessService


def config_review_reasons(
    kind: ModelKind,
    config: EmbeddingConfig | LLMConfig,
    access: ModelAccessService,
    missing_secrets: MissingSecretLookup | None = None,
) -> list[str]:
    """Return why `config` needs review, a model its organization blocks first; empty when it does not.

    Reads the model's provider: select it with the config to avoid two queries. `access`
    caches the organization's policy and `missing_secrets` its secret names, so pass one of
    each for all configs of a response.
    """
    provider, model_name = catalog_names(config.model)
    block_reason = access.block_reason(kind, config.model, config.org_id)
    return [
        *([block_reason] if block_reason else []),
        *ConfigValidationService().review_reasons(
            kind,
            provider,
            model_name,
            config.parameters,
            config.connection,
            custom_model=config.model is not None and config.model.is_custom,
        ),
        *missing_secret_reasons(kind, provider, config, missing_secrets or MissingSecretLookup()),
    ]


def missing_secret_reasons(
    kind: ModelKind,
    provider: str,
    config: DecisionConfig | EmbeddingConfig | LLMConfig,
    missing_secrets: MissingSecretLookup,
) -> list[str]:
    """Return one line per secret `config` names in its connection or headers and its organization lacks.

    An import keeps such a config, and a secret may be deleted later; a run refuses it until
    a secret of that name exists.
    """
    connection = ConfigValidationService().secret_connection_values(
        kind, provider, config.connection
    )
    # A decision model config has no headers.
    headers = getattr(config, "extra_headers", None)
    return [
        f"{label}{name}: {message}"
        for label, values in (("", connection), ("Header ", headers))
        for name, messages in missing_secrets.messages(values, config.org_id).items()
        for message in messages
    ]
