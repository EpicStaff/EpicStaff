"""What makes a stored decision model config need review, and which of it stops a run."""

from src.shared.decision_models.base import LLM_PROVIDER
from tables.exceptions import (
    ConfigInRecycleBinError,
    ConfigNeedsReviewError,
    ModelNotAllowedError,
)

from ai_models.domain.specs import ModelKind, ProviderSpec
from ai_models.models import DecisionConfig
from ai_models.repository import CatalogRepository
from ai_models.services.config_review import config_review_reasons, missing_secret_reasons
from ai_models.services.config_validation import BASE_URL_FIELD, ConfigValidationService
from ai_models.services.missing_secrets import MissingSecretLookup
from ai_models.services.model_access import ModelAccessService

LLM_OPTION_NOT_ALLOWED = (
    "LLM configurations are not allowed for decision models in this organization."
)


class DecisionConfigReviewService:
    """Judge decision model configs against the model catalog and their organization's limit.

    One instance per request or per serializer: it caches each organization's limit and
    secret names, so a list of configs reads them once. Reads `api_key_secret` and
    `llm_config.model.llm_provider`: select them with the config to avoid a query per config.
    """

    def __init__(self) -> None:
        self._repository = CatalogRepository.default()
        self._access = ModelAccessService()
        self._validation = ConfigValidationService()
        self._missing_secrets = MissingSecretLookup()

    def provider(self, name: str) -> ProviderSpec | None:
        """Return the catalog provider `name`, or None when it answers no decision model questions."""
        provider = self._repository.provider(name)
        return provider if provider and ModelKind.DECISION in provider.kinds else None

    def catalog_names(self, provider: str, model_name: str | None) -> tuple[str, str | None]:
        """Return both names as the catalog writes them; one it does not know comes back as given."""
        provider_spec = self._repository.provider(provider)
        model = (
            self._repository.model(ModelKind.DECISION, provider, model_name) if model_name else None
        )
        return (
            provider_spec.name if provider_spec else provider,
            model.name if model else model_name,
        )

    def block_reason(self, config: DecisionConfig) -> str | None:
        """Return why the organization's limit forbids `config`, or None when it does not."""
        if config.provider == LLM_PROVIDER:
            allowed = self._access.decision_llm_allowed(config.org_id)
            return None if allowed else LLM_OPTION_NOT_ALLOWED
        if not config.provider or not config.model_name:
            return None
        return self._access.name_block_reason(
            ModelKind.DECISION,
            config.provider,
            config.model_name,
            config.org_id,
            is_custom=False,
        )

    def review_reasons(self, config: DecisionConfig) -> list[str]:
        """Return every reason `config` needs review, a blocked model first; empty when it is fine."""
        block_reason = self.block_reason(config)
        return [
            *([block_reason] if block_reason else []),
            *(reason for reason, _stops_run in self._problems(config)),
        ]

    def run_problems(self, config: DecisionConfig) -> list[str]:
        """Return what `config` lacks to run, without the organization's limit (`block_reason`).

        An outdated model is left out, since its provider may still serve it. So are the
        problems of a linked LLM config: converting that config for the run refuses them.
        """
        return [reason for reason, stops_run in self._problems(config) if stops_run]

    def assert_can_run(self, config: DecisionConfig) -> None:
        """Refuse a run with a config that is binned, blocked or lacks something it needs.

        Raises:
            ConfigInRecycleBinError: The config is in the recycle bin.
            ModelNotAllowedError: The organization's limit forbids the model or the LLM option.
            ConfigNeedsReviewError: `run_problems` names something.
        """
        if not config.active:
            raise ConfigInRecycleBinError("Decision model", config.custom_name)
        block_reason = self.block_reason(config)
        if block_reason is not None:
            raise ModelNotAllowedError(
                "Decision model", config.custom_name, self._model_label(config), block_reason
            )
        problems = self.run_problems(config)
        if problems:
            raise ConfigNeedsReviewError(
                "Decision model", config.custom_name, problems, summary="cannot run"
            )

    def _problems(self, config: DecisionConfig) -> list[tuple[str, bool]]:
        """Return each problem but a blocked model, in display order, and whether it stops a run."""
        if not config.provider:
            return [("No provider is selected.", True)]
        if config.provider == LLM_PROVIDER:
            return self._llm_option_problems(config)
        provider = self.provider(config.provider)
        if provider is None:
            return [("Provider left the catalog.", True)]
        return [
            *self._model_problems(config),
            *self._key_problems(config, provider),
            *(
                (problem, problem.startswith(f"{BASE_URL_FIELD}:"))
                for problem in self._validation.connection_problems(
                    ModelKind.DECISION, config.provider, config.connection
                )
            ),
            *(
                (reason, True)
                for reason in missing_secret_reasons(
                    ModelKind.DECISION, config.provider, config, self._missing_secrets
                )
            ),
        ]

    def _llm_option_problems(self, config: DecisionConfig) -> list[tuple[str, bool]]:
        llm_config = config.llm_config
        if llm_config is None:
            return [("No LLM configuration is linked.", True)]
        reasons = config_review_reasons(
            ModelKind.LLM, llm_config, self._access, self._missing_secrets
        )
        if not llm_config.active:
            reasons.insert(0, "It is in the recycle bin.")
        return [
            (f'Linked LLM configuration "{llm_config.custom_name}": {reason}', False)
            for reason in reasons
        ]

    def _model_problems(self, config: DecisionConfig) -> list[tuple[str, bool]]:
        if not config.model_name:
            return [("No model is selected.", True)]
        reason = self._validation.model_reason(
            ModelKind.DECISION, config.provider, config.model_name
        )
        return [(reason, False)] if reason else []

    @staticmethod
    def _key_problems(config: DecisionConfig, provider: ProviderSpec) -> list[tuple[str, bool]]:
        secret = config.api_key_secret
        if secret is None:
            required = ModelKind.DECISION in provider.main_secret_required_for
            return [("No provider key is selected.", True)] if required else []
        return [] if secret.active else [("The provider key is in the recycle bin.", True)]

    def _model_label(self, config: DecisionConfig) -> str:
        if config.provider != LLM_PROVIDER:
            return self.catalog_names(config.provider, config.model_name)[1]
        model = config.llm_config.model if config.llm_config else None
        return model.name if model else "LLM"
