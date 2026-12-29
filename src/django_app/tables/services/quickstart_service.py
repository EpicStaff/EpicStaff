from typing import Protocol

from ai_models.default_model_config import DefaultModelRole
from ai_models.domain.specs import ModelKind
from ai_models.models import (
    DecisionConfig,
    DefaultModels,
    EmbeddingConfig,
    EmbeddingConfigTag,
    EmbeddingModel,
    LLMConfig,
    LLMConfigTag,
    LLMModel,
)
from ai_models.repository import CatalogRepository
from ai_models.services.catalog_model_resolver import CatalogModelResolver
from ai_models.services.config_validation import ConfigValidationService
from ai_models.services.model_access import ModelAccessService
from django.db import transaction
from django.db.models import Model
from loguru import logger
from rbac.authorship import record_last_edits, resolve_author
from src.shared.models import UserAction
from tables.models.secret_models import Secret
from tables.models.user import User
from tables.services.checked_save_locks import lock_org_checked_saves
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.node_run_input_lock import NodeRunInputLock
from tables.services.secrets import secret_service
from user_audit.context import mark_request_handled
from user_audit.recorder import record_user_action
from utils.singleton_meta import SingletonMeta

QUICKSTART_UNEXPECTED_ERROR_MESSAGE = "Quickstart failed. Please try again or contact support."

# Each try is lost only to a rename or delete of the model that commits between two queries.
_MODEL_LOOKUP_TRIES = 3


class QuickstartError(Exception):
    """A quickstart refusal whose message is written for the user and is safe to return."""


class QuickstartUnsupportedProviderError(QuickstartError):
    """Raised when the provider exists but quickstart has no model defaults for it."""


class QuickstartModelNotAllowedError(QuickstartError):
    """Raised when the organization's model policy blocks one of the provider's preset models."""


class QuickstartModelChangedError(QuickstartError):
    """Raised when other requests kept changing the preset model's row while it was looked up."""


class QuickstartBundleExtension(Protocol):
    """Configs another app adds to a quickstart bundle, registered from its `ready()`."""

    config_models: tuple[type[Model], ...]
    """The app's config models a bundle can create; a bundle name taken by one of their
    `custom_name`s in the organization is not reused."""

    def create_configs(
        self, *, provider: str, secret: Secret, config_name: str, org_id: int, author: User | None
    ) -> list[Model]:
        """Create the app's configs for `provider`, sharing the bundle's `secret`.

        Runs inside the quickstart's transaction. Returns the created rows, none for a
        provider the app has no configs for; quickstart records them as created by the user.
        """
        ...


_bundle_extensions: list[QuickstartBundleExtension] = []


def register_quickstart_bundle_extension(extension: QuickstartBundleExtension) -> None:
    """Add `extension`'s configs to every quickstart bundle, called from the app's `ready()`."""
    _bundle_extensions.append(extension)


