from typing import ClassVar

from django.db import models
from rbac.models.last_edit import LastEditTrackedModel
from rbac.models.org_scoped import OrgScopedModel
from src.shared.decision_models.base import LLM_PROVIDER
from tables.models.base_models import SoftDeleteMixin, soft_delete_consistency_constraint


class DecisionConfig(OrgScopedModel, LastEditTrackedModel, SoftDeleteMixin):
    """An organization's setup for one decision model provider, used by CDT prompt entries of kind decision.

    `provider` is a catalog provider of decision models, or "llm" when the linked LLM
    config answers the questions. The database forbids only the other option's fields;
    which fields a provider needs is checked when saving (DecisionConfigSerializer; a
    missing key is accepted) and before a run (DecisionConfigReviewService; a required key
    too), so permanently deleting a linked secret or LLM config clears the link instead of
    failing.
    """

    # Rows that use the config keep their link while it's in the recycle bin.
    soft_delete_keeps_references: ClassVar[bool] = True

    custom_name = models.TextField()
    # Empty when an import named a provider the catalog does not know.
    provider = models.CharField(max_length=32, blank=True)
    model_name = models.CharField(max_length=255, null=True, blank=True)
    # The provider's connection fields (the base URL…); the model catalog says which ones.
    connection = models.JSONField(default=dict, db_default={}, blank=True)
    api_key_secret = models.ForeignKey(
        "tables.Secret",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="decision_configs",
    )
    llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="decision_configs",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta(OrgScopedModel.Meta):
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        db_table = "tables_decisionconfig"
        constraints = [
            soft_delete_consistency_constraint(),
            # A binned name is free again.
            models.UniqueConstraint(
                fields=["org", "custom_name"],
                condition=models.Q(active=True),
                name="unique_decisionconfig_name_per_org",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(~models.Q(provider=LLM_PROVIDER), llm_config__isnull=True)
                    | models.Q(
                        provider=LLM_PROVIDER,
                        model_name__isnull=True,
                        api_key_secret__isnull=True,
                        connection={},
                    )
                ),
                name="decisionconfig_provider_fields",
            ),
        ]

    def __str__(self):
        return self.custom_name
