from typing import ClassVar

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from rbac.models.last_edit import LastEditTrackedModel
from rbac.models.org_scoped import OrgScopedModel
from tables.models.base_models import SoftDeleteMixin, soft_delete_consistency_constraint
from tables.validators.finite_number_validator import validate_finite_number

from ai_models.models.provider import Provider
from ai_models.models.tag_models import LLMConfigTag, LLMModelTag

LLM_CONFIG_TIMEOUT_MIN_SECONDS = 1
LLM_CONFIG_TIMEOUT_MAX_SECONDS = 600


class LLMModel(OrgScopedModel, models.Model):
    name = models.TextField()
    predefined = models.BooleanField(default=False)
    description = models.TextField(null=True, blank=True)
    llm_provider = models.ForeignKey(Provider, on_delete=models.SET_NULL, null=True)
    is_visible = models.BooleanField(default=True)
    is_custom = models.BooleanField(default=False)
    tags = models.ManyToManyField(LLMModelTag, blank=True, related_name="llm_models")

    class Meta(OrgScopedModel.Meta):
        db_table = "tables_llmmodel"
        constraints = [
            models.UniqueConstraint(
                fields=["org", "name", "llm_provider"],
                name="unique_llmmodel_name_provider_per_org",
            ),
            models.UniqueConstraint(
                fields=["name", "llm_provider"],
                condition=models.Q(org__isnull=True),
                name="unique_llmmodel_name_provider_builtin",
            ),
        ]

    def __str__(self):
        return self.name


class LLMConfig(OrgScopedModel, LastEditTrackedModel, SoftDeleteMixin):
    # Rows that use the config keep their link while it's in the recycle bin.
    soft_delete_keeps_references: ClassVar[bool] = True

    custom_name = models.TextField()
    # RESTRICT, not PROTECT: a model row in use is never deleted on its own, but deleting the
    # organization still removes its custom models together with the configs that use them.
    model = models.ForeignKey(LLMModel, on_delete=models.RESTRICT, null=True)
    # The model's settings (temperature, max_tokens…) and the provider's connection fields
    # (endpoint, region…); the model catalog says which keys each may hold.
    parameters = models.JSONField(default=dict, db_default={}, blank=True)
    connection = models.JSONField(default=dict, db_default={}, blank=True)
    context_window = models.IntegerField(
        default=16000,
        validators=[MinValueValidator(1000)],
    )
    api_key_secret = models.ForeignKey(
        "tables.Secret",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="llm_configs",
    )
    extra_headers = models.JSONField(default=dict, blank=True)
    timeout = models.FloatField(
        default=120.0,
        null=True,
        blank=True,
        validators=[
            validate_finite_number,
            MinValueValidator(LLM_CONFIG_TIMEOUT_MIN_SECONDS),
            MaxValueValidator(LLM_CONFIG_TIMEOUT_MAX_SECONDS),
        ],
    )
    input_cost_per_token = models.FloatField(
        null=True,
        blank=True,
        validators=[validate_finite_number, MinValueValidator(0.0)],
        help_text=(
            "USD per prompt token. Null uses litellm's price map. Set together with output_cost_per_token. "
            "Cached prompt tokens are charged at this price unless the cache read/write prices are set."
        ),
    )
    output_cost_per_token = models.FloatField(
        null=True,
        blank=True,
        validators=[validate_finite_number, MinValueValidator(0.0)],
        help_text="USD per completion token. Null uses litellm's price map. Set together with input_cost_per_token.",
    )
    cache_read_cost_per_token = models.FloatField(
        null=True,
        blank=True,
        validators=[validate_finite_number, MinValueValidator(0.0)],
        help_text="USD per cache-read prompt token. Null charges the input price. Needs both base prices.",
    )
    cache_write_cost_per_token = models.FloatField(
        null=True,
        blank=True,
        validators=[validate_finite_number, MinValueValidator(0.0)],
        help_text="USD per cache-write prompt token. Null charges the input price. Needs both base prices.",
    )
    is_visible = models.BooleanField(default=True)
    tags = models.ManyToManyField(LLMConfigTag, blank=True, related_name="llm_configs")
    # Nullable because configs created before this column existed have no known
    # creation time; they stay NULL rather than getting a guessed one.
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    class Meta(OrgScopedModel.Meta):
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        db_table = "tables_llmconfig"
        constraints = [
            soft_delete_consistency_constraint(),
            # A binned name is free again.
            models.UniqueConstraint(
                fields=["org", "custom_name"],
                condition=models.Q(active=True),
                name="unique_llmconfig_name_per_org",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(input_cost_per_token__isnull=True, output_cost_per_token__isnull=True)
                    | models.Q(
                        input_cost_per_token__isnull=False, output_cost_per_token__isnull=False
                    )
                ),
                name="llmconfig_token_prices_set_together",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        cache_read_cost_per_token__isnull=True,
                        cache_write_cost_per_token__isnull=True,
                    )
                    | models.Q(
                        input_cost_per_token__isnull=False, output_cost_per_token__isnull=False
                    )
                ),
                name="llmconfig_cache_prices_need_token_prices",
            ),
        ]
