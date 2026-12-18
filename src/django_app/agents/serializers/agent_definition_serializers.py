from __future__ import annotations

from ai_models.models import LLMConfig
from ai_models.serializers.uses_default_model_mixin import UsesDefaultModelConfigSerializerMixin
from django.db import IntegrityError, transaction
from rbac.authorship import AuthorStampingSerializerMixin, LastEditFieldsSerializerMixin
from rbac.scoping.entity_permission_fields import _OwnerFollowingRelatedField
from rbac.scoping.fields import (
    OrgScopedPrimaryKeyRelatedField,
    OrgScopedUniqueValidator,
    resolve_active_org_id,
)
from rbac.serializers.entity_permission_fields import EntityActionsAllowedSerializerMixin
from rest_framework import serializers
from tables.models.label_models import Label
from tables.services.checked_save_locks import lock_org_checked_saves
from tables.services.machine_file_access.ceiling import _ceiling_for_request
from tables.services.machine_file_access.default_surfaces import (
    _assert_agent_default_surfaces_may_be_set,
)

from agents.models.agent_models import (
    AgentDefaultSurface,
    AgentDefinition,
    SurfacePlace,
)
from agents.models.surface_models import Surface
from agents.services.surface_service import AgentDefinitionSurfaceService
from agents.validators.surface_validator import SurfaceValidator


