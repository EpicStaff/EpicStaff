from django.db import models
from rbac.models.last_edit import LastEditTrackedModel
from rbac.models.org_scoped import OrgScopedModel
from src.shared.system_one.base import LLM_PROVIDER


class SystemOneConfig(OrgScopedModel, LastEditTrackedModel, models.Model):
    """An organization's setup for one System One provider, used by CDT prompt entries of kind system_one.

    `provider` is a catalog provider of decision models, or "llm" when the linked LLM
    config answers the questions. The database forbids only the other option's fields;
    which fields a provider needs is checked when saving (SystemOneConfigSerializer; a
    missing key is accepted) and before a run (SystemOneReviewService; a required key
    too), so deleting a linked secret or LLM config clears the link instead of failing.
    """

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
        related_name="system_one_configs",
    )
    llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="system_one_configs",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta(OrgScopedModel.Meta):
        db_table = "tables_systemoneconfig"
        constraints = [
            models.UniqueConstraint(
                fields=["org", "custom_name"],
                name="unique_systemoneconfig_name_per_org",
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
                name="systemoneconfig_provider_fields",
            ),
        ]

    def __str__(self):
        return self.custom_name