class QuickstartService(metaclass=SingletonMeta):
    QUICKSTART_TAG = "quickstart:latest"
    # The DefaultModels LLM roles a quickstart config fills.
    QUICKSTART_LLM_DEFAULT_FIELDS = (
        DefaultModelRole.AGENT,
        DefaultModelRole.FLOW_ASSISTANT,
        DefaultModelRole.CLASSIFICATION_DECISION_TABLE,
    )
    QUICKSTART_EMBEDDING_DEFAULT_FIELDS = (DefaultModelRole.EMBEDDING,)

    # `llm_config` and `embedding_config` hold settings that replace the model's catalog
    # defaults in that provider's quickstart config, each only where the catalog allows it
    # for the model. A provider without them keeps the defaults.
    PROVIDER_CONFIGS = {
        "openai": {
            "llm_model": "gpt-6-luna",
            "embedding_model": "text-embedding-3-small",
            # gpt-6-luna is a reasoning model: its reasoning tokens count against
            # max_tokens, so the default 4096 can end a long agent step with
            # finish_reason=length and little visible text. Low effort and a budget
            # below the model's 128000 output limit leave room for the answer.
            "llm_config": {"reasoning_effort": "low", "max_tokens": 100000},
        },
        "gemini": {
            "llm_model": "gemini-3.8-flash",
            "embedding_model": "gemini-embedding-001",
            # The model returns 3072 dimensions by default; the GraphRAG vector store in
            # knowledge_new holds 1536.
            "embedding_config": {"dimensions": 1536},
        },
        "cohere": {
            "llm_model": "command-a-03-2025",
            "embedding_model": "embed-english-v3.0",
        },
        "mistral": {
            "llm_model": "mistral-large-latest",
            "embedding_model": "mistral-embed",
        },
    }

    def __init__(self): ...

    def quickstart(
        self,
        *,
        provider: str,
        org_id: int,
        user: object,
        api_key: str | None = None,
        secret: Secret | None = None,
    ) -> dict:
        """Create matched provider configs sharing one Secret, authored and last edited by `user`.

        Exactly one of `api_key` (cold start — a Secret is created and named after
        the bundle) or `secret` (reuse — nothing is created) is expected; the
        serializer enforces that. A `user` that is not a real user leaves the rows unauthored.

        Records a `created` user action for every row the run created, in the request's
        context; a reused Secret is not one of them. Outside a request nothing is recorded.

        A failure returns `{"success": False, "error": <message>, "unexpected": <bool>,
        "conflict": <bool>}`. A `QuickstartError` carries its own user-facing message
        (`unexpected` is False), and `conflict` is True when trying again may succeed;
        any other exception is logged with its traceback and reported only as
        `QUICKSTART_UNEXPECTED_ERROR_MESSAGE`, so internal details never reach the client.
        """
        try:
            if provider not in self.PROVIDER_CONFIGS:
                supported = ", ".join(self.PROVIDER_CONFIGS.keys())
                raise QuickstartUnsupportedProviderError(
                    f"Unsupported provider: {provider}. Supported providers: {supported}"
                )

            config_name = self._generate_unique_quickstart_config_name(provider, org_id=org_id)
            author = resolve_author(user)
            self._refuse_blocked_models(provider, org_id=org_id, author=author)
            with transaction.atomic():
                # One Secret backs the whole bundle. Resolved before any config
                # exists, so every config can set the FK on its INSERT.
                bundle_secret = secret or secret_service.create(
                    text=api_key,
                    org_id=org_id,
                    name=self._bundle_secret_name(bundle_name=config_name),
                    created_by=author,
                )
                llm_config = self._create_llm_model_config(
                    provider=provider,
                    config_name=config_name,
                    org_id=org_id,
                    secret=bundle_secret,
                    author=author,
                )
                embedding_config = self._create_embedder_config(
                    provider=provider,
                    config_name=config_name,
                    org_id=org_id,
                    secret=bundle_secret,
                    author=author,
                )

                extension_configs = [
                    config
                    for extension in _bundle_extensions
                    for config in extension.create_configs(
                        provider=provider,
                        secret=bundle_secret,
                        config_name=config_name,
                        org_id=org_id,
                        author=author,
                    )
                ]
                decision_configs = []
                decision_model = (
                    self._openai_decision_model(org_id) if provider == "openai" else None
                )
                if decision_model is not None:
                    decision_configs.append(
                        DecisionConfig.objects.create(
                            custom_name=config_name,
                            provider=provider,
                            model_name=decision_model,
                            api_key_secret=bundle_secret,
                            org_id=org_id,
                            created_by=author,
                        )
                    )

                self._apply_quickstart_tag(
                    llm_config=llm_config,
                    embedding_config=embedding_config,
                    org_id=org_id,
                )
                record_last_edits(
                    [llm_config, embedding_config, *extension_configs, *decision_configs], user
                )
                created_secrets = [] if secret else [bundle_secret]
                for created in [
                    *created_secrets,
                    llm_config,
                    embedding_config,
                    *extension_configs,
                    *decision_configs,
                ]:
                    record_user_action(action=UserAction.CREATED, org_id=org_id, target=created)

            logger.success(f"Quickstart configuration: {config_name} created successfully!")
            return {
                "success": True,
                "config_name": config_name,
                "llm_config": llm_config,
                "embedding_config": embedding_config,
            }
        except QuickstartError as error:
            logger.warning("Quickstart refused for provider {}: {}", provider, error)
            return {
                "success": False,
                "error": str(error),
                "unexpected": False,
                "conflict": isinstance(error, QuickstartModelChangedError),
            }
        except Exception:
            logger.exception("Quickstart failed for provider {} in org {}", provider, org_id)
            return {
                "success": False,
                "error": QUICKSTART_UNEXPECTED_ERROR_MESSAGE,
                "unexpected": True,
                "conflict": False,
            }

    def get_supported_providers(self):
        return self.PROVIDER_CONFIGS.keys()

    def get_last_quickstart(self, org_id: int) -> dict | None:
        """
        Returns the active quickstart config for the given organization —
        identified by the predefined 'quickstart' tag on LLMConfig. The tag is
        moved to the newest config on every quickstart run. Scoped to org_id so
        one org never sees another org's quickstart config (or its api key).
        Returns None if no quickstart has been run in this org.
        """
        llm = LLMConfig.objects.filter(
            tags__name=self.QUICKSTART_TAG, tags__predefined=True, org_id=org_id
        ).first()
        if not llm:
            return None
        return {
            "config_name": llm.custom_name,
            "llm_config": llm,
            "embedding_config": EmbeddingConfig.objects.filter(
                tags__name=self.QUICKSTART_TAG, tags__predefined=True, org_id=org_id
            ).first(),
        }

    def _apply_quickstart_tag(
        self,
        llm_config: LLMConfig,
        embedding_config: EmbeddingConfig,
        *,
        org_id: int,
    ) -> None:
        """Moves the predefined 'quickstart' tag to the newly created configs within one org."""
        tag_map = [
            (LLMConfigTag, LLMConfig, llm_config),
            (EmbeddingConfigTag, EmbeddingConfig, embedding_config),
        ]

        for tag_model, config_model, new_config in tag_map:
            tag, _ = tag_model.objects.update_or_create(
                name=self.QUICKSTART_TAG, defaults={"predefined": True}
            )
            previous = config_model.objects.filter(tags=tag, org_id=org_id).exclude(
                pk=new_config.pk if new_config else None
            )
            for old in previous:
                old.tags.remove(tag)
            if new_config:
                new_config.tags.add(tag)

    def apply_to_default_models(
        self,
        config_name: str,
        *,
        org_id: int,
        overwrite: bool,
        ceiling: MachineFileAccessCeiling,
    ) -> DefaultModels:
        """Point the organization's LLM and embedding defaults at the given quickstart config.

        The LLM config goes to every LLM role in `QUICKSTART_LLM_DEFAULT_FIELDS`, the
        embedding config to `DefaultModelRole.EMBEDDING`.

        Creates the organization's row if it has none, then reads it under a row lock held
        until the write commits, so the "fill only empty defaults" check cannot act on a
        value a concurrent update has already replaced. Writes only the fields it changed.
        Records an `updated` user action on the row when this changed it; an apply that
        changed nothing writes nothing and records nothing, not even the request's
        fallback record.

        Args:
            overwrite: Replace defaults that are already set. Without it only empty
                defaults are filled, so a user's own choices survive the automatic first apply.
            ceiling: The caller's delegation ceiling: a new default agent or decision
                table config changes what the nodes that use the default run on.

        Raises:
            MachineFileAccessDeniedError: A default nodes run on changes and the caller
                lacks a file action of a node that uses it.
        """
        llm = LLMConfig.objects.filter(custom_name=config_name, org_id=org_id).first()
        embedding = EmbeddingConfig.objects.filter(custom_name=config_name, org_id=org_id).first()

        # Create first, then lock: SELECT ... FOR UPDATE cannot lock a row that does not exist.
        created_or_existing = DefaultModels.load_for_org(org_id)
        with transaction.atomic():
            # Before the row lock: every checked save of the organization takes it first.
            lock_org_checked_saves(org_id)
            default_models = DefaultModels.objects.select_for_update().get(
                pk=created_or_existing.pk
            )
            changed_fields = []
            for field_names, config in (
                (self.QUICKSTART_LLM_DEFAULT_FIELDS, llm),
                (self.QUICKSTART_EMBEDDING_DEFAULT_FIELDS, embedding),
            ):
                if config is None:
                    continue
                for field_name in field_names:
                    current_id = getattr(default_models, f"{field_name}_id")
                    if current_id == config.id or (current_id is not None and not overwrite):
                        continue
                    setattr(default_models, field_name, config)
                    changed_fields.append(field_name)
            NodeRunInputLock(ceiling).assert_may_change_org_defaults(org_id, changed_fields)
            if changed_fields:
                default_models.save(update_fields=changed_fields)
                record_user_action(action=UserAction.UPDATED, org_id=org_id, target=default_models)
        if not changed_fields:
            mark_request_handled()
        return default_models

    def is_synced(self, last_config: dict, *, org_id: int) -> bool:
        """Return True if every default quickstart fills points at the configs in last_config.

        Only the config types last_config holds are compared; with neither, it is False.
        """
        dm = DefaultModels.load_for_org(org_id)
        checks = []
        for field_names, config in (
            (self.QUICKSTART_LLM_DEFAULT_FIELDS, last_config.get("llm_config")),
            (self.QUICKSTART_EMBEDDING_DEFAULT_FIELDS, last_config.get("embedding_config")),
        ):
            if config is None:
                continue
            checks.extend(
                getattr(dm, f"{field_name}_id") == config.id for field_name in field_names
            )
        return bool(checks) and all(checks)

    def _bundle_secret_name(self, *, bundle_name: str) -> str:
        """Name the bundle's Secret after the bundle it backs, not after one of the
        config types that reference it — a single Secret serves them all."""
        return f"{bundle_name.replace('_', '-')}-api-key"

    def _create_llm_model_config(
        self,
        *,
        provider: str,
        config_name: str,
        org_id: int,
        secret: Secret,
        author: User | None,
    ) -> LLMConfig:
        llm_model = self._model(ModelKind.LLM, provider=provider, org_id=org_id, author=author)
        return LLMConfig.objects.create(
            model=llm_model,
            custom_name=config_name,
            org_id=org_id,
            api_key_secret=secret,
            created_by=author,
            parameters=self._parameters(
                ModelKind.LLM,
                provider=provider,
                model_name=llm_model.name,
                org_id=org_id,
                overrides=self.PROVIDER_CONFIGS[provider].get("llm_config", {}),
            ),
        )

    def _create_embedder_config(
        self,
        *,
        provider: str,
        config_name: str,
        org_id: int,
        secret: Secret,
        author: User | None,
    ) -> EmbeddingConfig:
        embedder_model = self._model(
            ModelKind.EMBEDDING, provider=provider, org_id=org_id, author=author
        )
        return EmbeddingConfig.objects.create(
            model=embedder_model,
            custom_name=config_name,
            org_id=org_id,
            api_key_secret=secret,
            created_by=author,
            parameters=self._parameters(
                ModelKind.EMBEDDING,
                provider=provider,
                model_name=embedder_model.name,
                org_id=org_id,
                overrides=self.PROVIDER_CONFIGS[provider].get("embedding_config", {}),
            ),
        )

    def _refuse_blocked_models(self, provider: str, *, org_id: int, author: User | None) -> None:
        """Refuse the run before it creates anything when the policy blocks a preset model.

        Raises:
            QuickstartModelNotAllowedError: The organization may not use the provider's
                LLM or embedding preset; the message names the model and the reason.
            UnknownCatalogModelError: The provider or model has no row and takes no custom models.
        """
        access = ModelAccessService()
        resolver = CatalogModelResolver()
        for kind, model_key in (
            (ModelKind.LLM, "llm_model"),
            (ModelKind.EMBEDDING, "embedding_model"),
        ):
            model_name = self.PROVIDER_CONFIGS[provider][model_key]
            model = resolver.resolve(kind, provider, model_name, org_id=org_id, author=author)
            reason = access.block_reason(kind, model, org_id)
            if reason is not None:
                raise QuickstartModelNotAllowedError(
                    f"Quickstart model '{model_name}' cannot be used: {reason}"
                )

    def _model(
        self, kind: ModelKind, *, provider: str, org_id: int, author: User | None
    ) -> LLMModel | EmbeddingModel:
        """Return the model row of the provider's quickstart model, resolved like the API does.

        Quickstart's configs have an empty `connection`, so the bundle secret goes to
        wherever the model's name routes, which for the fixed name is the provider's own
        endpoint. An organization's own row is locked until the quickstart commits: a
        concurrent rename locks it too (`check_llm_model_write`), so it either waits and
        then counts the configs made here, or lands first, and the renamed row no longer
        matches and is resolved again. Must run inside the quickstart's transaction.

        Raises:
            QuickstartModelChangedError: The row was renamed or deleted on every try.
            UnknownCatalogModelError: The provider or model has no row and takes no custom models.
        """
        model_key = "llm_model" if kind == ModelKind.LLM else "embedding_model"
        provider_field = "llm_provider" if kind == ModelKind.LLM else "embedding_provider"
        model_name = self.PROVIDER_CONFIGS[provider][model_key]
        resolver = CatalogModelResolver()
        for _attempt in range(_MODEL_LOOKUP_TRIES):
            model = resolver.resolve(kind, provider, model_name, org_id=org_id, author=author)
            # A built-in row is immutable, so it stays unlocked. An unsaved row comes back
            # from `save_if_new` either created by this transaction or locked and still matching.
            if model.pk is None or model.org_id is None:
                try:
                    return resolver.save_if_new(model)
                except type(model).DoesNotExist:
                    continue
            locked = (
                type(model)
                .objects.select_for_update(no_key=True, of=("self",))
                .filter(pk=model.pk)
                .first()
            )
            resolved_key = (model.name, getattr(model, f"{provider_field}_id"))
            if (
                locked is not None
                and (locked.name, getattr(locked, f"{provider_field}_id")) == resolved_key
            ):
                return locked
        raise QuickstartModelChangedError(
            f"The model '{model_name}' was changed while quickstart was running. Try again."
        )

    def _parameters(
        self, kind: ModelKind, *, provider: str, model_name: str, org_id: int, overrides: dict
    ) -> dict:
        """Return the model's catalog defaults with the overrides the catalog allows for it.

        Raises:
            ConfigValidationError: The result does not pass the catalog's write rules.
        """
        service = ConfigValidationService()
        parameters = {
            **service.defaults(kind, provider, model_name),
            **service.allowed_parameters(kind, provider, model_name, overrides),
        }
        # No actor: the connection is empty, so there is no secret marker to look up.
        service.validate(kind, provider, model_name, parameters, {}, org_id, actor=None)
        return parameters

    @staticmethod
    def _openai_decision_model(org_id: int) -> str | None:
        """Return the catalog's first recommended OpenAI decision model.

        None when there is none or the organization's policy blocks it: the bundle then
        has no decision model config.
        """
        # Recommended models come first.
        model = next(iter(CatalogRepository.default().models(ModelKind.DECISION, "openai")), None)
        if model is None or not model.recommended:
            return None
        block_reason = ModelAccessService().name_block_reason(
            ModelKind.DECISION, model.provider, model.name, org_id, is_custom=False
        )
        return model.name if block_reason is None else None

    def _generate_unique_quickstart_config_name(self, provider: str, *, org_id: int) -> str:
        """
        Generate unique quickstart configuration name

        Logic:
        - Base name: quickstart_{provider}
        - If no configs exist: return quickstart_{provider}
        - If configs exist: return quickstart_{provider}_{next_number}

        Numbering is per org, like the configs' unique-name constraints, so another
        org's configs never shift this org's numbers.
        """
        base_name = f"quickstart_{provider}"

        existing_names = self._get_taken_config_names(base_name, org_id=org_id)

        if not existing_names:
            return base_name

        max_number = 0
        for name in existing_names:
            if name == base_name:
                max_number = max(max_number, 0)
            elif name.startswith(f"{base_name}_"):
                suffix = name[len(f"{base_name}_") :]
                # A huge number would push the bundle Secret name past its max_length.
                if len(suffix) > 9:
                    continue
                try:
                    number = int(suffix)
                    max_number = max(max_number, number)
                except ValueError:
                    # Skip non-numeric suffixes
                    continue

        # The max skips long suffixes, so max + 1 can be one of those names.
        number = max_number + 1
        while f"{base_name}_{number}" in existing_names:
            number += 1
        return f"{base_name}_{number}"

    def _get_taken_config_names(self, base_name: str, *, org_id: int) -> set[str]:
        """Return the org's names starting with base_name that a new bundle can't reuse.

        Besides config names, this includes the bundle names of the org's active
        quickstart Secrets: deleting a bundle's configs keeps its Secret, and
        creating a Secret with the same name again would break its unique constraint.
        """
        existing_names = set()

        config_models = [
            LLMConfig,
            EmbeddingConfig,
            DecisionConfig,
            *(model for extension in _bundle_extensions for model in extension.config_models),
        ]

        for model in config_models:
            names = model.objects.filter(
                org_id=org_id, custom_name__startswith=base_name
            ).values_list("custom_name", flat=True)
            existing_names.update(names)

        secret_suffix = self._bundle_secret_name(bundle_name="")
        secret_names = Secret.objects.filter(
            org_id=org_id,
            name__startswith=base_name.replace("_", "-"),
            name__endswith=secret_suffix,
        ).values_list("name", flat=True)
        existing_names.update(
            name.removesuffix(secret_suffix).replace("-", "_") for name in secret_names
        )

        return existing_names
