from functools import partial

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.db.models.deletion import RestrictedError
from django_filters import rest_framework as filters
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema, extend_schema_view
from rbac.access.action_map import DEFAULT_ACTION_MAP
from rbac.access.gates import HasOrgPermission
from rbac.authorship import authorship_prefetches
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import (
    BuiltInWriteProtectedMixin,
    OrgScopedHybridViewSetMixin,
    OrgScopedViewSetMixin,
    SuperadminWriteMixin,
)
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError as FieldValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet
from tables.exceptions import InUseRestrictedError
from tables.services.checked_save_locks import lock_org_checked_saves
from tables.services.knowledge_services.embedding_change_service import EmbeddingChangeService
from tables.services.machine_file_access.ceiling import _ceiling_for_request
from tables.services.machine_file_access.node_run_input_lock import NodeRunInputLock
from tables.services.secrets.secret_use_checks import (
    check_decision_config_write,
    check_embedding_config_write,
    check_embedding_model_write,
    check_llm_config_write,
    check_llm_model_write,
)
from tables.swagger_schemas.bulk_delete_schemas import (
    DECISION_CONFIG_BULK_DELETE_POST,
    EMBEDDING_CONFIG_BULK_DELETE_POST,
    LLM_CONFIG_BULK_DELETE_POST,
)
from tables.swagger_schemas.embedding_change_schemas import (
    EMBEDDING_CONFIG_UPDATE,
    EMBEDDING_MODEL_UPDATE,
)
from tables.views.mixins import BulkDeleteActionMixin
from tables.views.secret_use import SecretUseCheckedViewSetMixin
from utils.logger import logger

from ai_models.filters import EmbeddingModelFilter, LLMModelFilter, ProviderFilter
from ai_models.models import (
    DecisionConfig,
    EmbeddingConfig,
    EmbeddingModel,
    LLMConfig,
    LLMModel,
    Provider,
)
from ai_models.serializers.model_serializers.decision_config_serializers import (
    DecisionConfigSerializer,
)
from ai_models.serializers.model_serializers.embedding_serializers import (
    EmbeddingConfigSerializer,
    EmbeddingModelSerializer,
)
from ai_models.serializers.model_serializers.llm_serializers import (
    LLMConfigSerializer,
    LLMModelSerializer,
)
from ai_models.serializers.model_serializers.provider_serializers import ProviderSerializer
from ai_models.services.delete_services.decision_config_delete_service import (
    DecisionConfigDeleteService,
)
from ai_models.services.delete_services.embedding_config_delete_service import (
    EmbeddingConfigDeleteService,
)
from ai_models.services.delete_services.llm_config_delete_service import LLMConfigDeleteService
from ai_models.services.model_access import CUSTOM_MODELS_NOT_ALLOWED, ModelAccessService


class BasePredefinedRestrictedViewSet(ModelViewSet):
    """
    Base ViewSet class for predefined models.
    Allows updating non-critical fields of predefined objects.
    Prevents deletion of predefined objects.
    """

    # No permission_classes / rbac_resource_type here on purpose: this is an
    # abstract base. Every concrete subclass (LLMModelReadWriteViewSet,
    # EmbeddingModelReadWriteViewSet) declares its own gate.

    def get_queryset(self):
        if self.action == "destroy":
            return self.queryset.filter(predefined=False)

        return self.queryset

    def perform_create(self, serializer):
        if serializer.validated_data.get("predefined", False):
            e = f"Attempt to create predefined {self.queryset.model.__name__.lower()}"
            logger.error(e)
            raise PermissionDenied(e)
        serializer.save()

    def perform_update(self, serializer):
        instance = self.get_object()
        validated_data = serializer.validated_data

        if instance.predefined:
            # Should not be able to change name
            if "name" in validated_data and validated_data["name"] != instance.name:
                e = f"Cannot change the name of a predefined {self.queryset.model.__name__.lower()}"
                logger.warning(e)
                raise ValidationError({"name": e})

            # Should not be able to remove predefined
            if "predefined" in validated_data and validated_data["predefined"] is False:
                e = "Cannot unset predefined status for this object"
                logger.warning(e)
                raise ValidationError({"predefined": e})

        else:
            if validated_data.get("predefined", False):
                e = f"Attempt to set predefined=True for custom {self.queryset.model.__name__.lower()}"
                logger.error(e)
                raise PermissionDenied(e)

        serializer.save()

    def perform_destroy(self, instance):
        if instance.predefined:
            e = f"Attempt to delete predefined {self.queryset.model.__name__.lower()}"
            logger.error(e)
            raise PermissionDenied(e)
        try:
            instance.delete()
        except RestrictedError as error:
            # Only configs restrict a model row. Configs of another organization can use it
            # too (ones stored before configs were scoped): those are counted, never named.
            own_names = sorted(
                config.custom_name
                for config in error.restricted_objects
                if config.org_id == instance.org_id
            )
            other_count = len(error.restricted_objects) - len(own_names)
            users = [", ".join(own_names)] if own_names else []
            if other_count:
                users.append(
                    f"{other_count} config{'s' if other_count > 1 else ''} of another organization"
                )
            raise InUseRestrictedError(
                f"This model is used by these configs: {' and '.join(users)}. "
                "Choose another model for them before deleting it."
            ) from None


