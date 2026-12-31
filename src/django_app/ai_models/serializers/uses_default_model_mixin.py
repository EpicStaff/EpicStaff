from rest_framework import serializers

from ai_models.models import DefaultModels

USE_DEFAULT_LLM_CONFIG_FIELD = "use_default_llm_config"

NO_ORGANIZATION_DEFAULT_MESSAGE = (
    "Your organization has no default model for this. Set one in Settings → AI Models, "
    "or choose a model."
)
NO_ORGANIZATION_DEFAULT_CODE = "organization_default_model_missing"
DEFAULT_AND_OWN_CONFIG_MESSAGE = "Use either the organization default or a model, not both."
DEFAULT_AND_OWN_CONFIG_CODE = "default_and_own_llm_config_both_set"


class UsesDefaultModelConfigSerializerMixin:
    """Validate the choice between an entity's own LLM config and its organization default.

    For a `ModelSerializer` of a `UsesDefaultModelConfig` model whose fields include
    `use_default_llm_config` and the model's own config field. Call
    `validate_default_model_choice(attrs)` from `validate()`, before any rule that reads
    the primary config, and implement `default_model_org_id`.

    Rules, judged on what the request sends:

    - The flag true together with a non-null own config: 400 on both fields.
    - A non-null own config: the flag is turned off.
    - The flag true: the own config is cleared. Turning the flag on (a new entity, or one
      whose flag is off) needs a default of the model's role in the entity's organization,
      else 400 on the flag. Resending true on an entity whose flag is already on always
      saves, even when the default was removed since, so unrelated edits are not blocked.
      A default in the recycle bin does not count as one.
    - Create with neither key in the request: the flag is turned on when the organization
      has a default of the role, otherwise the entity is created without a model.
    - Anything else (the flag false, the own config null, or neither on update) is stored
      as sent.
    """

    def default_model_org_id(self, attrs: dict) -> int | None:
        """Return the id of the organization the entity belongs to after this write.

        Must be the entity's own organization: its default is the one a run uses.
        """
        raise NotImplementedError

    def validate_default_model_choice(self, attrs: dict) -> dict:
        """Apply the rules in the class docstring to `attrs` and return them."""
        model = self.Meta.model
        config_field = model.default_model_config_field
        sent_flag = attrs.get(USE_DEFAULT_LLM_CONFIG_FIELD)
        sent_config = attrs.get(config_field)

        if sent_flag and sent_config is not None:
            raise serializers.ValidationError(
                {
                    USE_DEFAULT_LLM_CONFIG_FIELD: [DEFAULT_AND_OWN_CONFIG_MESSAGE],
                    config_field: [DEFAULT_AND_OWN_CONFIG_MESSAGE],
                },
                code=DEFAULT_AND_OWN_CONFIG_CODE,
            )
        if sent_config is not None:
            attrs[USE_DEFAULT_LLM_CONFIG_FIELD] = False
            return attrs
        if sent_flag:
            attrs[config_field] = None
            already_on = self.instance is not None and getattr(
                self.instance, USE_DEFAULT_LLM_CONFIG_FIELD
            )
            if not already_on and not self._organization_has_default(attrs):
                raise serializers.ValidationError(
                    {USE_DEFAULT_LLM_CONFIG_FIELD: [NO_ORGANIZATION_DEFAULT_MESSAGE]},
                    code=NO_ORGANIZATION_DEFAULT_CODE,
                )
            return attrs
        chose_nothing = (
            USE_DEFAULT_LLM_CONFIG_FIELD not in self.initial_data
            and config_field not in self.initial_data
        )
        if self.instance is None and chose_nothing and self._organization_has_default(attrs):
            attrs[USE_DEFAULT_LLM_CONFIG_FIELD] = True
        return attrs

    def _organization_has_default(self, attrs: dict) -> bool:
        org_id = self.default_model_org_id(attrs)
        if org_id is None:
            return False
        role = self.Meta.model.default_model_role
        return DefaultModels.objects.filter(org_id=org_id, **{f"{role}__active": True}).exists()
