"""Why a stored LLM or embedding config needs review."""

from ai_models.domain.specs import ModelKind
from ai_models.models import EmbeddingConfig, LLMConfig
from ai_models.services.catalog_model_resolver import catalog_names
from ai_models.services.config_validation import ConfigValidationService
from ai_models.services.model_access import ModelAccessService


def config_review_reasons(
    kind: ModelKind, config: EmbeddingConfig | LLMConfig, access: ModelAccessService
) -> list[str]:
    """Return why `config` needs review, a model its organization blocks first; empty when it does not.

    Reads the model's provider: select it with the config to avoid two queries. `access`
    caches the organization's policy, so pass one for all configs of a response.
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
    ]
