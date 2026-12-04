from django.db import models
from rbac.models.org_scoped import OrgScopedModel


class DefaultModels(OrgScopedModel):
    """Per-organization row that stores the default model configuration of each role.

    The AI Models page shows the agent, Flow Assistant, Classification Decision Table and
    embedding defaults; voice and transcription are kept but not shown.
    """

    class Role(models.TextChoices):
        """The defaults something runs on, each valued as the field that holds it.

        A member is a `str`, so it is used directly as the field name: in `getattr`,
        `values()`, `update_fields` and lookups such as `f"{role}__isnull"`.
        """

        AGENT = "agent_llm_config"
        FLOW_ASSISTANT = "flow_assistant_llm_config"
        CLASSIFICATION_DECISION_TABLE = "cdt_llm_config"
        EMBEDDING = "embedding_config"

    agent_llm_config = models.ForeignKey(
        "LLMConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="default_models_agent_llm",
    )
    flow_assistant_llm_config = models.ForeignKey(
        "LLMConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="default_models_flow_assistant_llm",
    )
    cdt_llm_config = models.ForeignKey(
        "LLMConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="default_models_cdt_llm",
    )
    embedding_config = models.ForeignKey(
        "EmbeddingConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="default_models_embedding",
    )
    voice_llm_config = models.ForeignKey(
        "tables.RealtimeConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="default_models_voice_llm",
    )
    transcription_llm_config = models.ForeignKey(
        "tables.RealtimeTranscriptionConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="default_models_transcription_llm",
    )

    class Meta(OrgScopedModel.Meta):
        db_table = "tables_defaultmodels"
        constraints = [
            models.UniqueConstraint(fields=["org"], name="unique_defaultmodels_per_org"),
        ]

    @classmethod
    def load_for_org(cls, org_id: int) -> "DefaultModels":
        """Return the organization's default models row, creating an empty one on first access.

        Not cached per process: the `DefaultBaseModel` class-keyed cache would
        serve one organization's row to another.
        """
        default_models, _ = cls.objects.get_or_create(org_id=org_id)
        return default_models

    def __str__(self):
        return "Default Models"