class CustomModelPolicyMixin:
    """Refuse adding a custom model while the organization does not allow custom models.

    Renaming a custom row or moving it to another provider makes it another model, so
    it counts as adding one; any other edit, and deleting, stays allowed. Import creates
    its rows elsewhere and is not refused. Place it before the org mixin, whose
    `perform_create` does not call `super()`.
    """

    provider_field: str

    def perform_create(self, serializer):
        self._refuse_unless_custom_models_allowed(self.get_active_org_id(), "name")
        super().perform_create(serializer)

    def perform_update(self, serializer):
        instance = serializer.instance
        changed = [
            field
            for field in ("name", self.provider_field)
            if field in serializer.validated_data
            and serializer.validated_data[field] != getattr(instance, field)
        ]
        if changed:
            self._refuse_unless_custom_models_allowed(instance.org_id, changed[0])
        super().perform_update(serializer)

    @staticmethod
    def _refuse_unless_custom_models_allowed(org_id: int, field: str) -> None:
        if not ModelAccessService().custom_models_allowed(org_id):
            raise FieldValidationError({field: [CUSTOM_MODELS_NOT_ALLOWED]})


@extend_schema_view(bulk_delete=extend_schema(**LLM_CONFIG_BULK_DELETE_POST))
class LLMConfigReadWriteViewSet(
    SecretUseCheckedViewSetMixin, OrgScopedViewSetMixin, BulkDeleteActionMixin, ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP, "bulk_delete": Permission.DELETE}
    delete_service_class = LLMConfigDeleteService
    secret_use_check = check_llm_config_write
    # The check locks the model rows it reads; see SecretUseCheckedViewSetMixin.
    secret_use_check_locks_rows = True

    class LLMConfigFilter(filters.FilterSet):
        model_provider_id = filters.CharFilter(
            field_name="model__llm_provider__id", lookup_expr="icontains"
        )

        class Meta:
            model = LLMConfig
            fields = [
                "custom_name",
                "model",
                "is_visible",
            ]

    queryset = LLMConfig.objects.select_related(
        "api_key_secret", "model__llm_provider"
    ).prefetch_related("tags", *authorship_prefetches())
    serializer_class = LLMConfigSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = LLMConfigFilter

    @transaction.atomic
    def perform_update(self, serializer):
        """Save the config, unless the save changes how it calls its model and the caller may not.

        Raises:
            MachineFileAccessDeniedError: The save changes a field the run sends and the
                caller lacks a file action of a node that runs on the config.
        """
        # The lock judges the config as this save finds it.
        lock_org_checked_saves(serializer.instance.org_id)
        serializer.instance.refresh_from_db(
            from_queryset=LLMConfig.objects.select_for_update(no_key=True, of=("self",))
        )
        NodeRunInputLock(_ceiling_for_request(self.request)).assert_may_change_llm_config(
            serializer.instance, serializer.validated_data
        )
        super().perform_update(serializer)


class ProviderReadWriteViewSet(SuperadminWriteMixin, ModelViewSet):
    # No rbac_resource_type: Provider is a global catalog (no org column).
    # SuperadminWriteMixin gates writes to a superadmin's session (rows are
    # seeded via the upload_models command; no API key may write them) and
    # provides the permission classes. Reads are intentionally
    # global-readable — the frontend lists providers here
    # (LLMProvidersService.getProviders).
    uses_organization_context = False
    queryset = Provider.objects.all()
    serializer_class = ProviderSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = ProviderFilter


class LLMModelReadWriteViewSet(
    # A model row holds no secret, but LiteLLM routes a config's requests by the model's
    # name (a vendor prefix, or a URL), so renaming a model can move the secrets of its
    # configs: the secret check gates that.
    # Built-in protection runs before the secret check: a built-in model is immutable
    # (403) whatever the caller holds, and the secret check counts the configs of every
    # org that uses it. These mixins hand every perform_* they override on to super(), so
    # the hybrid org mixin after them still runs: it scopes get_queryset and stamps the
    # org on create.
    BuiltInWriteProtectedMixin,
    SecretUseCheckedViewSetMixin,
    CustomModelPolicyMixin,
    OrgScopedHybridViewSetMixin,
    BasePredefinedRestrictedViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP}
    secret_use_check = check_llm_model_write
    # The check locks the model row it reads; see SecretUseCheckedViewSetMixin.
    secret_use_check_locks_rows = True
    global_visibility_q = Q(is_custom=False)
    # force created rows into the org's custom, non-predefined subset (also
    # preserves BasePredefinedRestrictedViewSet's "no creating predefined" rule)
    custom_create_values = {"is_custom": True, "predefined": False}
    provider_field = "llm_provider"
    queryset = LLMModel.objects.select_related("llm_provider").prefetch_related(
        "tags", *authorship_prefetches(last_edit=False)
    )
    serializer_class = LLMModelSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = LLMModelFilter

    @transaction.atomic
    def perform_update(self, serializer):
        """Save the model, unless the save changes where it sends content and the caller may not.

        Raises:
            MachineFileAccessDeniedError: The save renames the model or moves it to another
                provider and the caller lacks a file action of a node that runs on it.
        """
        if serializer.instance.org_id is None:
            # A built-in model: no node of an organization is judged; the built-in write
            # protection refuses the save.
            super().perform_update(serializer)
            return
        # Before any row lock (the secret check below locks this row): every checked save
        # of the organization takes the organization's lock first.
        lock_org_checked_saves(serializer.instance.org_id)
        serializer.instance.refresh_from_db(
            from_queryset=LLMModel.objects.select_for_update(no_key=True, of=("self",))
        )
        NodeRunInputLock(_ceiling_for_request(self.request)).assert_may_change_llm_model(
            serializer.instance, serializer.validated_data
        )
        super().perform_update(serializer)


