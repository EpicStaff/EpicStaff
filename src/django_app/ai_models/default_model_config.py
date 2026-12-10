"""The default model roles, and the mixin of an entity that can run on its organization's default.

Kept outside `ai_models.models` and free of model imports: the models of `tables` and `agents`
inherit the mixin, and importing the `ai_models.models` package while `tables.models` loads
would make the two apps' model packages import each other.
"""

from typing import TYPE_CHECKING, ClassVar

from django.db import models

if TYPE_CHECKING:
    from ai_models.models.llm_models import LLMConfig
    from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver


class DefaultModelRole(models.TextChoices):
    """The defaults something runs on, each valued as the `DefaultModels` field that holds it.

    A member is a `str`, so it is used directly as the field name: in `getattr`,
    `values()`, `update_fields` and lookups such as `f"{role}__isnull"`.
    """

    AGENT = "agent_llm_config"
    FLOW_ASSISTANT = "flow_assistant_llm_config"
    CLASSIFICATION_DECISION_TABLE = "cdt_llm_config"
    EMBEDDING = "embedding_config"


class UsesDefaultModelConfig(models.Model):
    """An entity that runs either on its own LLM config or on its organization's default.

    While `use_default_llm_config` is on, the entity's own config field stays empty and a
    run uses the organization's current default of `default_model_role`, read when the run
    is built. Changing the default therefore changes every entity that uses it, without
    saving them again. A missing default resolves to None, exactly like an empty own config.

    Subclasses set:
        default_model_config_field: Name of the entity's own LLM config FK.
        default_model_role: The `DefaultModelRole` of the default it uses.

    and add `default_or_own_constraint(...)` to their `Meta.constraints`.
    """

    default_model_config_field: ClassVar[str]
    default_model_role: ClassVar[DefaultModelRole]

    use_default_llm_config = models.BooleanField(
        default=False,
        help_text=(
            "Use the organization's current default model of this role instead of an own "
            "LLM config. Resolved when a run starts, so changing the default applies "
            "without saving this entity again. Never set together with the own LLM config."
        ),
    )

    class Meta:
        abstract = True

    def resolve_llm_config(
        self, default_model_resolver: "OrgDefaultModelResolver", *, org_id: int | None
    ) -> "LLMConfig | None":
        """Return the LLM config a run of this entity uses.

        The resolver is asked only while `use_default_llm_config` is on, so an entity on
        its own config never makes it read the organization's defaults.

        Args:
            default_model_resolver: The run's resolver of organization defaults.
            org_id: The organization this entity belongs to. The resolver gives no default
                to an entity of another organization than its own.
        """
        if not self.use_default_llm_config:
            return getattr(self, self.default_model_config_field)
        return default_model_resolver.config_for(self.default_model_role, org_id=org_id)

    @staticmethod
    def default_or_own_constraint(config_field: str, name: str) -> models.CheckConstraint:
        """Return the check that the default flag and the own config are never both set."""
        return models.CheckConstraint(
            condition=models.Q(use_default_llm_config=False)
            | models.Q(**{f"{config_field}__isnull": True}),
            name=name,
        )