class _StrictCharField(serializers.CharField):
    """A CharField that rejects numbers instead of turning them into strings."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


class AgentDefinitionCopyRequestSerializer(serializers.Serializer):
    name = _StrictCharField(
        required=False,
        allow_null=True,
        max_length=AgentDefinition._meta.get_field("name").max_length,
        help_text=(
            "Name for the copy, trimmed. Omitted or null: the source's name. A taken "
            'name gets the next free " #N" suffix.'
        ),
    )


class AgentDefaultSurfaceReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = AgentDefaultSurface
        fields = ["surface", "place"]


class AgentDefaultSurfaceWriteSerializer(serializers.Serializer):
    # A surface follows its owner agent: one of an agent the caller cannot view is refused
    # like a missing one.
    surface = _OwnerFollowingRelatedField(
        queryset=Surface.objects.all(), owner_kind="agent", owner_path="owner_agent"
    )
    place = serializers.ChoiceField(choices=SurfacePlace.choices)


class InstructionSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255, trim_whitespace=True)
    content = serializers.CharField(allow_blank=True, trim_whitespace=False)

    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown_keys = set(data) - set(self.fields)
            if unknown_keys:
                raise serializers.ValidationError(
                    dict.fromkeys(sorted(unknown_keys), "Unknown field.")
                )
        return super().to_internal_value(data)


class InstructionListField(serializers.ListField):
    """Ordered list of named instructions; names must be unique case-insensitively."""

    child = InstructionSerializer()

    def to_internal_value(self, data):
        instruction_list = super().to_internal_value(data)
        seen_names = set()
        for instruction in instruction_list:
            normalized_name = instruction["name"].casefold()
            if normalized_name in seen_names:
                raise serializers.ValidationError(
                    "An instruction with that name already exists. Please enter a unique name."
                )
            seen_names.add(normalized_name)
        return [dict(instruction) for instruction in instruction_list]


class AgentDefinitionReadSerializer(
    EntityActionsAllowedSerializerMixin, LastEditFieldsSerializerMixin, serializers.ModelSerializer
):
    default_surfaces = serializers.SerializerMethodField()
    instructions = serializers.CharField(read_only=True)
    agent_definition_realtime_config_id = serializers.SerializerMethodField()
    has_realtime_definition = serializers.SerializerMethodField()

    def get_default_surfaces(self, obj):
        return AgentDefinitionSurfaceService.get_default_surfaces(obj)

    def _get_realtime_agent(self, obj):
        try:
            return obj.realtime_agent
        except AgentDefinition.realtime_agent.RelatedObjectDoesNotExist:
            return None

    def get_agent_definition_realtime_config_id(self, obj):
        realtime_agent = self._get_realtime_agent(obj)
        if realtime_agent is None:
            return None

        # `realtime_agent` is a `RealtimeAgentDefinition`; it may have at most
        # one of openai_config/elevenlabs_config/gemini_config set (its
        # `clean()` enforces that) — return whichever one is active. This
        # used to be the old `realtime_config_id` FK id; the exposed field
        # name (`agent_definition_realtime_config_id`) is unchanged, only the
        # underlying provider-config model it points at has changed.
        return realtime_agent.active_provider_config_id

    def get_has_realtime_definition(self, obj):
        return self._get_realtime_agent(obj) is not None

    class Meta:
        model = AgentDefinition
        fields = [
            "id",
            "org",
            "created_by",
            "created_at",
            "name",
            "description",
            "instruction_list",
            "instructions",
            "llm_config",
            "use_default_llm_config",
            "fallback_llm_config",
            "max_iter",
            "max_rpm",
            "max_execution_time",
            "max_retry_limit",
            "default_temperature",
            "max_tool_calls",
            "tool_timeout",
            "max_consecutive_failures",
            "schema_max_retries",
            "metadata",
            "group",
            "default_surfaces",
            "agent_definition_realtime_config_id",
            "has_realtime_definition",
        ]
        read_only_fields = fields


DUPLICATE_NAME_MESSAGE = "An agent with this name already exists in the organization."


class AgentDefinitionWriteSerializer(
    UsesDefaultModelConfigSerializerMixin,
    AuthorStampingSerializerMixin,
    serializers.ModelSerializer,
):
    """Create and update an agent definition.

    The model is either the agent's own `llm_config` or, with `use_default_llm_config`,
    the organization's current default agent model, resolved when a run starts. A create
    that sends neither field uses the default when the organization has one. Sending a
    non-null `llm_config` turns the default off; sending `use_default_llm_config: true`
    clears `llm_config`; sending both is a 400. See `UsesDefaultModelConfigSerializerMixin`.
    """

    last_edit_state_serializer_class = AgentDefinitionReadSerializer

    llm_config = OrgScopedPrimaryKeyRelatedField(
        queryset=LLMConfig.objects.all(),
        required=False,
        allow_null=True,
    )
    fallback_llm_config = OrgScopedPrimaryKeyRelatedField(
        queryset=LLMConfig.objects.all(),
        required=False,
        allow_null=True,
    )
    group = OrgScopedPrimaryKeyRelatedField(
        queryset=Label.objects.filter(scope=Label.Scope.AGENT),
        required=False,
        allow_null=True,
    )
    default_surfaces = AgentDefaultSurfaceWriteSerializer(many=True, required=False)
    instruction_list = InstructionListField(required=False)
    name = serializers.CharField(
        max_length=255,
        validators=[
            OrgScopedUniqueValidator(
                queryset=AgentDefinition.objects.all(),
                message=DUPLICATE_NAME_MESSAGE,
            )
        ],
    )

    class Meta:
        model = AgentDefinition
        fields = [
            "name",
            "description",
            "instruction_list",
            "llm_config",
            "use_default_llm_config",
            "fallback_llm_config",
            "max_iter",
            "max_rpm",
            "max_execution_time",
            "max_retry_limit",
            "default_temperature",
            "max_tool_calls",
            "tool_timeout",
            "max_consecutive_failures",
            "schema_max_retries",
            "metadata",
            "group",
            "default_surfaces",
        ]

    def default_model_org_id(self, attrs: dict) -> int | None:
        if self.instance is not None:
            return self.instance.org_id
        # A new agent is created in the active organization (OrgScopedViewSetMixin).
        return resolve_active_org_id(self.context["request"])

    def validate(self, attrs):
        # Released clients still send the old single `instructions` text; refuse it loudly
        # instead of saving the agent without them.
        if "instructions" in self.initial_data:
            raise serializers.ValidationError(
                {"instructions": "This field is read-only. Send instruction_list instead."}
            )

        self.validate_default_model_choice(attrs)
        primary, uses_default, fallback = self._effective_llm_configs(attrs)
        self._validate_fallback_llm_config(primary, uses_default, fallback)

        default_surfaces_data = attrs.get("default_surfaces")

        if default_surfaces_data is not None:
            SurfaceValidator.validate_agent_default_surfaces(
                items=default_surfaces_data,
                agent_definition=self.instance,
            )

        return attrs

    def _assert_default_surface_file_access_may_be_set(self, instance, items) -> None:
        # The default surfaces give the agent their file access in realtime; runs before
        # anything is written.
        _assert_agent_default_surfaces_may_be_set(
            _ceiling_for_request(self.context.get("request")), instance, items
        )

    def _effective_llm_configs(self, attrs):
        # A partial update sends only some fields: judge the saved values after the write.
        # Runs after validate_default_model_choice, which settles the flag and the primary.
        primary = attrs.get("llm_config", self.instance.llm_config if self.instance else None)
        uses_default = attrs.get(
            "use_default_llm_config",
            self.instance.use_default_llm_config if self.instance else False,
        )
        fallback = attrs.get(
            "fallback_llm_config", self.instance.fallback_llm_config if self.instance else None
        )
        return primary, uses_default, fallback

    def _validate_fallback_llm_config(self, primary, uses_default, fallback):
        if fallback is None:
            return
        # Deleting the primary config leaves (None, fallback) behind. Resending that stored
        # pair must not lock the agent out of every edit; turning the default off is a change.
        if self.instance and (primary, uses_default, fallback) == (
            self.instance.llm_config,
            self.instance.use_default_llm_config,
            self.instance.fallback_llm_config,
        ):
            return
        # The organization default counts as a primary, whether or not it is set right now.
        if primary is None and not uses_default:
            raise serializers.ValidationError(
                {"fallback_llm_config": "Set a primary LLM config before a fallback."}
            )
        if fallback == primary:
            raise serializers.ValidationError(
                {"fallback_llm_config": "The fallback LLM config must differ from the primary one."}
            )

    def create(self, validated_data):
        default_surfaces_data = validated_data.pop("default_surfaces", [])
        self._assert_default_surface_file_access_may_be_set(None, default_surfaces_data)

        try:
            instance = super().create(validated_data)
        except IntegrityError as exc:
            # Backstop for a concurrent insert that slipped past the unique validator.
            raise serializers.ValidationError({"name": [DUPLICATE_NAME_MESSAGE]}) from exc

        AgentDefinitionSurfaceService.set_default_surfaces(
            agent_definition=instance,
            items=default_surfaces_data,
        )
        return instance

    def update(self, instance, validated_data):
        default_surfaces_data = validated_data.pop("default_surfaces", None)
        with transaction.atomic():
            if default_surfaces_data is not None:
                # The check judges the default surfaces as the last save of the agent left
                # them: the agent is locked and re-read first.
                lock_org_checked_saves(instance.org_id)
                instance.refresh_from_db(
                    from_queryset=AgentDefinition.all_objects.select_for_update(
                        no_key=True, of=("self",)
                    )
                )
                self._assert_default_surface_file_access_may_be_set(instance, default_surfaces_data)

            try:
                instance = super().update(instance, validated_data)
            except IntegrityError as exc:
                # Backstop for a concurrent insert that slipped past the unique validator.
                raise serializers.ValidationError({"name": [DUPLICATE_NAME_MESSAGE]}) from exc

            if default_surfaces_data is not None:
                AgentDefinitionSurfaceService.set_default_surfaces(
                    agent_definition=instance,
                    items=default_surfaces_data,
                )

        return instance