@extend_schema_view(
    update=extend_schema(**EMBEDDING_MODEL_UPDATE),
    partial_update=extend_schema(**EMBEDDING_MODEL_UPDATE),
)
class EmbeddingModelReadWriteViewSet(
    # As LLMModelReadWriteViewSet: renaming a model can move the secrets of its configs.
    BuiltInWriteProtectedMixin,
    SecretUseCheckedViewSetMixin,
    CustomModelPolicyMixin,
    OrgScopedHybridViewSetMixin,
    BasePredefinedRestrictedViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP}
    secret_use_check = check_embedding_model_write
    # The check locks the model row it reads; see SecretUseCheckedViewSetMixin.
    secret_use_check_locks_rows = True
    global_visibility_q = Q(is_custom=False)
    # force created rows into the org's custom, non-predefined subset (also
    # preserves BasePredefinedRestrictedViewSet's "no creating predefined" rule)
    custom_create_values = {"is_custom": True, "predefined": False}
    provider_field = "embedding_provider"
    queryset = EmbeddingModel.objects.select_related("embedding_provider").prefetch_related(
        "tags", *authorship_prefetches(last_edit=False)
    )
    serializer_class = EmbeddingModelSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = EmbeddingModelFilter

    def perform_update(self, serializer):
        EmbeddingChangeService.save_model_edit(
            serializer.instance,
            partial(super().perform_update, serializer),
            org_id=self.get_active_org_id(),
        )


@extend_schema_view(
    bulk_delete=extend_schema(**EMBEDDING_CONFIG_BULK_DELETE_POST),
    update=extend_schema(**EMBEDDING_CONFIG_UPDATE),
    partial_update=extend_schema(**EMBEDDING_CONFIG_UPDATE),
)
class EmbeddingConfigReadWriteViewSet(
    SecretUseCheckedViewSetMixin, OrgScopedViewSetMixin, BulkDeleteActionMixin, ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP, "bulk_delete": Permission.DELETE}
    delete_service_class = EmbeddingConfigDeleteService
    secret_use_check = check_embedding_config_write
    # The check locks the model rows it reads; see SecretUseCheckedViewSetMixin.
    secret_use_check_locks_rows = True

    class EmbeddingConfigFilter(filters.FilterSet):
        model_provider_id = filters.CharFilter(
            field_name="model__embedding_provider__id", lookup_expr="icontains"
        )

        class Meta:
            model = EmbeddingConfig
            fields = [
                "custom_name",
                "model",
                "is_visible",
            ]

    queryset = EmbeddingConfig.objects.select_related(
        "api_key_secret", "model__embedding_provider"
    ).prefetch_related("tags", *authorship_prefetches())
    serializer_class = EmbeddingConfigSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = EmbeddingConfigFilter

    def perform_update(self, serializer):
        EmbeddingChangeService.save_config_edit(
            serializer.instance,
            partial(super().perform_update, serializer),
            org_id=self.get_active_org_id(),
        )


@extend_schema_view(bulk_delete=extend_schema(**DECISION_CONFIG_BULK_DELETE_POST))
class DecisionConfigReadWriteViewSet(
    SecretUseCheckedViewSetMixin, OrgScopedViewSetMixin, BulkDeleteActionMixin, ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP, "bulk_delete": Permission.DELETE}
    delete_service_class = DecisionConfigDeleteService
    secret_use_check = check_decision_config_write
    queryset = DecisionConfig.objects.select_related(
        "api_key_secret", "llm_config__model__llm_provider"
    ).prefetch_related(*authorship_prefetches())
    serializer_class = DecisionConfigSerializer

    @transaction.atomic
    def perform_update(self, serializer):
        """Save the config, unless the save changes where it sends content and the caller may not.

        Raises:
            MachineFileAccessDeniedError: The save changes a field the run takes and the
                caller lacks a file action of a decision table that runs on the config.
        """
        # The lock judges the config as this save finds it.
        lock_org_checked_saves(serializer.instance.org_id)
        serializer.instance.refresh_from_db(
            from_queryset=DecisionConfig.objects.select_for_update(no_key=True, of=("self",))
        )
        NodeRunInputLock(_ceiling_for_request(self.request)).assert_may_change_decision_config(
            serializer.instance, serializer.validated_data
        )
        super().perform_update(serializer)
